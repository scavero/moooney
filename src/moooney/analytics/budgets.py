"""Presupuestos mensuales por categoría.

- `propose_budgets`: mediana del gasto de los últimos meses completos por categoría,
  con un recorte objetivo en las categorías variables (las fijas, dominadas por
  recurrentes, no se recortan). Es una propuesta: el usuario la edita.
- Los límites viven en `config/budgets.yaml` (ignorado por git: son datos del usuario)
  y se materializan por mes en la tabla `budgets` para conservar el histórico.
- `budget_status`: gastado vs límite del mes, con proyección a fin de mes.
"""

import math
import sqlite3
import statistics
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import yaml

from moooney.analytics import periods
from moooney.analytics.forecast import (
    HISTORY_MONTHS,
    en_el_cobro,
    full_months_before,
    recurrentes_por_ver,
    variable_por_ver,
)
from moooney.analytics.metrics import EXPENSE_FLOWS, _spend_by_category
from moooney.analytics.recurring import fixed_keys
from moooney.dinero import redondea
from moooney.monedas import umbral

DEFAULT_CUT = 0.10
FIXED_SHARE = 0.70  # si ≥70 % del gasto de la categoría es recurrente, no se recorta
EXCLUDED_CATEGORIES = {"Transferencias", "Ahorro e inversion", "Ingresos", "(sin categoría)"}
ROUND_TO = 5.0
MAX_LIMIT = 1_000_000.0


@dataclass
class BudgetRow:
    category: str
    limit: float
    spent: float
    projected: float | None = None

    @property
    def pct(self) -> float:
        return (self.spent / self.limit * 100.0) if self.limit > 0 else 0.0

    @property
    def tone(self) -> str:
        """«crit» si se ha pasado (gastar justo el límite no lo es), «warn» si queda poco."""
        return "crit" if round(self.spent - self.limit, 2) > 0 else "warn" if self.pct >= 80 else ""

    @property
    def remaining(self) -> float:
        return self.limit - self.spent

    @property
    def over_by(self) -> int | None:
        """Euros por encima del límite a fin de mes (negativo, por debajo), con las cifras que se enseñan: es el ritmo del mes."""
        return None if self.projected is None else redondea(self.projected) - redondea(self.limit)

    @property
    def mark_pct(self) -> float | None:
        """Dónde ir hoy, en % del límite, para acabar justo en él: el límite menos lo que falta por gastar según la proyección."""
        if self.projected is None or self.limit <= 0:
            return None
        return min(max((self.limit - (self.projected - self.spent)) / self.limit * 100.0, 0.0), 100.0)


def _round_up(value: float) -> float:
    paso = umbral(ROUND_TO)
    return math.ceil(value / paso) * paso


def propose_budgets(conn: sqlite3.Connection, month: str, *, months: int = 6,
                    cut: float = DEFAULT_CUT, as_of: str | None = None,
                    first: str | None = None) -> dict[str, dict]:
    """Propuesta {categoria: {limit, median, fixed_share, cut_applied}} sobre meses completos."""
    as_of = as_of or periods.as_of_date(conn) or month + "-01"
    full = periods.full_months(conn, as_of, first)
    history = [m for m in periods.last_n_months(month, months) if m in full]
    if not history:
        return {}
    spend: dict[str, list[float]] = {}
    fixed: dict[str, list[float]] = {}
    keys = fixed_keys(conn)
    for m in history:
        by_cat = _spend_by_category(conn, m)
        for cat, v in by_cat.items():
            spend.setdefault(cat, []).append(max(v, 0.0))
        for cat, v in _spend_by_category(conn, m, keys).items():
            fixed.setdefault(cat, []).append(max(v, 0.0))
    out: dict[str, dict] = {}
    for cat, values in spend.items():
        if cat in EXCLUDED_CATEGORIES:
            continue
        padded = values + [0.0] * (len(history) - len(values))
        median = statistics.median(padded)
        if median <= 0:
            continue
        fixed_total = sum(fixed.get(cat, []))
        fixed_share = fixed_total / sum(padded) if sum(padded) else 0.0
        cut_applied = cut if fixed_share < FIXED_SHARE else 0.0
        out[cat] = {
            "limit": _round_up(median * (1 - cut_applied)),
            "median": round(median, 2),
            "fixed_share": round(fixed_share, 2),
            "cut_applied": cut_applied,
        }
    return dict(sorted(out.items(), key=lambda kv: -kv[1]["limit"]))


# ---------- config/budgets.yaml ----------


def load_budgets_config(path: Path) -> dict[str, float]:
    if not path.exists():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    limits = data.get("limits") or {}
    return {str(k): float(v) for k, v in limits.items()}


def save_budgets_config(path: Path, limits: dict[str, float], *, meta: dict | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = {
        "# nota": "Límites mensuales por categoría en la moneda de tus cuentas. Edita a mano o con `moooney budget set`.",
        "updated_at": date.today().isoformat(),
        **(meta or {}),
        "limits": {k: float(v) for k, v in limits.items()},
    }
    path.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")


# ---------- tabla budgets ----------


def materialize_month(conn: sqlite3.Connection, month: str, limits: dict[str, float],
                      source: str) -> int:
    """Deja los límites del mes en la tabla budgets tal como vienen: el que ya no está se quita. Devuelve filas.
    Si ya están así no escribe: lo pide cada visita al Resumen."""
    guardados = conn.execute("SELECT category, limit_amount, source FROM budgets WHERE month = ? ORDER BY id", (month,))
    if [tuple(g) for g in guardados] == [(cat, lim, source) for cat, lim in limits.items()]:
        return len(limits)
    with conn:
        conn.execute("DELETE FROM budgets WHERE month = ?", (month,))
        conn.executemany(
            "INSERT INTO budgets (category, month, limit_amount, source) VALUES (?, ?, ?, ?)",
            [(cat, month, lim, source) for cat, lim in limits.items()],
        )
    return len(limits)


def limits_for_month(conn: sqlite3.Connection, month: str, config: dict[str, float]) -> dict[str, float]:
    """Los límites de un mes. En el mes en curso, los de la configuración; en uno cerrado, los que tuvo o, si no se guardaron,
    los del último mes anterior que los tenga (los límites pasan de un mes al siguiente) y, a falta de todo, los de ahora."""
    as_of = periods.as_of_date(conn)
    if as_of and month >= periods.month_of(as_of):
        return dict(config)
    rows = conn.execute(
        "SELECT category, limit_amount FROM budgets WHERE month = (SELECT MAX(month) FROM budgets WHERE month <= ?)", (month,)
    ).fetchall()
    return {r["category"]: float(r["limit_amount"]) for r in rows} or dict(config)


def budget_status(conn: sqlite3.Connection, month: str, limits: dict[str, float], *,
                  as_of: str | None = None) -> list[BudgetRow]:
    """Gastado vs límite. La proyección es la misma cuenta que la previsión de fin de mes
    (`forecast.forecast_month_end`), por categoría: lo gastado + sus recurrentes y su
    gasto variable que faltan por ver.
    No se extrapola el ritmo de este mes: una compra grande el día 6 no se repite cada semana."""
    spent = _spend_by_category(conn, month)
    as_of = as_of or periods.as_of_date(conn)
    current = bool(as_of) and periods.month_of(as_of) == month
    pending: dict[str | None, float] = {}
    variable: dict[str, float] = {}
    # sin ningún mes completo no hay ritmo con el que prever: saldría lo ya gastado
    history = [h.month for h in full_months_before(conn, month, HISTORY_MONTHS, as_of=as_of, first=periods.first_date(conn))] if current else []
    if history:
        aparte = en_el_cobro(conn, as_of)
        pending = recurrentes_por_ver(conn, as_of, EXPENSE_FLOWS, aparte)
        variable = variable_por_ver(conn, as_of, history, fixed_keys(conn, liquidaciones=True), aparte)
    out: list[BudgetRow] = []
    for cat, lim in limits.items():
        s = spent.get(cat, 0.0)
        projected = s + pending.get(cat, 0.0) + variable.get(cat, 0.0) if history else None
        out.append(BudgetRow(category=cat, limit=lim, spent=s, projected=projected))
    out.sort(key=lambda r: -r.pct)
    return out
