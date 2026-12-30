"""Detección determinista de cargos e ingresos recurrentes.

Una clave de comercio es recurrente si sus apariciones siguen un periodo
reconocible (semanal, quincenal, mensual, bimestral, trimestral, anual) con
regularidad suficiente. El importe puede variar (una factura de luz es
recurrente aunque cambie): `amount_cv` mide esa variabilidad y `fixed` marca
las de importe estable. Nada de esto usa modelos.
"""

import sqlite3
import statistics
from collections import Counter
from dataclasses import dataclass
from datetime import date
from itertools import count

from moooney.analytics import periods
from moooney.categorize.normalize import operation_type
from moooney.db import repo
from moooney.idioma import N_

# (etiqueta, mínimo, máximo) en días para el intervalo mediano entre apariciones.
PERIODS: list[tuple[str, int, int]] = [
    (N_("semanal"), 5, 9),
    (N_("quincenal"), 12, 17),
    (N_("mensual"), 26, 35),
    (N_("bimestral"), 55, 66),
    (N_("trimestral"), 83, 97),
    (N_("anual"), 345, 385),
]
# los que van con el calendario son estos al año, aunque entre dos pasen 30 o 31 días; los demás, los que quepan
# shortcut: lo que se cobra cada 28 días justos entra como mensual y son 13 al año; si aparece una tarifa así, etiqueta propia arriba
PER_YEAR = {"mensual": 12, "bimestral": 6, "trimestral": 4, "anual": 1}
MIN_OCCURRENCES = 3
MIN_OCCURRENCES_YEARLY = 2
REGULARITY_TOLERANCE = 0.30  # fracción del periodo que puede desviarse cada intervalo
MIN_REGULAR_SHARE = 0.70  # proporción de intervalos que deben caer dentro de la tolerancia
STABLE_AMOUNT_CV = 0.15  # coeficiente de variación (MAD/mediana) para considerar importe fijo
BILL_MAX_CV = 0.5  # un recibo que varía más es un medio de pago (PayPal), no una factura
HABITUAL = 6  # cobros que dicen qué día del mes toca
RETRASO = 5  # días de más por un festivo o un fin de semana: hasta ahí se sigue esperando
RECENT = 3  # el importe esperado es la mediana de los últimos cargos: la de toda la serie son precios de hace años
GRACE_SHARE, GRACE_MAX_DAYS = 0.6, 45  # activa hasta 0,6 periodos después de lo esperado; un recibo anual, mes y medio y no siete
FLOWS = ("expense", "income", "investment", "card_settlement")


@dataclass
class RecurringItem:
    key: str
    category: str | None
    flow_type: str
    period_days: int
    period_label: str
    n: int
    amount_avg: float
    amount_last: float
    amount_cv: float
    first_seen: str
    last_seen: str
    next_expected: str
    active: bool

    @property
    def fixed(self) -> bool:
        return self.amount_cv <= STABLE_AMOUNT_CV


def _label_for(median_gap: float) -> tuple[str, int] | None:
    for label, lo, hi in PERIODS:
        if lo <= median_gap <= hi:
            return label, round(median_gap)
    return None


def classify(dates: list[str], amounts: list[float]) -> tuple[str, int, float] | None:
    """(etiqueta, periodo_dias, amount_cv) si la serie es recurrente; None si no."""
    if len(dates) < MIN_OCCURRENCES_YEARLY:
        return None
    ds = sorted(date.fromisoformat(d) for d in dates)
    gaps = [(b - a).days for a, b in zip(ds, ds[1:], strict=False)]
    gaps = [g for g in gaps if g > 0]  # mismo día = misma factura partida, no cuenta
    if not gaps:
        return None
    median_gap = statistics.median(gaps)
    found = _label_for(median_gap)
    if found is None:
        return None
    label, period = found
    if label != "anual" and len(dates) < MIN_OCCURRENCES:
        return None
    tol = max(period * REGULARITY_TOLERANCE, 3)
    regular = sum(1 for g in gaps if abs(g - period) <= tol)
    if regular / len(gaps) < MIN_REGULAR_SHARE:
        return None
    abs_amounts = [abs(a) for a in amounts]
    med = statistics.median(abs_amounts)
    if med == 0:
        return None
    mad = statistics.median(abs(a - med) for a in abs_amounts)
    if label == "anual" and len(dates) < MIN_OCCURRENCES and mad / med > STABLE_AMOUNT_CV:
        return None  # dos compras sueltas con un año entre medias no son una cuota anual
    return label, period, mad / med


def serie(rows: list[sqlite3.Row]) -> tuple[list[str], list[float], tuple[str, int, float] | None]:
    """(fechas, importes, lo que diga `classify`) de los movimientos de una clave, por fecha. Lo del mismo día va sumado: es
    una factura partida (la cuota y los copagos del seguro). Un recibo domiciliado sin periodo claro se mira mes a mes: dos
    contratos con la misma compañía se cobran en días distintos."""
    def junta(largo: int) -> tuple[list[str], list[float]]:
        suma: dict[str, float] = {}
        dia: dict[str, str] = {}
        for r in rows:
            k = r["date"][:largo]
            suma[k], dia[k] = suma.get(k, 0.0) + float(r["amount"]), r["date"]
        return list(dia.values()), list(suma.values())

    dates, amounts = junta(10)
    found = classify(dates, amounts)
    recibo = bool(rows) and operation_type(rows[-1]["concept"]) == "recibo domiciliado"
    if found and found[0] == "anual" and len(dates) < MIN_OCCURRENCES and not recibo and len(set(amounts)) > 1:
        found = None  # dos pagos con un año entre medias: o es un recibo, o cuesta justo lo mismo; si no, son dos comidas
    if found is None and recibo:
        # shortcut: entre un recibo y otro del mismo mes, el próximo se espera un mes después del primero; si importa, un recurrente por contrato
        por_mes = junta(7)
        found = classify(*por_mes)
        if found and found[0] == "mensual" and found[2] <= BILL_MAX_CV:
            return *por_mes, found
        found = None
    return dates, amounts, found


def siguiente(fechas: list[str], label: str, period_days: int) -> str:
    """El próximo cobro después de `fechas`. Lo mensual va con el calendario (del 1 de diciembre al 1 de enero, no al 31 de diciembre)
    y en su día habitual, no en el del último: si el de fin de mayo cayó en domingo y llegó el 1 de junio, el de junio es el 30."""
    if label not in PER_YEAR:
        return periods.add_days(fechas[-1], period_days)
    ds = [date.fromisoformat(d) for d in fechas[-HABITUAL:]]
    fin, principio = (sum(cond(d.day) for d in ds) * 2 >= len(ds) for cond in (lambda n: n >= 27, lambda n: n <= 4))
    cobros = []  # (mes al que pertenece, día); el 31 es «el último»
    for d in ds:
        mes = d.year * 12 + d.month - 1
        if fin and d.day <= 4:
            cobros.append((mes - 1, 31))
        elif principio and not fin and d.day >= 27:
            cobros.append((mes + 1, 1))
        else:
            cobros.append((mes, 31 if d.isoformat() == periods.month_bounds(d.isoformat()[:7])[1] else d.day))
    mes, ultimo = cobros[-1]
    dia = statistics.median_low(n for _, n in cobros)
    if abs(ultimo - dia) > RETRASO >= abs(ultimo - cobros[-2:][0][1]):
        dia = ultimo  # dos seguidos en otro día: ahora se cobra ese; uno solo es una excepción (la nómina adelantada de diciembre)
    anio, mes = divmod(mes + 12 // PER_YEAR[label], 12)
    primero, fin_mes = periods.month_bounds(f"{anio}-{mes + 1:02d}")
    return min(f"{primero[:8]}{dia:02d}", fin_mes)


def vencimientos(r: sqlite3.Row, desde: str, hasta: str) -> list[str]:
    """Los días en que se espera un recurrente después de `desde` y hasta `hasta` (incluido). La única cuenta de «qué cae y cuándo»:
    la previsión, Plan, el aviso de saldo, los próximos cargos y el calendario. Si ya tocaba y se retrasa unos días, está al caer."""
    calendario, dia, out = r["period_label"] in PER_YEAR, r["next_expected"], []
    if dia <= desde <= periods.add_days(dia, RETRASO):
        out = [d for d in [periods.add_days(desde, 1)] if d <= hasta]
        if not calendario:
            dia = periods.add_days(desde, 1)
    for veces in count():
        d = periods.add_months(dia, veces * 12 // PER_YEAR[r["period_label"]]) if calendario else periods.add_days(dia, veces * r["period_days"])
        if d > hasta:
            return out
        if d > desde and d not in out:
            out.append(d)


def por_ver(r: dict, as_of: str, hasta: str) -> list[str]:
    """Los cobros de un recurrente que faltan por ver hasta `hasta`: los que vienen y, si el extracto de su cuenta acaba antes que
    los demás, los que ya tocaban desde ahí. Es lo que se suma en la previsión, en Plan y al saldo."""
    return vencimientos(r, min(as_of, r["visto"]), hasta)


def detect_recurring(conn: sqlite3.Connection, as_of: str) -> list[RecurringItem]:
    """Recorre todas las claves y devuelve las recurrentes (activas o no)."""
    placeholders = ",".join("?" for _ in FLOWS)
    rows = conn.execute(
        f"""
        SELECT concept_clean AS k, date, amount, concept, category, flow_type, account
        FROM transactions
        WHERE concept_clean IS NOT NULL AND flow_type IN ({placeholders})
          AND (flow_type <> 'expense' OR amount < 0) -- una devolución no es otro cobro
        ORDER BY concept_clean, date
        """,
        FLOWS,
    ).fetchall()
    series: dict[str, list[sqlite3.Row]] = {}
    for r in rows:
        series.setdefault(r["k"], []).append(r)
    for k, txs in series.items():  # sin categoría, un mismo nombre puede tener cargos y abonos: la serie es la de lo más frecuente
        if len(flujos := Counter(t["flow_type"] for t in txs if t["category"] is None)) > 1:
            series[k] = [t for t in txs if t["category"] is not None or t["flow_type"] == flujos.most_common(1)[0][0]]

    # si su último cobro ya se cuenta compra a compra (hay extracto de la tarjeta), esperarlo sería contarlas dos veces
    cubiertas = {k for k, flujo, _ in conn.execute(
        "SELECT concept_clean, flow_type, MAX(date) FROM transactions WHERE flow_type LIKE 'card_settlement%' GROUP BY concept_clean")
        if flujo == repo.COVERED_FLOW}
    visto = periods.coverage(conn, as_of)
    items: list[RecurringItem] = []
    for key, txs in series.items():
        dates, amounts, result = serie(txs)
        if result is None:
            continue
        label, period, cv = result
        if key.startswith("BIZUM ") and cv > STABLE_AMOUNT_CV:
            continue  # la clave junta a varias personas: cenas de cada viernes no son un recibo; tu parte de Spotify, sí
        next_expected = siguiente(dates, label, period)
        ref = date.fromisoformat(visto.get(txs[-1]["account"], (as_of,))[0])
        active = key not in cubiertas and (ref - date.fromisoformat(next_expected)).days <= min(period * GRACE_SHARE, GRACE_MAX_DAYS)
        items.append(
            RecurringItem(
                key=key,
                category=Counter(t["category"] for t in reversed(txs)).most_common(1)[0][0],  # la de casi todos: uno puede llevar la suya
                flow_type=txs[-1]["flow_type"],
                period_days=period,
                period_label=label,
                n=len(txs),
                amount_avg=statistics.median(amounts[-RECENT:]),
                amount_last=amounts[-1],
                amount_cv=round(cv, 4),
                first_seen=min(dates),
                last_seen=max(dates),
                next_expected=next_expected,
                active=active,
            )
        )
    items.sort(key=lambda i: (not i.active, i.amount_avg))
    return items


_COLS = ("key, category, flow_type, period_days, period_label, n, amount_avg, amount_last, amount_cv, "
         "first_seen, last_seen, next_expected, active")


def store_recurring(conn: sqlite3.Connection, items: list[RecurringItem], updated_at: str) -> int:
    """Sustituye la tabla recurring por la detección actual. Devuelve cuántas filas.
    Si no ha cambiado nada no escribe: cada página la recalcula y la escritura era lo más lento (~200 ms)."""
    filas = [
        (i.key, i.category, i.flow_type, i.period_days, i.period_label, i.n, i.amount_avg, i.amount_last,
         i.amount_cv, i.first_seen, i.last_seen, i.next_expected, int(i.active))
        for i in items
    ]
    if Counter(filas) == Counter(tuple(r) for r in conn.execute(f"SELECT {_COLS} FROM recurring")):
        return len(items)
    with conn:
        conn.execute("DELETE FROM recurring")
        conn.executemany(
            f"INSERT INTO recurring ({_COLS}, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [f + (updated_at,) for f in filas],
        )
    return len(items)


def load_recurring(conn: sqlite3.Connection, as_of: str | None = None, *, active_only: bool = True) -> list[dict]:
    """Los recurrentes, cada uno con la cuenta de su último cobro (`account`) y el último día que se conoce de ella (`visto`)."""
    where = "WHERE active = 1" if active_only else ""
    rows = conn.execute(f"SELECT * FROM recurring {where} ORDER BY active DESC, amount_avg ASC").fetchall()
    as_of = as_of or periods.as_of_date(conn)
    if not rows or not as_of:
        return []
    visto = periods.coverage(conn, as_of)
    cuenta = {r["k"]: r["account"] for r in conn.execute("SELECT concept_clean AS k, account, MAX(date) FROM transactions GROUP BY 1")}
    return [{**dict(r), "account": (c := cuenta.get(r["key"])), "visto": visto.get(c, (as_of,))[0]} for r in rows]


def al_anio(importe: float, period_label: str, period_days: int) -> float:
    """Lo que suma en un año un cargo de `importe` que se repite: la única cuenta de periodo a año (y a mes, entre 12)."""
    return importe * PER_YEAR.get(period_label, 365 / period_days)


def gastos_fijos(conn: sqlite3.Connection) -> list[tuple[str, str | None, float]]:
    """(clave, categoría, euros al mes) de los recibos y suscripciones activos, de más a menos por cargo. La única definición de
    «gasto fijo al mes»: el pago de una tarjeta son compras juntas y una aportación a inversión no es gasto."""
    return [(r["key"], r["category"], al_anio(-float(r["amount_avg"]), r["period_label"], r["period_days"]) / 12)
            for r in load_recurring(conn) if r["flow_type"] == "expense" and r["amount_avg"] < 0]


def fixed_keys(conn: sqlite3.Connection, *, liquidaciones: bool = False) -> set[str]:
    """Las claves de gasto fijo: recibos y suscripciones, también los que ya terminaron (en su mes lo eran). Una liquidación de
    tarjeta o de telepeaje agrupa compras y no lo es; la previsión añade las activas (`liquidaciones`), que espera en su fecha."""
    extra = " OR (active = 1 AND flow_type = 'card_settlement')" if liquidaciones else ""
    # con su devolución: un recibo devuelto y vuelto a cobrar es un recibo, y lo devuelto no resta de lo variable
    return {p + r["key"] for r in conn.execute(f"SELECT key FROM recurring WHERE flow_type = 'expense'{extra}") for p in ("", "DEVOLUCION ")}
