"""Alertas deterministas. Cada detector es una regla explicable; el modelo no decide nada aquí.

Tipos:
- budget_80 / budget_100: categoría al 80 % / por encima del presupuesto del mes (el 80 %, solo en el mes en curso).
- anomalous_amount: importe muy fuera del histórico de ese comercio.
- duplicate_charge: mismo comercio e importe en menos de 48 h.
- new_recurring: recurrente que empezó hace poco (nueva suscripción o cuota).
- price_increase: cuota fija que ha cambiado a un precio más alto (escalón, ver price_changes.py).
- bill_rising: recibo variable cuyos tres últimos cargos superan, los tres, en un 15 % la media de los anteriores.
- missing_income: ingreso recurrente que no ha llegado cuando tocaba.
- negative_balance: con los recurrentes y los cobros de tarjeta de los próximos 30 días, el saldo queda en negativo algún día.
- bank_fee: comisiones bancarias cobradas en la ventana.

Cada alerta lleva una `dedup_key`; volver a ejecutar no la duplica. Las que hablan de un movimiento llevan su
`transaction_id` y se buscan en los últimos 30 días; las demás se calculan enteras cada vez (ver `store_alerts`).
"""

import sqlite3
import statistics
from dataclasses import dataclass
from datetime import date, timedelta

from moooney.analytics import periods
from moooney.analytics.budgets import BudgetRow
from moooney.analytics.duplicates import WINDOW_DAYS as DIAS_DUPLICADO
from moooney.analytics.metrics import EXPENSE_FLOWS
from moooney.analytics.price_changes import detect_price_changes
from moooney.analytics.recurring import RETRASO, load_recurring
from moooney.categorize.normalize import PEAJE
from moooney.categorize.taxonomy import nombre_categoria
from moooney.dinero import eur, redondea
from moooney.idioma import _, nombre_mes, por_ciento
from moooney.idioma import dia_y_mes as _dia
from moooney.monedas import umbral

WINDOW_DAYS = 30
ANOMALY_MIN_HISTORY = 5
ANOMALY_SIGMAS = 3.0
ANOMALY_MIN_EUROS = 20.0
DUPLICATE_HOURS = 48
NEW_RECURRING_DAYS = 90
MISSING_INCOME_MAX_PERIODS = 3  # pasados 3 periodos sin ingreso se deja de avisar
SEVERITIES = ("info", "warning", "critical")


@dataclass
class Alert:
    type: str
    severity: str
    date: str
    message: str
    dedup_key: str
    transaction_id: int | None = None


def _window(as_of: str, days: int = WINDOW_DAYS) -> str:
    return (date.fromisoformat(as_of) - timedelta(days=days)).isoformat()


# ---------- detectores ----------


def previous_month_budget_alerts(conn: sqlite3.Connection, as_of: str, limits_cfg) -> list[Alert]:
    """Presupuestos superados en el mes anterior a as_of: si se cargan dos meses de golpe, el exceso del primero
    no se vería nunca. La dedup_key lleva el mes, así que repetirlo no duplica nada. Solo si ese mes ya tenía límites
    (los de ahora no valen para atrás) y sin el 80 %: un mes cerrado dentro del límite ha ido bien."""
    from moooney.analytics import budgets as budgets_mod

    prev = periods.prev_month(periods.month_of(as_of))
    lo, hi = periods.month_bounds(prev)
    if not limits_cfg or not conn.execute("SELECT 1 FROM transactions WHERE date BETWEEN ? AND ? LIMIT 1",
                                          (lo, hi)).fetchone():
        return []
    limits = budgets_mod.limits_for_month(conn, prev, {})
    return [a for a in budget_alerts(budgets_mod.budget_status(conn, prev, limits, as_of=as_of), prev) if a.type == "budget_100"]


def budget_alerts(status: list[BudgetRow], month: str) -> list[Alert]:
    out: list[Alert] = []
    for row in status:
        if row.limit <= 0:
            continue
        texto = _("{categoría}: {gastado} de {límite} de límite en {mes}", categoría=nombre_categoria(row.category), gastado=eur(row.spent, 0),
                  límite=eur(row.limit, 0), mes=nombre_mes(int(month[5:7])))
        if row.tone == "crit":
            out.append(Alert(
                type="budget_100", severity="critical", date=f"{month}-01",
                message=texto,
                dedup_key=f"budget_100|{row.category}|{month}",
            ))
        elif row.tone:
            out.append(Alert(
                type="budget_80", severity="warning", date=f"{month}-01",
                message=f"{texto} ({por_ciento(row.pct)})",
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
        sigma = 1.4826 * mad if mad > 0 else max(med * 0.1, umbral(1.0))
        amount = abs(float(t["amount"]))
        if amount - med > ANOMALY_SIGMAS * sigma and amount - med > umbral(ANOMALY_MIN_EUROS):
            out.append(Alert(
                type="anomalous_amount", severity="warning", date=t["date"],
                message=_("{comercio}: {importe} frente a los {normal} habituales", comercio=key, importe=eur(amount, 2), normal=eur(med, 2)),
                dedup_key=f"anomalous_amount|{t['id']}", transaction_id=int(t["id"]),
            ))
    return out


def duplicate_charge_alerts(conn: sqlite3.Connection, as_of: str) -> list[Alert]:
    since, margen = _window(as_of), _window(as_of, WINDOW_DAYS + DUPLICATE_HOURS // 24)  # el otro cobro puede ser de antes
    rows = conn.execute(
        "SELECT a.id AS id_a, b.id AS id_b, a.concept_clean AS k, a.amount, a.date AS d_a, b.date AS d_b"
        " FROM transactions a JOIN transactions b"
        "   ON a.concept_clean = b.concept_clean AND a.amount = b.amount AND a.id < b.id"
        " WHERE a.amount < 0 AND a.date > ? AND b.date > ? AND MAX(a.date, b.date) > ? AND a.flow_type IN ('expense', 'card_settlement')"
        # otra cuenta, o un saldo distinto en cada uno: son dos apuntes del banco (mismo criterio que duplicates.py)
        "   AND a.account = b.account AND COALESCE(a.balance = b.balance, 1)"
        "   AND ABS(julianday(b.date) - julianday(a.date)) <= ?"
        "   AND (a.concept_clean <> ? OR a.concept = b.concept)"  # el concepto de un peaje lleva el tramo y la hora
        # cobrar, anular y volver a cobrar no es cobrar dos veces (mismo criterio que duplicates.py)
        "   AND NOT EXISTS (SELECT 1 FROM transactions c WHERE c.concept_clean = 'DEVOLUCION ' || a.concept_clean"
        "     AND ROUND(c.amount + a.amount, 2) = 0 AND c.date >= MIN(a.date, b.date)"
        "     AND julianday(c.date) - julianday(MAX(a.date, b.date)) <= ?)",
        (margen, margen, since, DUPLICATE_HOURS / 24.0, PEAJE, DIAS_DUPLICADO),
    ).fetchall()
    out: list[Alert] = []
    for r in rows:
        datos = {"comercio": r["k"], "importe": eur(abs(float(r["amount"])), 2), "día": _dia(min(r["d_a"], r["d_b"]))}
        out.append(Alert(
            type="duplicate_charge", severity="warning", date=max(r["d_a"], r["d_b"]),
            message=_("{comercio}: {importe} cobrado dos veces el {día}", **datos) if r["d_a"] == r["d_b"]
            else _("{comercio}: {importe} cobrado dos veces el {día} y el {otro}", **datos, otro=_dia(max(r["d_a"], r["d_b"]))),
            dedup_key=f"duplicate_charge|{r['id_a']}|{r['id_b']}", transaction_id=int(r["id_b"]),
        ))
    return out


def recurring_alerts(conn: sqlite3.Connection, as_of: str) -> list[Alert]:
    out: list[Alert] = []
    ref = date.fromisoformat(as_of)
    # Un ingreso que falta deja de ser "activo" justo cuando falta: por eso aquí se
    # miran todos los recurrentes y se filtra por tipo de alerta.
    for r in load_recurring(conn, as_of, active_only=False):
        first_seen = date.fromisoformat(r["first_seen"])
        last_seen = date.fromisoformat(r["last_seen"])
        avg = float(r["amount_avg"])
        active = bool(r["active"])
        if r["flow_type"] == "income":
            expected = date.fromisoformat(r["next_expected"])
            visto = date.fromisoformat(r["visto"])  # si el extracto de su cuenta aún no llega a ese día, no se sabe
            recent = (visto - last_seen).days <= r["period_days"] * MISSING_INCOME_MAX_PERIODS
            if recent and (visto - expected).days > RETRASO and not r["key"].startswith("BIZUM "):  # una clase que no se da no es una nómina que falta
                out.append(Alert(
                    type="missing_income", severity="critical", date=r["next_expected"],
                    message=_("{comercio}: ingreso {cada_cuánto} esperado el {día} y no ha llegado", comercio=r["key"], cada_cuánto=_(r["period_label"]),
                              día=_dia(r["next_expected"])),
                    dedup_key=f"missing_income|{r['key']}|{r['next_expected']}",
                ))
            continue
        if not active:
            continue
        if r["flow_type"] in EXPENSE_FLOWS and (ref - first_seen).days <= NEW_RECURRING_DAYS:
            out.append(Alert(
                type="new_recurring", severity="info", date=r["last_seen"],
                message=_("{comercio}: nuevo cargo {cada_cuánto} de {importe} desde el {día}", comercio=r["key"], cada_cuánto=_(r["period_label"]),
                          importe=eur(abs(avg), 2), día=_dia(r["first_seen"])),
                dedup_key=f"new_recurring|{r['key']}",
            ))
    out.extend(price_change_alerts(conn))
    return out


def price_change_alerts(conn: sqlite3.Connection) -> list[Alert]:
    """Una alerta por cada subida (no por cada cargo): la clave lleva la fecha del cambio."""
    out: list[Alert] = []
    for p in detect_price_changes(conn):
        datos = {"comercio": p.key, "antes": eur(p.old, 2), "ahora": eur(p.new, 2), "pct": por_ciento(p.pct), "año": eur(p.delta_year, 0)}
        if p.kind == "step":
            out.append(Alert(
                type="price_increase", severity="warning", date=p.since,
                message=_("{comercio}: sube de {antes} a {ahora} desde el {día} (+{pct}, unos {año} más al año)", **datos, día=_dia(p.since, True)),
                dedup_key=f"price_increase|{p.key}|{p.since}",
            ))
        else:
            out.append(Alert(
                type="bill_rising", severity="warning", date=p.since,
                message=_("{comercio}: los {n} últimos recibos rondan {ahora}, un {pct} más que antes ({antes}); a este ritmo, unos {año} más al año",
                          **datos, n=p.n_since),
                dedup_key=f"bill_rising|{p.key}|{p.since[:7]}",
            ))
    return out


def negative_balance_alert(conn: sqlite3.Connection, as_of: str) -> list[Alert]:
    from moooney.analytics.forecast import last_balance, proximos

    filas = proximos(conn, as_of)
    bajo = [r for r in filas if redondea(r["queda"]) < 0]
    if last_balance(conn) is None or not bajo:
        return []
    peor = min(bajo, key=lambda r: r["queda"])
    cargos = -sum(r["amount_avg"] for r in filas[:filas.index(peor) + 1] if r["amount_avg"] < 0)
    dia, primero = peor["next_expected"], bajo[0]["next_expected"]
    datos = {"saldo": eur(peor["queda"], 0), "día": _dia(dia), "cargos": eur(cargos, 0)}
    return [Alert(
        type="negative_balance", severity="critical", date=as_of,
        message=_("Saldo previsto de {saldo} el {día}, con {cargos} de cargos hasta ese día", **datos) if primero == dia
        else _("Saldo previsto de {saldo} el {día}, con {cargos} de cargos hasta ese día; bajaría de cero el {primero}", **datos, primero=_dia(primero)),
        dedup_key=f"negative_balance|{primero}",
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
            message=_("{comercio}: {importe} de comisión", comercio=r["k"], importe=eur(abs(float(r["amount"])), 2)),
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
    """Deja los avisos sin revisar como dice el cálculo de hoy. Devuelve cuántos son nuevos.

    Lo guardado es una copia de ese cálculo: el aviso que ya no sale se retira, sea del tipo que sea, y el que sigue se pone al
    día. Se conserva lo que hoy no se vuelve a mirar: los movimientos de antes de la ventana y los presupuestos de antes del
    mes pasado. Lo revisado no se toca: es el historial, y evita que el mismo aviso vuelva."""
    as_of = periods.as_of_date(conn)
    ventana, mes_pasado = (_window(as_of), f"{periods.prev_month(periods.month_of(as_of))}-01") if as_of else ("", "")

    def se_recalcula(a: sqlite3.Row) -> bool:
        if a["transaction_id"] is not None:
            return a["date"] > ventana
        return not a["type"].startswith("budget") or a["date"] >= mes_pasado

    claves = {a.dedup_key for a in alerts}
    guardados = conn.execute("SELECT * FROM alerts").fetchall()
    with conn:
        conn.executemany("DELETE FROM alerts WHERE id = ?",
                         [(a["id"],) for a in guardados
                          if not a["acknowledged"] and a["dedup_key"] not in claves and se_recalcula(a)])
        conn.executemany(
            "INSERT INTO alerts (type, severity, date, transaction_id, message, dedup_key) VALUES (?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(dedup_key) DO UPDATE SET severity = excluded.severity, date = excluded.date, message = excluded.message"
            " WHERE acknowledged = 0 AND (severity, date, message) IS NOT (excluded.severity, excluded.date, excluded.message)",
            [(a.type, a.severity, a.date, a.transaction_id, a.message, a.dedup_key) for a in alerts])
    return len(claves - {a["dedup_key"] for a in guardados})


def pending_alerts(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM alerts WHERE acknowledged = 0 ORDER BY"
        " CASE severity WHEN 'critical' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END, date DESC"
    ).fetchall()


DE_UN_CARGO = {"anomalous_amount": "un cargo más alto de lo habitual", "duplicate_charge": "un cargo que parece cobrado dos veces",
               "bank_fee": "una comisión del banco"}


def mensaje_para_modelo(a: sqlite3.Row) -> str:
    """A un modelo no le llegan ni el saldo previsto ni el importe y el día de un movimiento suelto: solo de qué va el aviso."""
    if a["type"] == "negative_balance":
        return "saldo previsto negativo en los próximos días"
    if a["type"] in DE_UN_CARGO:
        return f"{a['message'].split(': ')[0]}: {DE_UN_CARGO[a['type']]} (el importe y el día, en Avisos)"
    if a["type"].startswith("budget"):  # el aviso guardado lleva el nombre en el idioma de la página
        return f"{a['dedup_key'].split('|')[1]}: {a['message'].rsplit(': ', 1)[-1]}"
    return a["message"]


def acknowledge(conn: sqlite3.Connection, alert_id: int | None = None) -> int:
    with conn:
        if alert_id is None:
            cur = conn.execute("UPDATE alerts SET acknowledged = 1 WHERE acknowledged = 0")
        else:
            cur = conn.execute("UPDATE alerts SET acknowledged = 1 WHERE id = ?", (alert_id,))
    return cur.rowcount
