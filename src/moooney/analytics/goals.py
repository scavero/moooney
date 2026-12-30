"""Metas de ahorro y «qué pasaría si». Determinista.

La base es el mes medio de los últimos seis meses completos: ingresos, gasto por categoría y
recurrentes activos. El gasto de cada categoría se parte en fijo (los recibos pagados esos meses)
y variable (el resto): el simulador recorta un porcentaje de lo variable o quita recurrentes
enteros, así no se cuenta dos veces el mismo euro.

Una meta dice cuánto quieres juntar, cuánto llevas ya apartado y, si quieres, para cuándo.
Con el ahorro medio al mes se calcula cuándo llegarías y, si hay fecha, cuánto tendrías que
ahorrar al mes para llegar a tiempo.
"""

from __future__ import annotations

import math
import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime

from moooney.analytics import periods
from moooney.analytics.forecast import full_months_before
from moooney.analytics.metrics import _spend_by_category
from moooney.analytics.recurring import fixed_keys, gastos_fijos
from moooney.dinero import eur, redondea
from moooney.idioma import _
from moooney.monedas import umbral

BASE_MONTHS = 6
MAX_AMOUNT = 10_000_000.0
MAX_MONTHS = 1200  # más allá de 100 años no hay fecha que dar


@dataclass
class Goal:
    id: int
    name: str
    target: float
    saved: float
    deadline: str | None  # AAAA-MM

    @property
    def missing(self) -> float:
        return max(0.0, self.target - self.saved)

    @property
    def pct(self) -> float:
        return min(100.0, self.saved / self.target * 100) if self.target > 0 else 0.0


@dataclass
class CategoryBase:
    category: str
    total: float  # gasto medio al mes
    fixed: float  # parte de recurrentes activos

    @property
    def variable(self) -> float:
        return max(0.0, self.total - self.fixed)


@dataclass
class RecurringBase:
    key: str
    category: str | None
    monthly: float  # en positivo


@dataclass
class Baseline:
    months: list[str]
    income: float
    expenses: float
    categories: list[CategoryBase] = field(default_factory=list)
    recurring: list[RecurringBase] = field(default_factory=list)

    @property
    def net(self) -> int:
        # son medias, en euros enteros: la resta de las dos cifras que se enseñan, para que cuadre a la vista
        return redondea(self.income) - redondea(self.expenses)


@dataclass
class Plan:
    months_to_goal: int | None  # al ritmo actual; None si no ahorras
    eta: str | None  # AAAA-MM; None también si son más de MAX_MONTHS
    months_left: int | None  # hasta la fecha límite
    needed: float | None  # al mes para llegar a la fecha
    on_track: bool | None


def _months_between(a: str, b: str) -> int:
    """Meses de a (AAAA-MM) a b (AAAA-MM), contando el de b."""
    return (int(b[:4]) - int(a[:4])) * 12 + int(b[5:7]) - int(a[5:7])


def baseline(conn: sqlite3.Connection) -> Baseline | None:
    as_of = periods.as_of_date(conn)
    if as_of is None:
        return None
    first = periods.first_date(conn)
    base = full_months_before(conn, periods.next_month(periods.month_of(as_of)), BASE_MONTHS, as_of=as_of, first=first)
    if not base:
        return None
    months, n = [b.month for b in base], len(base)
    totals, fixed, keys = Counter(), Counter(), fixed_keys(conn)
    for m in months:
        for medias, solo in ((totals, None), (fixed, keys)):
            for c, v in _spend_by_category(conn, m, solo).items():
                medias[c] += v / n
    rec = [RecurringBase(*g) for g in gastos_fijos(conn)]
    rec.sort(key=lambda r: -r.monthly)
    cats = [CategoryBase(c, v, max(min(v, fixed[c]), 0.0)) for c, v in totals.items() if round(v, 2)]
    cats.sort(key=lambda c: -c.variable)
    return Baseline(months, sum(b.income for b in base) / n, sum(b.expenses for b in base) / n, cats, rec)


def plan(goal: Goal, monthly_saving: float, today: str) -> Plan:
    """Cuándo llegas al ritmo `monthly_saving` y cuánto hace falta para llegar a la fecha."""
    now = today[:7]
    if goal.missing <= 0:
        return Plan(0, now, None, 0.0, True)
    months_to = math.ceil(goal.missing / monthly_saving) if monthly_saving > 0 else None
    eta = periods.add_months(f"{now}-01", months_to)[:7] if months_to is not None and months_to <= MAX_MONTHS else None
    if not goal.deadline:
        return Plan(months_to, eta, None, None, None)
    left = max(0, _months_between(now, goal.deadline))
    needed = goal.missing / left if left > 0 else goal.missing
    return Plan(months_to, eta, left, needed, months_to is not None and months_to <= left)


# ---------- guardar ----------


def list_goals(conn: sqlite3.Connection) -> list[Goal]:
    rows = conn.execute("SELECT * FROM goals ORDER BY COALESCE(deadline, '9999'), id").fetchall()
    # las guardadas antes de que hubiera tope también lo respetan: con un importe desorbitado no se podía ni abrir la página
    return [Goal(r["id"], r["name"], min(float(r["target"]), umbral(MAX_AMOUNT)), min(float(r["saved"]), umbral(MAX_AMOUNT)), r["deadline"])
            for r in rows]


def _check_amount(value: float) -> None:
    if not 0 <= value <= umbral(MAX_AMOUNT):  # tampoco deja pasar un NaN
        raise ValueError(_("los importes van de 0 a {máximo}", máximo=eur(umbral(MAX_AMOUNT))))


def add_goal(conn: sqlite3.Connection, name: str, target: float, saved: float = 0.0,
             deadline: str | None = None) -> int:
    name = " ".join(name.split())[:60]
    if not name:
        raise ValueError(_("ponle un nombre a la meta"))
    if target <= 0:
        raise ValueError(_("la meta tiene que ser mayor que cero"))
    _check_amount(target)
    _check_amount(saved)
    if deadline:
        try:
            datetime.strptime(deadline, "%Y-%m")
        except ValueError:
            raise ValueError(_("la fecha va como AAAA-MM")) from None
        if deadline < date.today().isoformat()[:7]:
            raise ValueError(_("la fecha ya ha pasado"))
    with conn:
        cur = conn.execute(
            "INSERT INTO goals (name, target, saved, deadline, created_at) VALUES (?, ?, ?, ?, ?)",
            (name, target, saved, deadline or None, datetime.now().isoformat(timespec="seconds")),
        )
    return int(cur.lastrowid)


def set_saved(conn: sqlite3.Connection, goal_id: int, saved: float) -> None:
    _check_amount(saved)
    with conn:
        conn.execute("UPDATE goals SET saved = ? WHERE id = ?", (saved, goal_id))


def delete_goal(conn: sqlite3.Connection, goal_id: int) -> None:
    with conn:
        conn.execute("DELETE FROM goals WHERE id = ?", (goal_id,))
