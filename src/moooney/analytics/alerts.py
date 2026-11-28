"""Alertas deterministas. Cada detector es una regla explicable; el modelo no decide nada aquí.

Tipos:
- budget_80 / budget_100: categoría al 80 % / 100 % del presupuesto del mes.
- anomalous_amount: importe muy fuera del histórico de ese comercio.
- duplicate_charge: mismo comercio e importe en menos de 48 h.
- new_recurring: recurrente que empezó hace poco (nueva suscripción o cuota).
- price_increase: cuota fija que ha cambiado a un precio más alto (escalón, ver price_changes.py).
- bill_rising: recibo variable cuyos tres últimos cargos promedian > 15 % más que los anteriores.
- missing_income: ingreso recurrente que no ha llegado cuando tocaba.
- negative_balance: el saldo proyectado hasta el próximo ingreso recurrente queda en negativo.
- bank_fee: comisiones bancarias cobradas en la ventana.

Cada alerta lleva una `dedup_key`; volver a ejecutar no la duplica.
"""

import sqlite3
import statistics
from dataclasses import dataclass
from datetime import date, timedelta

from moooney.analytics import periods
from moooney.analytics.budgets import BudgetRow
from moooney.analytics.metrics import EXPENSE_FLOWS
from moooney.analytics.price_changes import detect_price_changes

WINDOW_DAYS = 30
ANOMALY_MIN_HISTORY = 5
ANOMALY_SIGMAS = 3.0
ANOMALY_MIN_EUROS = 20.0
DUPLICATE_HOURS = 48
NEW_RECURRING_DAYS = 90
MISSING_INCOME_GRACE_DAYS = 5
MISSING_INCOME_MAX_PERIODS = 3  # pasados 3 periodos sin ingreso se deja de avisar
PRICE_TYPES = ("price_increase", "bill_rising")
SEVERITIES = ("info", "warning", "critical")


@dataclass
class Alert:
    type: str
    severity: str
    date: str
    message: str
    dedup_key: str
    transaction_id: int | None = None


_MES = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")


def _eur(v: float, dec: int = 2) -> str:
    """1234.5 → «1.234,50 €». El mensaje se guarda ya escrito, así que el formato español se pone aquí."""
    return f"{v:,.{dec}f}".translate(str.maketrans(",.", ".,")) + " €"


def _dia(iso: str) -> str:
    """'2026-10-08' → «8 oct»."""
    return f"{int(iso[8:10])} {_MES[int(iso[5:7]) - 1]}"


def _window(as_of: str, days: int = WINDOW_DAYS) -> str:
    return (date.fromisoformat(as_of) - timedelta(days=days)).isoformat()


# ---------- detectores ----------


def previous_month_budget_alerts(conn: sqlite3.Connection, as_of: str, limits_cfg) -> list[Alert]:
    """Avisos de presupuesto del mes anterior a as_of: si se cargan dos meses de golpe, el exceso del primero
    no se vería nunca. La dedup_key lleva el mes, así que repetirlo no duplica nada."""
    from moooney.analytics import budgets as budgets_mod

    prev = periods.prev_month(periods.month_of(as_of))
    lo, hi = periods.month_bounds(prev)
    if not limits_cfg or not conn.execute("SELECT 1 FROM transactions WHERE date BETWEEN ? AND ? LIMIT 1",
                                          (lo, hi)).fetchone():
        return []
    limits = budgets_mod.limits_for_month(conn, prev, limits_cfg)
    return budget_alerts(budgets_mod.budget_status(conn, prev, limits, as_of=as_of), prev)


def budget_alerts(status: list[BudgetRow], month: str) -> list[Alert]:
    out: list[Alert] = []
    for row in status:
        if row.limit <= 0:
            continue
        if row.pct >= 100:
            out.append(Alert(
                type="budget_100", severity="critical", date=f"{month}-01",
                message=f"{row.category}: presupuesto superado ({_eur(row.spent, 0)} de {_eur(row.limit, 0)})",
                dedup_key=f"budget_100|{row.category}|{month}",
            ))
        elif row.pct >= 80:
            out.append(Alert(
                type="budget_80", severity="warning", date=f"{month}-01",
                message=f"{row.category}: al {row.pct:.0f} % del presupuesto ({_eur(row.spent, 0)} de {_eur(row.limit, 0)})",
                dedup_key=f"budget_80|{row.category}|{month}",
            ))
    return out


def anomalous_amount_alerts(conn: sqlite3.Connection, as_of: str) -> list[Alert]:
    since = _window(as_of)
    ph = ",".join("?" for _ in EXPENSE_FLOWS)
    recent = conn.execute(
        f"SELECT id, date, concept_clean AS k, amount FROM transactions"
        f" WHERE date > ? AND flow_type IN ({ph}) AND amount < 0 ORDER BY date",
        (since, *EXPENSE_FLOWS),
    ).fetchall()
    out: list[Alert] = []
    cache: dict[str, list[float]] = {}
    for t in recent:
        key = t["k"]
        if key not in cache:
            cache[key] = [
                abs(float(r["amount"]))
                for r in conn.execute(
                    "SELECT amount FROM transactions WHERE concept_clean = ? AND date <= ? AND amount < 0",
                    (key, since),
                )
            ]
        hist = cache[key]
        if len(hist) < ANOMALY_MIN_HISTORY:
            continue
        med = statistics.median(hist)
        mad = statistics.median(abs(a - med) for a in hist)
        sigma = 1.4826 * mad if mad > 0 else max(med * 0.1, 1.0)
        amount = abs(float(t["amount"]))
        if amount - med > ANOMALY_SIGMAS * sigma and amount - med > ANOMALY_MIN_EUROS:
            out.append(Alert(
                type="anomalous_amount", severity="warning", date=t["date"],
                message=f"{key}: {_eur(amount)} frente a los {_eur(med)} habituales",
                dedup_key=f"anomalous_amount|{t['id']}", transaction_id=int(t["id"]),
            ))
    return out


def duplicate_charge_alerts(conn: sqlite3.Connection, as_of: str) -> list[Alert]:
    since = _window(as_of)
    rows = conn.execute(
        "SELECT a.id AS id_a, b.id AS id_b, a.concept_clean AS k, a.amount, a.date AS d_a, b.date AS d_b"
        " FROM transactions a JOIN transactions b"
        "   ON a.concept_clean = b.concept_clean AND a.amount = b.amount AND a.id < b.id"
        " WHERE a.amount < 0 AND b.date > ? AND a.flow_type IN ('expense', 'card_settlement')"
        "   AND ABS(julianday(b.date) - julianday(a.date)) <= ?",
        (since, DUPLICATE_HOURS / 24.0),
    ).fetchall()
    out: list[Alert] = []
    for r in rows:
        out.append(Alert(
            type="duplicate_charge", severity="warning", date=max(r["d_a"], r["d_b"]),
            message=f"{r['k']}: {_eur(abs(float(r['amount'])))} cobrado dos veces "
                    + (f"el {_dia(r['d_a'])}" if r["d_a"] == r["d_b"]
                       else f"el {_dia(min(r['d_a'], r['d_b']))} y el {_dia(max(r['d_a'], r['d_b']))}"),
            dedup_key=f"duplicate_charge|{r['id_a']}|{r['id_b']}", transaction_id=int(r["id_b"]),
        ))
    return out


def recurring_alerts(conn: sqlite3.Connection, as_of: str) -> list[Alert]:
    out: list[Alert] = []
    ref = date.fromisoformat(as_of)
    # Un ingreso que falta deja de ser "activo" justo cuando falta: por eso aquí se
    # miran todos los recurrentes y se filtra por tipo de alerta.
    for r in conn.execute("SELECT * FROM recurring"):
        first_seen = date.fromisoformat(r["first_seen"])
        last_seen = date.fromisoformat(r["last_seen"])
        avg = float(r["amount_avg"])
        active = bool(r["active"])
        if r["flow_type"] == "income":
            expected = date.fromisoformat(r["next_expected"])
            recent = (ref - last_seen).days <= r["period_days"] * MISSING_INCOME_MAX_PERIODS
            if recent and (ref - expected).days > MISSING_INCOME_GRACE_DAYS:
                out.append(Alert(
                    type="missing_income", severity="critical", date=r["next_expected"],
                    message=f"{r['key']}: ingreso {r['period_label']} esperado el {_dia(r['next_expected'])} y no ha llegado",
                    dedup_key=f"missing_income|{r['key']}|{r['next_expected']}",
                ))
            continue
        if not active:
            continue
        if r["flow_type"] in EXPENSE_FLOWS and (ref - first_seen).days <= NEW_RECURRING_DAYS:
            out.append(Alert(
                type="new_recurring", severity="info", date=r["last_seen"],
                message=f"{r['key']}: nuevo cargo {r['period_label']} de {_eur(abs(avg))} desde el {_dia(r['first_seen'])}",
                dedup_key=f"new_recurring|{r['key']}",
            ))
    out.extend(price_change_alerts(conn))
    return out


def price_change_alerts(conn: sqlite3.Connection) -> list[Alert]:
    """Una alerta por cada subida (no por cada cargo): la clave lleva la fecha del cambio."""
    out: list[Alert] = []
    for p in detect_price_changes(conn):
        if p.kind == "step":
            out.append(Alert(
                type="price_increase", severity="warning", date=p.since,
                message=(f"{p.key}: sube de {_eur(p.old)} a {_eur(p.new)} desde el {_dia(p.since)} "
                         f"(+{p.pct:.0f} %, unos {_eur(p.delta_year, 0)} más al año)"),
                dedup_key=f"price_increase|{p.key}|{p.since}",
            ))
        else:
            out.append(Alert(
                type="bill_rising", severity="warning", date=p.since,
                message=(f"{p.key}: los {p.n_since} últimos recibos promedian {_eur(p.new)}, un {p.pct:.0f} % más "
                         f"que antes ({_eur(p.old)}); a este ritmo, unos {_eur(p.delta_year, 0)} más al año"),
                dedup_key=f"bill_rising|{p.key}|{p.since[:7]}",
            ))
    return out


def negative_balance_alert(conn: sqlite3.Connection, as_of: str) -> list[Alert]:
    from moooney.analytics.forecast import last_balance

    balance = last_balance(conn)
    if balance is None:
        return []
    incomes = conn.execute(
        "SELECT MIN(next_expected) AS d FROM recurring WHERE active = 1 AND flow_type = 'income'"
    ).fetchone()
    horizon = incomes["d"] if incomes and incomes["d"] and incomes["d"] > as_of else (
        date.fromisoformat(as_of) + timedelta(days=30)
    ).isoformat()
    ph = ",".join("?" for _ in EXPENSE_FLOWS)
    from moooney.analytics.forecast import TIMES_SQL

    due = conn.execute(
        f"SELECT COALESCE(SUM(amount_avg * {TIMES_SQL}), 0) AS s FROM recurring WHERE active = 1"
        f" AND flow_type IN ({ph}) AND next_expected > ? AND next_expected <= ?",
        (horizon, *EXPENSE_FLOWS, as_of, horizon),
    ).fetchone()
    projected = balance + float(due["s"])  # amount_avg de gastos es negativo
    if projected >= 0:
        return []
    return [Alert(
        type="negative_balance", severity="critical", date=as_of,
        message=f"saldo proyectado {_eur(projected, 0)} antes del próximo ingreso ({_dia(horizon)}) "
                f"con los cargos recurrentes previstos ({_eur(-float(due['s']), 0)})",
        dedup_key=f"negative_balance|{horizon}",
    )]


def bank_fee_alerts(conn: sqlite3.Connection, as_of: str) -> list[Alert]:
    since = _window(as_of)
    rows = conn.execute(
        "SELECT id, date, concept_clean AS k, amount FROM transactions"
        " WHERE date > ? AND category = 'Comisiones bancarias' AND amount < 0",
        (since,),
    ).fetchall()
    return [
        Alert(
            type="bank_fee", severity="info", date=r["date"],
            message=f"comisión bancaria de {_eur(abs(float(r['amount'])))} ({r['k']})",
            dedup_key=f"bank_fee|{r['id']}", transaction_id=int(r["id"]),
        )
        for r in rows
    ]


# ---------- orquestación y persistencia ----------


def run_alerts(conn: sqlite3.Connection, as_of: str, budget_rows: list[BudgetRow] | None,
               month: str | None = None) -> list[Alert]:
    month = month or periods.month_of(as_of)
    alerts: list[Alert] = []
    if budget_rows:
        alerts += budget_alerts(budget_rows, month)
    alerts += anomalous_amount_alerts(conn, as_of)
    alerts += duplicate_charge_alerts(conn, as_of)
    alerts += recurring_alerts(conn, as_of)
    alerts += negative_balance_alert(conn, as_of)
    alerts += bank_fee_alerts(conn, as_of)
    order = {s: i for i, s in enumerate(reversed(SEVERITIES))}
    alerts.sort(key=lambda a: (order[a.severity], a.date))
    return alerts


def store_alerts(conn: sqlite3.Connection, alerts: list[Alert]) -> int:
    """Inserta las alertas nuevas (por dedup_key). Devuelve cuántas entraron.

    Las subidas de precio sin revisar que ya no se cumplen (el precio volvió, o eran del
    formato anterior a 1.6) se retiran: una subida es un estado, no un suceso."""
    inserted = 0
    vivas = [a.dedup_key for a in alerts if a.type in PRICE_TYPES]
    with conn:
        marks = ",".join("?" for _ in vivas) or "''"
        conn.execute(
            f"DELETE FROM alerts WHERE acknowledged = 0 AND type IN ({','.join('?' for _ in PRICE_TYPES)})"
            f" AND dedup_key NOT IN ({marks})",
            (*PRICE_TYPES, *vivas),
        )
        for a in alerts:
            cur = conn.execute(
                "INSERT OR IGNORE INTO alerts (type, severity, date, transaction_id, message,"
                " acknowledged, dedup_key) VALUES (?, ?, ?, ?, ?, 0, ?)",
                (a.type, a.severity, a.date, a.transaction_id, a.message, a.dedup_key),
            )
            inserted += cur.rowcount
    return inserted


def pending_alerts(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM alerts WHERE acknowledged = 0 ORDER BY"
        " CASE severity WHEN 'critical' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END, date DESC"
    ).fetchall()


def acknowledge(conn: sqlite3.Connection, alert_id: int | None = None) -> int:
    with conn:
        if alert_id is None:
            cur = conn.execute("UPDATE alerts SET acknowledged = 1 WHERE acknowledged = 0")
        else:
            cur = conn.execute("UPDATE alerts SET acknowledged = 1 WHERE id = ?", (alert_id,))
    return cur.rowcount
