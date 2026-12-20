"""Previsión sencilla y explicable: recurrentes conocidos + medias de lo variable.

- Fin del mes en curso: lo ya gastado + recurrentes que vencen en lo que queda +
  gasto variable medio por día de los últimos meses completos × días restantes.
- Próximos meses: fijo normalizado de los recurrentes activos + variable medio +
  ingresos medios. Sin modelos estadísticos opacos: cada cifra se puede reproducir.
"""

import sqlite3
from dataclasses import dataclass
from itertools import accumulate

from moooney.analytics import periods
from moooney.analytics.metrics import EXPENSE_FLOWS, MonthSummary, monthly_summary
from moooney.analytics.recurring import active_keys

HISTORY_MONTHS = 3


@dataclass
class MonthEndForecast:
    month: str
    day: int
    days_in_month: int
    spent: float
    fixed_spent: float
    variable_spent: float
    fixed_pending: float
    variable_expected_rest: float
    income_so_far: float
    income_pending: float
    history_months: int

    @property
    def expenses(self) -> float:
        return self.spent + self.fixed_pending + self.variable_expected_rest

    @property
    def income(self) -> float:
        return self.income_so_far + self.income_pending

    @property
    def net(self) -> float:
        return self.income - self.expenses


def full_months_before(conn: sqlite3.Connection, month: str, n: int, *, as_of: str,
                       first: str | None, cortar: bool = False) -> list[MonthSummary]:
    """Los últimos n meses completos anteriores a `month` (puede devolver menos). Con `cortar`, los huecos
    se miran solo con los datos hasta as_of (la nota de una fecha pasada no cambia al importar más)."""
    keys = active_keys(conn)
    out: list[MonthSummary] = []
    cur = month
    while len(out) < n:
        cur = periods.prev_month(cur)
        if first is not None and cur < periods.month_of(first):
            break
        if periods.is_full_month(cur, as_of, first) and not _has_gap(conn, cur, as_of if cortar else None):
            out.append(monthly_summary(conn, cur, as_of=as_of, first=first, recurring=keys))
    return list(reversed(out))


def _has_gap(conn: sqlite3.Connection, month: str, as_of: str | None = None) -> bool:
    """El mes no tiene datos, o una cuenta con saldo que tiene datos antes y después no tiene ninguno en él
    (un extracto sin exportar): contarlo como completo metería ceros en las medias."""
    lo, hi = periods.month_bounds(month)
    rows = conn.execute(
        "SELECT MIN(date) AS a, MAX(date) AS b, SUM(date BETWEEN ? AND ?) AS n FROM transactions"
        " WHERE account NOT LIKE 'tarjeta%' AND date <= ? GROUP BY account", (lo, hi, as_of or "9999-12-31")).fetchall()
    if not any(r["n"] for r in rows):
        return True
    return any(r["a"] < lo and r["b"] > hi and not r["n"] for r in rows)


def _avg(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _trimmed_avg(values: list[float], frac: float = 1 / 6) -> float:
    """Media recortada: descarta el `frac` de meses más bajos y más altos (2 de 12) antes de promediar, para
    que una gran inversión o un gasto puntual no fijen el ritmo de la proyección a años vista. Con menos de
    6 meses no se recorta (no hay de dónde): media simple."""
    if len(values) < 6:
        return _avg(values)
    k = int(len(values) * frac)
    return _avg(sorted(values)[k:len(values) - k])


# Veces que cae un recurrente desde next_expected hasta la fecha del parámetro (incluida): un semanal
# que vence el 16 cae el 16, el 23 y el 30.
TIMES_SQL = "(1 + CAST((julianday(?) - julianday(next_expected)) / MAX(period_days, 1) AS INTEGER))"


def _pending_recurring(conn: sqlite3.Connection, start_excl: str, end_incl: str,
                       flows: tuple[str, ...]) -> float:
    """Suma (en positivo) de recurrentes activos con vencimiento en (start, end]."""
    ph = ",".join("?" for _ in flows)
    row = conn.execute(
        f"SELECT COALESCE(SUM(ABS(amount_avg) * {TIMES_SQL}), 0) AS s FROM recurring WHERE active = 1"
        f" AND flow_type IN ({ph}) AND next_expected > ? AND next_expected <= ?",
        (end_incl, *flows, start_excl, end_incl),
    ).fetchone()
    return float(row["s"])


def forecast_month_end(conn: sqlite3.Connection, as_of: str, *, first: str | None = None) -> MonthEndForecast:
    month = periods.month_of(as_of)
    _, last_day = periods.month_bounds(month)
    dim = periods.days_in_month(month)
    day = int(as_of[8:10])
    keys = active_keys(conn)
    cur = monthly_summary(conn, month, as_of=as_of, first=first, recurring=keys)
    history = full_months_before(conn, month, HISTORY_MONTHS, as_of=as_of, first=first)
    variable_per_day = _avg([h.variable_expenses / periods.days_in_month(h.month) for h in history])
    rest_days = max(dim - day, 0)
    return MonthEndForecast(
        month=month, day=day, days_in_month=dim,
        spent=cur.expenses, fixed_spent=cur.fixed_expenses, variable_spent=cur.variable_expenses,
        fixed_pending=_pending_recurring(conn, as_of, last_day, EXPENSE_FLOWS),
        variable_expected_rest=variable_per_day * rest_days,
        income_so_far=cur.income,
        income_pending=_pending_recurring(conn, as_of, last_day, ("income",)),
        history_months=len(history),
    )


def usual_income(conn: sqlite3.Connection, as_of: str, *, first: str | None = None) -> float:
    """Ingresos medios de los últimos meses completos: con qué cuenta «si cobras como siempre»."""
    history = full_months_before(conn, periods.month_of(as_of), HISTORY_MONTHS, as_of=as_of, first=first)
    return _avg([h.income for h in history])


def last_balance(conn: sqlite3.Connection) -> float | None:
    """Saldo actual: suma del último saldo conocido de cada cuenta (varios bancos)."""
    cuentas = [a for (a,) in conn.execute("SELECT DISTINCT account FROM transactions")]
    saldos = [b for a in cuentas if (b := account_balance(conn, a)) is not None]
    return sum(saldos) if saldos else None


def account_balance(conn: sqlite3.Connection, account: str, until: str | None = None) -> float | None:
    """Último saldo de una cuenta (hasta `until` incluido, si se da). El Santander exporta del más reciente
    al más antiguo y otros bancos al revés, así que el orden de carga no sirve dentro del día: el último
    movimiento es aquel cuyo saldo no es el saldo de partida (saldo - importe) de ningún otro del mismo día."""
    hasta = until or "9999-12-31"
    rows = conn.execute(
        "SELECT id, amount, balance FROM transactions WHERE account = ? AND balance IS NOT NULL AND date ="
        " (SELECT MAX(date) FROM transactions WHERE account = ? AND balance IS NOT NULL AND date <= ?)"
        " ORDER BY id DESC",
        (account, account, hasta)).fetchall()
    return _closing(rows)


def _closing(rows: list[sqlite3.Row], apertura: float | None = None) -> float | None:
    """Saldo de cierre de los movimientos de un día (ordenados por id DESC). Si el día queda a cero
    (cierra como abrió) todos los saldos son de partida de otro: con la apertura conocida, el cierre es
    apertura + suma de importes."""
    if not rows:
        return None
    previos = {round(float(r["balance"]) - float(r["amount"]), 2) for r in rows}
    finales = [r for r in rows if round(float(r["balance"]), 2) not in previos]
    if len(finales) != 1 and apertura is not None:
        cierre = round(apertura + sum(float(r["amount"]) for r in rows), 2)
        finales = [r for r in rows if round(float(r["balance"]), 2) == cierre]
    return float((finales[0] if len(finales) == 1 else rows[0])["balance"])


def closing_balances(conn: sqlite3.Connection, account: str, lo: str, hi: str) -> dict[str, float]:
    """Saldo de cierre de cada día con movimientos con saldo entre lo y hi, con la misma regla que
    account_balance: un negativo dentro del día que se cubre ese mismo día no cuenta."""
    por_dia: dict[str, list[sqlite3.Row]] = {}
    for r in conn.execute(
            "SELECT date, id, amount, balance FROM transactions WHERE account = ? AND balance IS NOT NULL"
            " AND date BETWEEN ? AND ? ORDER BY date, id DESC", (account, lo, hi)):
        por_dia.setdefault(r["date"], []).append(r)
    out: dict[str, float] = {}
    apertura = account_balance(conn, account, until=periods.add_days(lo, -1))
    for d, rows in por_dia.items():
        out[d] = apertura = _closing(rows, apertura)
    return out


def runway_months(conn: sqlite3.Connection, as_of: str, *, first: str | None = None) -> float | None:
    """Meses que aguanta el saldo actual sin ingresos, al ritmo de gasto medio reciente."""
    balance = last_balance(conn)
    history = full_months_before(conn, periods.month_of(as_of), HISTORY_MONTHS, as_of=as_of, first=first)
    avg_exp = _avg([h.expenses for h in history])
    if balance is None or avg_exp <= 0:
        return None
    return max(balance, 0.0) / avg_exp


def monthly_balances(conn: sqlite3.Connection, months: list[str]) -> list[float | None]:
    """Saldo de cierre de cada mes (suma de todas las cuentas): el último saldo conocido de cada cuenta
    hasta el último día del mes. Es el saldo real, no el ahorro atribuido: nunca empieza en 0 y no puede
    quedar en negativo por acumular. None si todavía no hay movimientos con saldo."""
    cuentas = [a for (a,) in conn.execute("SELECT DISTINCT account FROM transactions")]
    out: list[float | None] = []
    for m in months:
        last_day = periods.month_bounds(m)[1]
        total, alguno = 0.0, False
        for a in cuentas:
            b = account_balance(conn, a, until=last_day)
            if b is not None:
                total += b
                alguno = True
        out.append(round(total, 2) if alguno else None)
    return out


def savings_track(conn: sqlite3.Connection, as_of: str, *, first: str | None = None) -> dict:
    """Lo ahorrado mes a mes desde el primer dato, acumulado y separado en lo que se queda en la cuenta
    (ahorro neto menos lo que va a inversión) y lo aportado a inversión, más la media mensual de ambos en
    los 12 últimos meses completos. Solo flujos de la cuenta: lo que valen las inversiones no se ve.
    `saldo` es el saldo real de cierre de cada mes (la cuenta de banco, no el ahorro atribulado)."""
    cur, m = periods.month_of(as_of), periods.month_of(first or as_of)
    months = []
    while m <= cur:
        months.append(m)
        m = periods.next_month(m)
    keys = active_keys(conn)
    rows = [monthly_summary(conn, m, as_of=as_of, first=first, recurring=keys) for m in months]
    full = [r for r in rows if r.full_month][-12:]
    return {
        "months": months,
        "cuenta": [round(x, 2) for x in accumulate(r.net - r.investment for r in rows)],
        "invertido": [round(x, 2) for x in accumulate(r.investment for r in rows)],
        "saldo": monthly_balances(conn, months),
        # medias recortadas (ver _trimmed_avg); la de la cuenta es neto − inversión para que cuadren
        "media_cuenta": round(_trimmed_avg([r.net for r in full]) - _trimmed_avg([r.investment for r in full]), 2),
        "media_inversion": round(_trimmed_avg([r.investment for r in full]), 2),
        "media_simple_cuenta": round(_avg([r.net - r.investment for r in full]), 2),
        "media_simple_inversion": round(_avg([r.investment for r in full]), 2),
        "meses_media": len(full),
    }

def project_savings(cuenta: float, neto: float, aporte: float, n: int, inv0: float, rate: float = 0.0) -> dict:
    """Proyecta n meses la cuenta y la inversión como un solo dinero: cada mes entra el ahorro neto medio
    (`neto`, antes de invertir) y sale la aportación deseada (`aporte`), pero la aportación nunca supera lo
    que hay disponible (saldo + neto): con la cuenta a 0 solo se puede invertir lo que se ahorra. Devuelve
    `cuenta`, `pot` (inversión con rentabilidad anual `rate`), `aportado` (suma aportada en la proyección)
    y `mes_suelo` (primer mes en que la aportación se recorta, o None). Misma regla que la gráfica."""
    rm = (1 + rate) ** (1 / 12) - 1
    pot, aportado, mes_suelo = inv0, 0.0, None
    for k in range(1, n + 1):
        disponible = cuenta + neto
        inv = aporte if aporte <= 0 else min(aporte, max(0.0, disponible))
        if inv < aporte or disponible < 0:
            mes_suelo = mes_suelo or k
        cuenta = max(0.0, disponible - inv)
        pot, aportado = pot * (1 + rm) + inv, aportado + inv
    return {"cuenta": cuenta, "pot": pot, "aportado": aportado, "mes_suelo": mes_suelo}


def savings_summary(conn: sqlite3.Connection, as_of: str, *, first: str | None = None, years: int = 10,
                    rate: float | None = None) -> dict:
    """Las cifras de «Ahorro e inversión» para el asistente y la lectura de Tendencias, con la proyección
    ya hecha (los modelos no calculan). `rate` es la rentabilidad anual que supone el usuario (0.04 = 4 %);
    sin ella la inversión se proyecta solo con lo aportado. La cuenta se proyecta desde el saldo real
    (`saldo_real_cuenta`) si se conoce; si el ritmo medio la vacía, toca suelo en 0 y salta
    `cuenta_se_vacia_antes`."""
    t = savings_track(conn, as_of, first=first)
    cuenta, inv, mc, mi = t["cuenta"][-1], t["invertido"][-1], t["media_cuenta"], t["media_inversion"]
    saldos = [b for b in t.get("saldo") or [] if b is not None]
    saldo_hoy = saldos[-1] if saldos else None
    out = {"desde": t["months"][0], "ahorrado_total": round(cuenta + inv), "en_la_cuenta": round(cuenta),
           "saldo_real_cuenta": round(saldo_hoy) if saldo_hoy is not None else None,
           "aportado_a_inversion": round(inv), "media_al_mes_a_la_cuenta": round(mc),
           "media_al_mes_a_inversion": round(mi), "meses_de_la_media": t["meses_media"]}
    if len(t["months"]) > 12:
        out["hace_un_anio"] = {"en_la_cuenta": round(t["cuenta"][-13]), "aportado_a_inversion": round(t["invertido"][-13])}
    n = years * 12
    # La cuenta se proyecta desde el saldo real si se conoce (el ahorro atribuido puede quedar en negativo
    # y no es lo que hay en el banco) y la inversión sale de ese mismo dinero: ver `project_savings`.
    base = saldo_hoy if saldo_hoy is not None else cuenta
    sim = project_savings(base, mc + mi, mi, n, inv, rate or 0.0)
    proy = {"anios": years, "en_la_cuenta": round(sim["cuenta"]),
            "inversion_solo_aportado": round(inv + sim["aportado"])}
    if sim["mes_suelo"] is not None:
        proy["cuenta_se_vacia_antes"] = True
        proy["meses_hasta_vaciarse"] = sim["mes_suelo"]
        proy["aportacion_mensual_tras_vaciarse"] = round(max(0.0, mc + mi))
    if rate is not None:
        proy |= {"rentabilidad_anual_supuesta_pct": round(rate * 100, 2), "inversion_con_intereses": round(sim["pot"])}
    out["proyeccion_si_sigue_igual"] = proy
    return out
