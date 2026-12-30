"""Previsión sencilla y explicable: recurrentes conocidos + medias de lo variable.

- Fin del mes en curso: lo ya gastado y cobrado + recurrentes que faltan por ver +
  gasto variable medio y demás ingresos de un mes normal, por día × días que faltan por ver.
  Si el extracto de una cuenta acaba antes que los demás, lo suyo falta desde ese día.
- Próximos meses: fijo normalizado de los recurrentes activos + variable medio +
  ingresos medios. Sin modelos estadísticos opacos: cada cifra se puede reproducir.
"""

import sqlite3
from dataclasses import dataclass
from itertools import accumulate
from statistics import median

from moooney.analytics import investments, periods
from moooney.analytics.metrics import EXPENSE_FLOWS, MonthSummary, monthly_summary
from moooney.analytics.recurring import fixed_keys, load_recurring, por_ver
from moooney.db import repo
from moooney.db.memoria import recuerda
from moooney.dinero import redondea
from moooney.idioma import _

HISTORY_MONTHS = 3
# Los apuntes con saldo, también los apartados: quitar uno de las cuentas no cambia el saldo que dio el banco, y sin él la cadena del
# día se rompe. Si está repetido (el mismo saldo en otro que sigue), sobra.
CON_SALDO = ("(SELECT id, account, date, amount, balance, 0 AS apartado FROM transactions WHERE balance IS NOT NULL"
             " UNION ALL SELECT id, account, date, amount, balance, 1 FROM transactions_removed r WHERE balance IS NOT NULL AND NOT EXISTS"
             " (SELECT 1 FROM transactions t WHERE t.account = r.account AND t.date = r.date AND t.amount = r.amount AND t.balance = r.balance))")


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
    income_expected_rest: float
    history_months: int
    sin_extracto: dict[str, str]  # {cuenta: último día que se conoce} de las que acaban antes que las demás

    @property
    def expenses(self) -> float:
        return self.spent + self.fixed_pending + self.variable_expected_rest

    @property
    def income(self) -> float:
        return self.income_so_far + self.income_pending + self.income_expected_rest

    @property
    def net(self) -> int:
        # es una estimación, en euros enteros: la resta de las dos cifras que se enseñan, para que cuadre a la vista
        return redondea(self.income) - redondea(self.expenses)


def full_months_before(conn: sqlite3.Connection, month: str, n: int, *, as_of: str,
                       first: str | None, cortar: bool = False, recurring: set[str] | None = None) -> list[MonthSummary]:
    """Los últimos n meses completos anteriores a `month` (puede devolver menos). Con `cortar`, los huecos
    se miran solo con los datos hasta as_of (la nota de una fecha pasada no cambia al importar más)."""
    keys = fixed_keys(conn) if recurring is None else recurring
    full = periods.full_months(conn, as_of, first, until=as_of if cortar else None)
    return [monthly_summary(conn, m, as_of=as_of, first=first, recurring=keys, full=full)
            for m in sorted(m for m in full if m < month)[-n:]]


def _avg(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _trimmed_avg(values: list[float], frac: float = 1 / 6) -> float:
    """Media recortada: descarta el `frac` de meses más bajos y más altos (2 de 12) antes de promediar, para que una aportación suelta
    no se repita cada mes en la proyección. Con menos de 6 meses no se recorta (no hay de dónde): media simple."""
    if len(values) < 6:
        return _avg(values)
    k = int(len(values) * frac)
    return _avg(sorted(values)[k:len(values) - k])


def en_el_cobro(conn: sqlite3.Connection, as_of: str) -> set[str]:
    """Las tarjetas atrasadas cuyo cobro de este mes, llegado o por llegar, cuenta entero como gasto porque aún no está su detalle: ya hace
    de sus compras del mes, y estimar además lo que falta de ellas sería contarlas dos veces."""
    faltan = {c for c, (_, falta) in periods.coverage(conn, as_of).items() if falta and c.startswith(repo.CARD_ACCOUNT_PREFIX)}
    if not faltan:
        return set()
    inicio, fin = periods.month_bounds(as_of[:7])
    esperados = {r["key"] for r in load_recurring(conn, as_of)
                 if r["flow_type"] == "card_settlement" and any(d >= inicio for d in por_ver(r, as_of, fin))}
    return faltan & {c for dia, k, cuentas in repo.cobros_sin_detalle(conn) if inicio <= dia <= as_of or k in esperados for c in cuentas}


def recurrentes_por_ver(conn: sqlite3.Connection, as_of: str, flows: tuple[str, ...], aparte: set[str] = frozenset()) -> dict[str | None, float]:
    """{categoría: euros, en positivo} de los recurrentes activos que faltan por ver en el mes de `as_of`. `aparte`: `en_el_cobro`."""
    inicio, fin = periods.month_bounds(as_of[:7])
    out: dict[str | None, float] = {}
    for r in load_recurring(conn, as_of):
        if r["flow_type"] in flows and r["account"] not in aparte:
            veces = sum(d >= inicio for d in por_ver(r, as_of, fin))
            out[r["category"]] = out.get(r["category"], 0.0) + abs(float(r["amount_avg"])) * veces
    return out


def variable_al_dia(conn: sqlite3.Connection, history: list[str], keys: set[str], aparte: set[str]) -> dict[tuple[str, str], float]:
    """{(cuenta, categoría): euros al día} de lo que se gasta de media en los meses `history`, sin lo fijo (`keys`) ni las cuentas
    `aparte` (`en_el_cobro`). Si en una categoría han devuelto más de lo gastado, nada: una devolución no se repite cada mes. Salvo los
    Bizum, si es lo normal: quien adelanta las cenas lo hace todos los meses, y sin eso la previsión solo contaría lo que paga."""
    flujos, fijas = (",".join("?" for _ in xs) for xs in (EXPENSE_FLOWS, keys))
    out: dict[tuple[str, str], float] = {}
    bizum: dict[tuple[str, str], float] = {}
    bizum_mes: dict[str, dict[str, float]] = {}
    for m in history:
        for r in conn.execute(
                "SELECT account, COALESCE(category, '(sin categoría)') AS c, -SUM(amount) AS gasto,"
                " -SUM(CASE WHEN concept_clean LIKE 'BIZUM %' THEN amount ELSE 0 END) AS bizum FROM transactions"
                f" WHERE date BETWEEN ? AND ? AND flow_type IN ({flujos}) AND COALESCE(concept_clean, '') NOT IN ({fijas}) GROUP BY 1, 2",
                (*periods.month_bounds(m), *EXPENSE_FLOWS, *keys)):
            if r["account"] not in aparte:
                k, dias = (r["account"], r["c"]), periods.days_in_month(m)
                out[k] = out.get(k, 0.0) + r["gasto"] / dias / len(history)
                bizum[k] = bizum.get(k, 0.0) + r["bizum"] / dias / len(history)
                meses = bizum_mes.setdefault(r["c"], dict.fromkeys(history, 0.0))
                meses[m] += r["bizum"] / dias
    total: dict[str, float] = {}
    for (_c, c), v in out.items():
        total[c] = total.get(c, 0.0) + v
    # la mediana, no la media, para que uno suelto y grande no se repita; con uno o dos meses no se sabe qué es lo normal
    vuelve = {c: normal / (sum(meses.values()) / len(history)) for c, meses in bizum_mes.items()
              if len(history) > 2 and (normal := median(meses.values())) < 0 and sum(meses.values()) < 0}
    return {k: v if total[k[1]] > 0 else bizum[k] * vuelve[k[1]] for k, v in out.items() if total[k[1]] > 0 or k[1] in vuelve}


def ingreso_al_dia(conn: sqlite3.Connection, history: list[str]) -> dict[str, float]:
    """{cuenta: euros al día} de lo que entra en un mes normal además de la nómina y los ingresos recurrentes, que se esperan en su fecha:
    reembolsos, ventas, bizums. Sin esto, la previsión contaba todo el gasto y solo una parte de lo que entra. Es la mediana de los meses
    `history`, no la media, para que un ingreso suelto grande no se repita cada mes."""
    out: dict[str, dict[str, float]] = {}
    for m in history:
        for r in conn.execute(
                "SELECT account, SUM(amount) AS entra FROM transactions WHERE date BETWEEN ? AND ? AND flow_type = 'income'"
                " AND COALESCE(subcategory, '') != 'nomina' AND category IS NOT NULL"  # sin categoría puede ser la nómina, y contaría dos veces
                " AND COALESCE(concept_clean, '') NOT IN (SELECT key FROM recurring WHERE flow_type = 'income') GROUP BY 1",
                periods.month_bounds(m)):
            out.setdefault(r["account"], {})[m] = r["entra"] / periods.days_in_month(m)
    return {cuenta: al_dia for cuenta, meses in out.items() if (al_dia := median(meses.get(m, 0.0) for m in history)) > 0}


def dias_por_ver(visto: dict[str, tuple[str, bool]], cuenta: str, as_of: str) -> int:
    """Los días del mes de `as_of` que aún no se conocen de una cuenta; si su extracto va atrasado (`periods.coverage`), desde que acaba."""
    hasta, falta = visto.get(cuenta, (as_of, False))
    dia = as_of if not falta else hasta if hasta[:7] == as_of[:7] else "00"
    return periods.days_in_month(as_of[:7]) - int(dia[-2:])


def variable_por_ver(conn: sqlite3.Connection, as_of: str, history: list[str], keys: set[str], aparte: set[str]) -> dict[str, float]:
    """{categoría: euros} del gasto variable que falta por ver en el mes de `as_of`: lo que se gasta de media al día por los días
    que quedan. La misma cuenta en la previsión y en Plan."""
    visto = periods.coverage(conn, as_of)
    out: dict[str, float] = {}
    for (cuenta, categoria), al_dia in variable_al_dia(conn, history, keys, aparte).items():
        out[categoria] = out.get(categoria, 0.0) + al_dia * dias_por_ver(visto, cuenta, as_of)
    return out


@recuerda
def forecast_month_end(conn: sqlite3.Connection, as_of: str, *, first: str | None = None) -> MonthEndForecast | None:
    """None si el mes ya está completo, que no queda nada por prever, o si no lo está ninguno: sin ritmo, saldría lo ya gastado."""
    month = periods.month_of(as_of)
    keys = fixed_keys(conn, liquidaciones=True)
    cur = monthly_summary(conn, month, as_of=as_of, first=first, recurring=keys)
    history = full_months_before(conn, month, HISTORY_MONTHS, as_of=as_of, first=first, recurring=keys)
    if not history or cur.full_month:
        return None
    aparte, visto, meses = en_el_cobro(conn, as_of), periods.coverage(conn, as_of), [h.month for h in history]
    return MonthEndForecast(
        month=month, day=int(as_of[8:10]), days_in_month=periods.days_in_month(month),
        spent=cur.expenses, fixed_spent=cur.fixed_expenses, variable_spent=cur.variable_expenses,
        fixed_pending=sum(recurrentes_por_ver(conn, as_of, EXPENSE_FLOWS, aparte).values()),
        variable_expected_rest=sum(variable_por_ver(conn, as_of, meses, keys, aparte).values()),
        income_so_far=cur.income,
        income_pending=sum(recurrentes_por_ver(conn, as_of, ("income",)).values()),
        income_expected_rest=sum(al_dia * dias_por_ver(visto, c, as_of) for c, al_dia in ingreso_al_dia(conn, meses).items()),
        history_months=len(history),
        sin_extracto={c: d for c, (d, falta) in visto.items() if falta},
    )


def usual_income(conn: sqlite3.Connection, as_of: str, *, first: str | None = None) -> float | None:
    """Ingresos medios de los últimos meses completos: con qué cuenta «si cobras como siempre»."""
    history = full_months_before(conn, periods.next_month(periods.month_of(as_of)), HISTORY_MONTHS, as_of=as_of, first=first)
    return _avg([h.income for h in history]) if history else None


def proximos(conn: sqlite3.Connection, as_of: str) -> list[dict]:
    """Lo que entra y sale de aquí a 30 días, por orden, y lo que `queda` en el banco después de cada cosa: los recurrentes y el
    cobro de las tarjetas. Lo que ya tocaba en una cuenta cuyo extracto acaba antes tampoco está en el saldo: va delante, en una
    línea por cuenta. Es el calendario de Avisos, y el aviso de saldo negativo sale de esta misma lista.

    shortcut: lo que se paga con tarjeta resta el día de la compra, no el del cobro; el aviso puede llegar pronto, nunca tarde."""
    hasta = periods.add_days(as_of, 30)
    ya_tocaban: dict[tuple[str, bool], dict] = {}
    vienen = [{"key": _("Cobro de la {cuenta}", cuenta=cuenta), "account": cuenta, "next_expected": dia, "amount_avg": importe, "flow_type": "card_settlement"}
              for dia, cuenta, importe in repo.pending_card_charges(conn) if importe and dia <= hasta]
    for r in load_recurring(conn, as_of):
        for dia in por_ver(r, as_of, hasta):
            if dia > as_of:
                vienen.append({**r, "account": None, "next_expected": dia})
                continue
            fila = ya_tocaban.setdefault((r["account"], r["flow_type"] == "income"), {
                "key": _("Ya tocaban en {cuenta}", cuenta=r["account"]), "account": r["account"], "next_expected": as_of, "amount_avg": 0.0,
                "flow_type": r["flow_type"], "faltan": 0, "visto": r["visto"]})
            fila["amount_avg"], fila["faltan"] = fila["amount_avg"] + r["amount_avg"], fila["faltan"] + 1
    # de lo que ya tocaba, primero lo que entra: es pasado y solo importa cómo queda; de lo que viene el mismo día, primero lo que sale
    filas = [*sorted(ya_tocaban.values(), key=lambda r: -r["amount_avg"]), *sorted(vienen, key=lambda r: (r["next_expected"], r["amount_avg"]))]
    queda = last_balance(conn) or 0.0
    for r in filas:
        queda += r["amount_avg"]
        r["queda"] = queda
    return filas


def saldo_previsto(conn: sqlite3.Connection, as_of: str, *, first: str | None = None) -> list[dict]:
    """El saldo de cada uno de los 30 días que siguen a `as_of`: `cobros`, con lo que se sabe que entra y sale (el «queda» de
    `proximos`, el mismo que en Avisos), y `saldo`, restando además lo que se gasta de media y sumando lo demás que entra en un mes normal
    (`otros`). Una compra con tarjeta sale de la cuenta el día en que el banco la cobra; si no se sabe cuál es, el de la compra. Vacía sin
    saldo o sin un mes completo."""
    hoy = last_balance(conn)
    history = [h.month for h in full_months_before(conn, periods.month_of(as_of), HISTORY_MONTHS, as_of=as_of, first=first)]
    if hoy is None or not history:
        return []
    filas, visto = proximos(conn, as_of), periods.coverage(conn, as_of)
    cobro = {cuenta: dia for dia, cuenta, _ in repo.pending_card_charges(conn)}
    ritmo: dict[str, float] = {}
    for (cuenta, _c), al_dia in variable_al_dia(conn, history, fixed_keys(conn, liquidaciones=True), en_el_cobro(conn, as_of)).items():
        ritmo[cuenta] = ritmo.get(cuenta, 0.0) + al_dia
    ingreso = ingreso_al_dia(conn, history)

    def desde(cuenta: str) -> str:
        hasta, falta = visto.get(cuenta, (as_of, False))
        return hasta if falta else as_of

    out = []
    for i in range(1, 31):
        dia, gasto = periods.add_days(as_of, i), 0.0
        for cuenta, al_dia in ritmo.items():
            fin = cobro.get(cuenta, dia)  # hasta el día del cobro, lo comprado con la tarjeta aún no ha salido; lo de después va en el siguiente
            if fin <= dia:
                gasto += al_dia * periods.dias_entre(desde(cuenta), fin)
        otros = sum(al_dia * periods.dias_entre(desde(cuenta), dia) for cuenta, al_dia in ingreso.items())
        cobros = next((r["queda"] for r in reversed(filas) if r["next_expected"] <= dia), hoy)
        out.append({"date": dia, "cobros": round(cobros, 2), "otros": round(otros, 2), "saldo": round(cobros - gasto + otros, 2)})
    return out


def saldos_diarios(conn: sqlite3.Connection, lo: str, hi: str) -> list[tuple[str, float]]:
    """[(día, saldo)] de todas las cuentas juntas: el último conocido de cada una y, antes de su primer extracto, el de apertura. Si no,
    la cuenta que empieza a mitad parecería dinero que ha entrado ese día."""
    cuentas = [(_apertura(conn, a) if (antes := account_balance(conn, a, until=periods.add_days(lo, -1))) is None else antes,
                closing_balances(conn, a, lo, hi)) for (a,) in conn.execute("SELECT DISTINCT account FROM transactions").fetchall()]
    ultimo, out, dia = [antes for antes, _ in cuentas], [], lo
    while dia <= hi:
        ultimo = [cierres.get(dia, u) for u, (_, cierres) in zip(ultimo, cuentas, strict=True)]
        hay = [u for u in ultimo if u is not None]
        if hay:
            out.append((dia, round(sum(hay), 2)))
        dia = periods.add_days(dia, 1)
    return out


def last_balance(conn: sqlite3.Connection) -> float | None:
    """Saldo actual: suma del último saldo conocido de cada cuenta (varios bancos)."""
    cuentas = [a for (a,) in conn.execute("SELECT DISTINCT account FROM transactions")]
    saldos = [b for a in cuentas if (b := account_balance(conn, a)) is not None]
    return sum(saldos) if saldos else None


def account_balance(conn: sqlite3.Connection, account: str, until: str | None = None) -> float | None:
    """Último saldo de una cuenta (hasta `until` incluido, si se da). El Santander exporta del más reciente
    al más antiguo y otros bancos al revés, así que el orden de carga no sirve dentro del día: el último
    movimiento es aquel cuyo saldo no es el saldo de partida (saldo - importe) de ningún otro del mismo día. Si ese día no
    está claro, hace falta el cierre del anterior: se va hacia atrás hasta uno que lo esté (como mucho, 30 días con apuntes)."""
    hasta, dias = until or "9999-12-31", []
    while len(dias) < 30 and (rows := conn.execute(
            f"SELECT date, amount, balance FROM {CON_SALDO} WHERE account = ? AND date = (SELECT MAX(d) FROM"
            " (SELECT MAX(date) AS d FROM transactions WHERE account = ? AND date <= ? AND balance IS NOT NULL UNION ALL"
            " SELECT MAX(date) FROM transactions_removed WHERE account = ? AND date <= ? AND balance IS NOT NULL))"
            " ORDER BY apartado, id DESC", (account, account, hasta, account, hasta)).fetchall()):
        dias.append(rows)
        if len(_finales(rows)) == 1:
            break
        hasta = periods.add_days(rows[0]["date"], -1)
    saldo = None
    for rows in reversed(dias):
        saldo = _closing(rows, saldo)
    return saldo


def _finales(rows: list[sqlite3.Row]) -> list[sqlite3.Row]:
    """Los movimientos del día cuyo saldo no es el de partida de ningún otro. Si hay uno solo, es el último."""
    previos = {round(float(r["balance"]) - float(r["amount"]), 2) for r in rows}
    return [r for r in rows if round(float(r["balance"]), 2) not in previos]


def _closing(rows: list[sqlite3.Row], apertura: float | None = None) -> float | None:
    """Saldo de cierre de los movimientos de un día (ordenados por id DESC). Si unos se compensan con otros (una compra y su
    devolución) no hay un último claro: con la apertura conocida, el cierre es apertura + suma de importes."""
    if not rows:
        return None
    finales = _finales(rows)
    if len(finales) != 1 and apertura is not None:
        cierre = round(apertura + sum(float(r["amount"]) for r in rows), 2)
        finales = [r for r in rows if round(float(r["balance"]), 2) == cierre][:1]
    return float((finales[0] if len(finales) == 1 else rows[0])["balance"])


def closing_balances(conn: sqlite3.Connection, account: str, lo: str, hi: str) -> dict[str, float]:
    """Saldo de cierre de cada día con movimientos con saldo entre lo y hi, con la misma regla que
    account_balance: un negativo dentro del día que se cubre ese mismo día no cuenta."""
    por_dia: dict[str, list[sqlite3.Row]] = {}
    for r in conn.execute(
            f"SELECT date, amount, balance FROM {CON_SALDO} WHERE account = ? AND date BETWEEN ? AND ?"
            " ORDER BY date, apartado, id DESC", (account, lo, hi)):
        por_dia.setdefault(r["date"], []).append(r)
    out: dict[str, float] = {}
    apertura = account_balance(conn, account, until=periods.add_days(lo, -1))
    for d, rows in por_dia.items():
        out[d] = apertura = _closing(rows, apertura)
    return out


def runway_months(conn: sqlite3.Connection, as_of: str, *, first: str | None = None) -> float | None:
    """Meses que aguanta el saldo actual sin ingresos, al ritmo de gasto medio reciente."""
    balance = last_balance(conn)
    history = full_months_before(conn, periods.next_month(periods.month_of(as_of)), HISTORY_MONTHS, as_of=as_of, first=first)
    avg_exp = _avg([h.expenses for h in history])
    if balance is None or avg_exp <= 0:
        return None
    return max(balance, 0.0) / avg_exp


def monthly_balances(conn: sqlite3.Connection, months: list[str]) -> list[float | None]:
    """Saldo de cierre de cada mes (suma de todas las cuentas): el último saldo conocido de cada cuenta
    hasta el último día del mes. Es el saldo real, no el ahorro atribuido: nunca empieza en 0 y no puede
    quedar en negativo por acumular. None si todavía no hay movimientos con saldo."""
    if not months:
        return []
    lo, hi = periods.month_bounds(months[0])[0], periods.month_bounds(months[-1])[1]
    cuentas = []
    for (a,) in conn.execute("SELECT DISTINCT account FROM transactions").fetchall():
        cierres = {d[:7]: s for d, s in closing_balances(conn, a, lo, hi).items()}  # por fecha: queda el último de cada mes
        cuentas.append((account_balance(conn, a, until=periods.add_days(lo, -1)), cierres))
    out: list[float | None] = []
    ultimo: list[float | None] = [antes for antes, _ in cuentas]
    for m in months:
        ultimo = [cierres.get(m, u) for u, (_, cierres) in zip(ultimo, cuentas, strict=True)]
        hay = [u for u in ultimo if u is not None]
        out.append(round(sum(hay), 2) if hay else None)
    return out


def _apertura(conn: sqlite3.Connection, account: str) -> float | None:
    """Lo que había en una cuenta antes de su primer movimiento con saldo."""
    r = conn.execute(f"SELECT date, SUM(amount) AS s FROM {CON_SALDO} WHERE account = ? GROUP BY date ORDER BY date LIMIT 1", (account,)).fetchone()
    return account_balance(conn, account, until=r["date"]) - r["s"] if r else None


@recuerda
def savings_track(conn: sqlite3.Connection, as_of: str, *, first: str | None = None,
                  inf: investments.Informe | None = None) -> dict:
    """Lo ahorrado mes a mes desde el primer dato, acumulado y separado en lo que se queda en la cuenta (ahorro
    neto menos lo apartado), lo apartado en otras cuentas o en efectivo (`aparte`) y lo que va a inversión
    (`invertido`), más la media mensual de cada uno en los 12 últimos meses completos. `saldo` es el saldo real
    de cierre de cada mes; `apartado`, lo que se ha llevado desde la cuenta al ahorro aparte en total; `aparte_previo`, lo que el ahorro aparte ya tenía como mínimo antes del primer dato (se ha sacado
    más de lo que se vio entrar), incluido en `aparte`; si el usuario apuntó cuánto había un día (`aparte_apuntado`), manda eso,
    `aparte_visto` es lo que se había visto entrar hasta ese día (None si `aparte_previo` no sale del apunte) y
    `aparte_sin_rastro`, lo que salió de ahí sin pasar por la cuenta; `valor`, `aportado` y `liston`, las inversiones a precio de mercado (ver
    `investments.valoracion`)."""
    dia = investments.dia_valor(conn, as_of)
    inf = inf or investments.informe(conn, dia)
    cur, m = periods.month_of(dia), periods.month_of(first or as_of)
    months = []
    while m <= cur:
        months.append(m)
        m = periods.next_month(m)
    keys, llenos = fixed_keys(conn), periods.full_months(conn, as_of, first)
    rows = [monthly_summary(conn, m, as_of=as_of, first=first, recurring=keys, full=llenos) for m in months]
    ap = {r["m"]: r["s"] for r in conn.execute(
        "SELECT substr(date, 1, 7) AS m, -SUM(amount) AS s FROM transactions WHERE flow_type = 'investment'"
        " AND subcategory = ? GROUP BY 1", (investments.AHORRO,))}
    movs = [tuple(r) for r in conn.execute(
        "SELECT date, -SUM(amount) FROM transactions WHERE flow_type = 'investment' AND subcategory = ? GROUP BY date ORDER BY date",
        (investments.AHORRO,))]
    previo, falta, visto = max(0.0, -min(accumulate(a for _, a in movs), default=0.0)), 0.0, None
    dicho = investments.apunte(conn, "aparte")
    if dicho:
        visto = sum(a for d, a in movs if d <= dicho[0])
        deducido, previo = previo, max(previo, dicho[1] - visto)
        falta = previo + visto - dicho[1]
        if previo == deducido:  # no sale de lo apuntado, sino de haber sacado más de lo que se vio entrar
            visto = None
    previo, desde = round(previo, 2), min(dicho[0][:7], cur) if dicho else ""
    full = [r for r in rows if r.full_month][-12:]
    netos, apartes = [r.net for r in full], [ap.get(r.month, 0.0) for r in full]
    inversiones = [r.investment - ap.get(r.month, 0.0) for r in full]
    saldos = monthly_balances(conn, months)
    aperturas = [x for (a,) in conn.execute("SELECT DISTINCT account FROM transactions") if (x := _apertura(conn, a)) is not None]
    antes = sum(aperturas) if aperturas else None
    cuenta = [round(x, 2) for x in accumulate(r.net - r.investment for r in rows)]
    return {
        "months": months,
        "completo": max(llenos, default=""),  # el último mes completo: hasta ahí se compara
        "ahorrado": [round(x, 2) for x in accumulate(r.net for r in rows)],
        "cuenta": cuenta,
        "aparte": [round(max(0.0, previo + x - (falta if r.month >= desde else 0.0)), 2)
                   for r, x in zip(rows, accumulate(ap.get(r.month, 0.0) for r in rows), strict=True)],
        "apartado": round(sum(ap.get(r.month, 0.0) for r in rows), 2),
        "aparte_previo": previo,
        "aparte_visto": None if visto is None else round(visto, 2),
        "aparte_apuntado": dicho and dicho[0],
        "aparte_sin_rastro": round(falta, 2),
        "invertido": [round(x, 2) for x in accumulate(r.investment - ap.get(r.month, 0.0) for r in rows)],
        "saldo": saldos,
        "saldo_inicial": antes,
        # lo que el saldo se ha movido por algo que no es ingreso, gasto ni ahorro (traspasos entre cuentas propias, compras
        # con tarjeta sin cobrar, días sin extracto): con esto cuadran el ahorro y el saldo real
        "sin_explicar": round(saldos[-1] - antes - cuenta[-1], 2) if antes is not None and saldos[-1] is not None else 0.0,
        **investments.valoracion(conn, months, inf),
        # lo que se ahorra es la media, sin quitar nada: ni las pagas extra ni el viaje que se paga con ellas. Lo que de ahí va a
        # inversión y a ahorro aparte, sin las aportaciones sueltas (_trimmed_avg); el resto se queda en la cuenta
        "media_cuenta": round(_avg(netos) - _trimmed_avg(inversiones) - _trimmed_avg(apartes), 2),
        "media_aparte": round(_trimmed_avg(apartes), 2),
        "media_inversion": round(_trimmed_avg(inversiones), 2),
        "media_neto": round(_avg(netos), 2),
        "meses_media": len(full),
        "inversion_previa": round(sum(max(0.0, f.ajuste) for f in inf.fondos), 2) if inf else 0.0,
    }


def project_savings(cuenta: float, neto: float, aporte: float, n: int, inv0: float, rate: float = 0.0,
                    aparte: float = 0.0, aparte0: float = 0.0) -> dict:
    """Proyecta n meses la cuenta, el ahorro aparte y la inversión como un solo dinero: cada mes entra el ahorro
    neto medio (`neto`, antes de apartar nada) y salen la aportación a inversión (`aporte`) y al ahorro (`aparte`),
    pero entre las dos nunca superan lo que hay disponible (saldo + neto): si no llega, se recortan por igual.
    Si el ahorro aparte se va gastando (`aparte` negativo), da hasta agotar lo que tiene (`aparte0`).
    Solo la inversión gana la rentabilidad anual `rate`. Devuelve `cuenta`, `pot` (inversión), `aportado` y
    `apartado` (sumas de la proyección) y `mes_suelo` (primer mes recortado, o None). Misma regla que la gráfica."""
    rm = (1 + rate) ** (1 / 12) - 1
    pot, aportado, apartado, mes_suelo = inv0, 0.0, 0.0, None
    for k in range(1, n + 1):
        ap = max(aparte, -(aparte0 + apartado))
        total = aporte + ap
        disponible = cuenta + neto
        sale = total if total <= 0 else min(total, max(0.0, disponible))
        if sale < total or disponible < 0:
            mes_suelo = mes_suelo or k
        parte = sale / total if total > 0 else 1.0
        cuenta = max(0.0, disponible - sale)
        pot, aportado, apartado = pot * (1 + rm) + aporte * parte, aportado + aporte * parte, apartado + ap * parte
    return {"cuenta": cuenta, "pot": pot, "aportado": aportado, "apartado": apartado, "mes_suelo": mes_suelo}


def savings_summary(conn: sqlite3.Connection, as_of: str, *, first: str | None = None, years: int = 10,
                    rate: float | None = None) -> dict:
    """Las cifras de «Ahorro e inversión» para el asistente y la lectura de Tendencias, con la proyección
    ya hecha (los modelos no calculan). `rate` es la rentabilidad anual que supone el usuario (0.04 = 4 %);
    sin ella la inversión se proyecta desde lo que vale hoy, sin ganar más. La cuenta se proyecta desde el saldo real
    (`saldo_real_cuenta`) si se conoce; si el ritmo medio la vacía, toca suelo en 0 y salta
    `cuenta_se_vacia_antes`."""
    t = savings_track(conn, as_of, first=first)
    cuenta, inv, mc, mi = t["cuenta"][-1], t["invertido"][-1], t["media_cuenta"], t["media_inversion"]
    aparte, ma, valor = t["aparte"][-1], t["media_aparte"], t["valor"][-1]
    gana = round(valor - t["aportado"][-1])
    saldos = [b for b in t.get("saldo") or [] if b is not None]
    saldo_hoy = saldos[-1] if saldos else None
    out = {"desde": t["months"][0], "ahorrado_total": round(cuenta + t["apartado"] + inv), "ahorrado_menos_apartado": round(cuenta),
           "saldo_real_cuenta": round(saldo_hoy) if saldo_hoy is not None else None,
           "ahorro_aparte": round(aparte), "aportado_a_inversion": round(inv), "inversiones_valen_hoy": round(valor),
           "inversiones_van": "ganando" if gana > 0 else "perdiendo" if gana < 0 else "igual", "inversiones_ganancia_o_perdida": gana,
           "media_al_mes_a_ahorro_aparte": round(ma), "media_al_mes_a_la_cuenta": round(mc),
           "media_al_mes_a_inversion": round(mi), "meses_de_la_media": t["meses_media"]}
    if saldo_hoy is not None:
        out["total_en_cuenta_ahorro_aparte_e_inversiones"] = round(saldo_hoy + aparte + valor)
    if t["sin_valorar"]:
        out["inversion_contada_por_lo_aportado"] = round(t["sin_valorar"])
    if abs(t["sin_explicar"]) >= 1:
        out["saldo_real_al_empezar"] = round(t["saldo_inicial"])
        out["saldo_movido_por_traspasos_propios_tarjeta_sin_cobrar_o_dias_sin_extracto"] = round(t["sin_explicar"])
    if t["aparte_previo"]:
        out["ahorro_aparte_que_ya_habia_antes_como_minimo"] = round(t["aparte_previo"])
    if t.get("inversion_previa"):
        out["inversion_que_no_sale_en_el_extracto_a_precio_de_entonces"] = round(t["inversion_previa"])
    if t.get("aparte_apuntado"):
        out["ahorro_aparte_apuntado_por_el_usuario_el"] = t["aparte_apuntado"]
        out["ahorro_aparte_que_salio_sin_pasar_por_la_cuenta"] = round(t["aparte_sin_rastro"])
    # entre meses completos: a mitad de mes falta la nómina y parecía que se había ahorrado menos (como `trends.frase_ahorro`)
    n_llenos = sum(m <= t["completo"] for m in t["months"])
    if n_llenos > 12:
        out["en_los_12_ultimos_meses_completos"] = {"hasta": t["months"][n_llenos - 1], **{
            nombre: round(t[k][n_llenos - 1] - t[k][n_llenos - 13]) for nombre, k in (
                ("ahorrado_total", "ahorrado"), ("ahorrado_menos_apartado", "cuenta"), ("aportado_a_inversion", "invertido"))}}
    n = years * 12
    # La cuenta se proyecta desde el saldo real si se conoce (el ahorro atribuido puede quedar en negativo
    # y no es lo que hay en el banco) y la inversión sale de ese mismo dinero: ver `project_savings`.
    base = saldo_hoy if saldo_hoy is not None else cuenta
    sim = project_savings(base, mc + mi + ma, mi, n, valor, rate or 0.0, ma, aparte)
    proy = {"anios": years, "en_la_cuenta": round(sim["cuenta"]),
            "ahorro_aparte": round(aparte + sim["apartado"]),
            "inversion_sin_intereses": round(valor + sim["aportado"])}
    if sim["mes_suelo"] is not None:
        proy["cuenta_se_vacia_antes"] = True
        proy["meses_hasta_vaciarse"] = sim["mes_suelo"]
        proy["aportacion_mensual_tras_vaciarse"] = round(max(0.0, mc + mi + ma))
    if rate is not None:
        proy |= {"rentabilidad_anual_supuesta_pct": round(rate * 100, 2), "inversion_con_intereses": round(sim["pot"])}
    out["proyeccion_si_sigue_igual"] = proy
    return out
