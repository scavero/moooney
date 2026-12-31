"""Métricas mensuales en SQL puro: ingresos, gastos, ahorro, fijo/variable y categorías.

Convenciones:
- Gasto = flujos `expense` y `card_settlement`, en positivo (una devolución resta).
- Ingreso = flujo `income`. Inversión = flujo `investment` (aportación neta, positiva).
- El total de gasto es siempre ese neto: las categorías, también las negativas, lo suman, y los porcentajes van sobre él.
- Ahorro neto = ingresos - gastos. La inversión es ahorro, no gasto: se muestra aparte.
- Transferencias internas no cuentan en nada.
- Fijo = gasto en recibos y suscripciones, activos o ya terminados (recurring.fixed_keys); variable = el resto.
"""

import sqlite3
from dataclasses import dataclass, field

from moooney.analytics import periods
from moooney.analytics.recurring import fixed_keys
from moooney.db.memoria import recuerda
from moooney.dinero import redondea
from moooney.idioma import _

EXPENSE_FLOWS = ("expense", "card_settlement")
# SQL: el comercio de un movimiento; lo devuelto cuenta (y resta) en el comercio que cobró
COMERCIO = "CASE WHEN concept_clean LIKE 'DEVOLUCION %' THEN substr(concept_clean, 12) ELSE concept_clean END"


@dataclass
class MonthSummary:
    month: str
    income: float = 0.0
    expenses: float = 0.0
    investment: float = 0.0
    fixed_expenses: float = 0.0
    n_tx: int = 0
    full_month: bool = True  # cuenta para las medias (periods.full_months)
    ongoing: bool = False  # aún faltan días por llegar; un mes ya pasado también puede no estar completo

    @property
    def net(self) -> float:
        return self.income - self.expenses

    @property
    def savings_rate(self) -> float | None:
        return self.net / self.income if self.income > 0 else None

    @property
    def variable_expenses(self) -> float:
        return self.expenses - self.fixed_expenses


@dataclass
class CategoryRow:
    category: str
    amount: float
    pct: float
    prev_amount: float | None = None
    avg_prev: float | None = None
    prev_months: list[str] = field(default_factory=list)  # los meses completos de `avg_prev`
    fixed_amount: float = 0.0

    @property
    def n_prev_months(self) -> int:
        return len(self.prev_months)

    @property
    def delta_prev(self) -> float | None:
        return None if self.prev_amount is None else self.amount - self.prev_amount

    @property
    def delta_avg(self) -> float | None:
        return None if self.avg_prev is None else self.amount - self.avg_prev


@dataclass
class MetricsReport:
    as_of: str
    month: str
    summary: MonthSummary
    series: list[MonthSummary] = field(default_factory=list)
    categories: list[CategoryRow] = field(default_factory=list)


def _sum(conn: sqlite3.Connection, month: str, flows: tuple[str, ...], sign: int) -> float:
    first, last = periods.month_bounds(month)
    ph = ",".join("?" for _ in flows)
    row = conn.execute(
        f"SELECT COALESCE(SUM(amount), 0) AS s FROM transactions"
        f" WHERE date BETWEEN ? AND ? AND flow_type IN ({ph})",
        (first, last, *flows),
    ).fetchone()
    return sign * float(row["s"])


def ahorro_movido(neto: float) -> dict[str, float]:
    """La aportación neta con el sentido en el nombre: un modelo lee «inversion: -527» como 527 € invertidos."""
    return {"sacado_de_ahorro_o_inversion" if neto < 0 else "apartado_a_ahorro_o_inversion": redondea(abs(neto), 2)}


def monthly_summary(conn: sqlite3.Connection, month: str, *, as_of: str | None = None,
                    first: str | None = None, recurring: set[str] | None = None, full: set[str] | None = None) -> MonthSummary:
    first_day, last_day = periods.month_bounds(month)
    s = MonthSummary(month=month)
    s.income = _sum(conn, month, ("income",), +1)
    s.expenses = _sum(conn, month, EXPENSE_FLOWS, -1)
    s.investment = _sum(conn, month, ("investment",), -1)
    s.n_tx = int(
        conn.execute(
            "SELECT COUNT(*) AS n FROM transactions WHERE date BETWEEN ? AND ?",
            (first_day, last_day),
        ).fetchone()["n"]
    )
    keys = fixed_keys(conn) if recurring is None else recurring
    if keys:
        ph = ",".join("?" for _ in keys)
        fph = ",".join("?" for _ in EXPENSE_FLOWS)
        row = conn.execute(
            f"SELECT COALESCE(SUM(amount), 0) AS s FROM transactions WHERE date BETWEEN ? AND ?"
            f" AND flow_type IN ({fph}) AND concept_clean IN ({ph})",
            (first_day, last_day, *EXPENSE_FLOWS, *keys),
        ).fetchone()
        s.fixed_expenses = -float(row["s"])
    if as_of is not None:
        s.full_month = month in (periods.full_months(conn, as_of, first) if full is None else full)
        s.ongoing = last_day > as_of
    return s


def monthly_series(conn: sqlite3.Connection, month: str, n_months: int, *,
                   as_of: str | None = None, first: str | None = None) -> list[MonthSummary]:
    keys, full = fixed_keys(conn), periods.full_months(conn, as_of, first) if as_of else None
    months = [*periods.last_n_months(month, n_months - 1), month] if n_months > 0 else [month]
    return [monthly_summary(conn, m, as_of=as_of, first=first, recurring=keys, full=full) for m in months]


def _spend_by_category(conn: sqlite3.Connection, month: str, keys: set[str] | None = None) -> dict[str, float]:
    """Gasto del mes por categoría; con `keys`, solo el de esas claves (lo fijo: `fixed_keys`)."""
    first, last = periods.month_bounds(month)
    ph = ",".join("?" for _ in EXPENSE_FLOWS)
    solo = "" if keys is None else f"AND concept_clean IN ({','.join('?' for _ in keys)})"
    rows = conn.execute(
        f"""
        SELECT COALESCE(category, '(sin categoría)') AS c, -SUM(amount) AS gasto
        FROM transactions
        WHERE date BETWEEN ? AND ? AND flow_type IN ({ph}) {solo}
        GROUP BY category
        """,
        (first, last, *EXPENSE_FLOWS, *(keys or ())),
    ).fetchall()
    return {r["c"]: float(r["gasto"]) for r in rows}


CARD_SHARE = 0.10  # parte del gasto de una categoría que va por tarjeta a partir de la cual el detalle la cambia


@recuerda
def itemized_since(conn: sqlite3.Connection) -> dict[str, str]:
    """{categoría: primer mes completo comparable}. Antes de importar el extracto de una tarjeta, todo lo comprado con ella
    va junto en el cobro mensual; después, cada compra va a su categoría. Compararlas con lo de antes diría que unas se
    disparan y que la tarjeta desaparece. Vacío si no hubo cobros sin detallar."""
    out: dict[str, str] = {}
    ph = ",".join("?" for _ in EXPENSE_FLOWS)
    for t in conn.execute("SELECT account, MIN(date) AS lo FROM transactions WHERE account LIKE 'tarjeta%' GROUP BY account").fetchall():
        sueltas = [r["category"] for r in conn.execute(
            "SELECT DISTINCT category FROM transactions WHERE flow_type = 'card_settlement' AND account NOT LIKE 'tarjeta%'"
            " AND date BETWEEN date(?, '-1 year') AND date(?, '+10 days')", (t["lo"], t["lo"]))]
        if not sueltas:
            continue
        desde = periods.month_of(t["lo"]) if t["lo"].endswith("-01") else periods.next_month(periods.month_of(t["lo"]))
        por_tarjeta = [r["c"] for r in conn.execute(
            f"SELECT COALESCE(category, '(sin categoría)') AS c, SUM(CASE WHEN account = ? THEN amount ELSE 0 END) AS suyo,"
            f" SUM(amount) AS total FROM transactions WHERE date >= ? AND flow_type IN ({ph}) GROUP BY c"
            f" HAVING total < 0 AND suyo <= ? * total", (t["account"], f"{desde}-01", *EXPENSE_FLOWS, CARD_SHARE))]
        # si todo lo de esa tarjeta es de la misma categoría que su cobro (el telepeaje), el detalle no mueve nada
        if set(por_tarjeta) <= set(sueltas):
            continue
        for c in {*por_tarjeta, *sueltas}:
            out[c] = max(out.get(c, ""), desde)
    return out


def comparables(month: str, meses: list[str], desde: str | None) -> list[str]:
    """Los `meses` con los que se puede comparar el gasto de `month` en una categoría que se detalla `desde` un mes (`itemized_since`): los
    que están a su mismo lado. El anterior a `desde` tiene la tarjeta detallada solo en parte y no se compara con ninguno."""
    if not desde:
        return meses
    return [m for m in meses if m >= desde] if month >= desde else meses if periods.next_month(month) < desde else []


def category_breakdown(conn: sqlite3.Connection, month: str, *, compare_months: int = 6,
                       as_of: str | None = None, first: str | None = None) -> list[CategoryRow]:
    """Gasto por categoría del mes, con variación vs mes anterior y vs media de meses completos (`comparables`)."""
    current = _spend_by_category(conn, month)
    total = sum(current.values())
    prev = _spend_by_category(conn, periods.prev_month(month))
    full = periods.full_months(conn, as_of, first) if as_of else None
    meses = [m for m in periods.last_n_months(month, compare_months) if full is None or m in full]
    history = {m: _spend_by_category(conn, m) for m in meses}
    since = itemized_since(conn)
    fixed_by_cat = _spend_by_category(conn, month, fixed_keys(conn))
    out: list[CategoryRow] = []
    for cat, amount in sorted(current.items(), key=lambda kv: -kv[1]):
        suyos = comparables(month, meses, since.get(cat))
        out.append(
            CategoryRow(
                category=cat,
                amount=amount,
                pct=(amount / total * 100.0) if total > 0 else 0.0,
                prev_amount=prev.get(cat, 0.0) if prev and comparables(month, [periods.prev_month(month)], since.get(cat)) else None,
                avg_prev=(sum(history[m].get(cat, 0.0) for m in suyos) / len(suyos)) if suyos else None,
                prev_months=suyos,
                fixed_amount=fixed_by_cat.get(cat, 0.0),
            )
        )
    return out


def build_report(conn: sqlite3.Connection, month: str | None = None, *, n_months: int = 6) -> MetricsReport:
    as_of = periods.as_of_date(conn)
    if as_of is None:
        raise ValueError(_("no hay transacciones cargadas"))
    first = periods.first_date(conn)
    month = month or periods.month_of(as_of)
    summary = monthly_summary(conn, month, as_of=as_of, first=first)
    series = monthly_series(conn, month, n_months, as_of=as_of, first=first)
    categories = category_breakdown(conn, month, as_of=as_of, first=first)
    return MetricsReport(as_of=as_of, month=month, summary=summary, series=series, categories=categories)
