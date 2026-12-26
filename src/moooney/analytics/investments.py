"""Inversiones frente al IPC: lo que valen y lo que tendrían que valer para no perder poder de compra.

Las participaciones no salen en el extracto: se estiman dividiendo cada aportación entre el precio de su día
(un reembolso las resta). El listón es cada aportación actualizada con el IPC desde su mes, así aportar más no
parece rentabilidad. Los cálculos no tocan la red; `refresca` y `descubre` sí, con enrich/markets.py.
"""

import json
import sqlite3
from bisect import bisect_right
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from moooney.analytics import periods
from moooney.enrich.markets import Candidato, Mercados, candidatos_json
from moooney.enrich.providers import ProviderError
from moooney.enrich.query import build_fund_query

DIAS_ANTES = 35  # lo que se tolera entre una aportación y el primer precio conocido
Serie = list[tuple[str, float]]


@dataclass
class Clave:
    """Un concepto del extracto marcado como inversión y lo que se sabe de él."""

    key: str
    n: int
    aportado: float
    ultimo: str
    state: str | None = None  # None (sin buscar), propuesta, confirmada o ignorada
    code: str | None = None
    name: str | None = None
    candidatos: list[dict] = field(default_factory=list)
    query: str | None = None  # lo que saldría a Internet al buscarla
    movimientos: list[sqlite3.Row] = field(default_factory=list)


@dataclass
class Fondo:
    ref: str
    code: str
    name: str
    aportado: float
    valor: float
    liston: float | None
    fecha_precio: str
    sin_precio: int  # aportaciones anteriores al primer precio: no cuentan
    incompleto: bool  # se ha reembolsado más de lo que se vio entrar
    un_anio: tuple[float, float] | None  # (fondo, IPC) en los 12 meses hasta el último IPC


@dataclass
class Mes:
    month: str
    valor: float
    aportado: float
    liston: float | None
    rento: float | None
    ipc: float | None  # None: sin publicar


@dataclass
class Informe:
    fondos: list[Fondo]
    meses: list[Mes]
    ultimo_ipc: str | None
    acumulado: tuple[int, float, float] | None  # (meses, inversiones, IPC), como mucho 12


def claves(conn: sqlite3.Connection) -> list[Clave]:
    filas = conn.execute(
        "SELECT t.concept_clean AS key, COUNT(*) AS n, -SUM(t.amount) AS aportado, MAX(t.date) AS ultimo,"
        " i.state, i.code, i.name, i.candidates FROM transactions t LEFT JOIN investments i ON i.key = t.concept_clean"
        " WHERE t.concept_clean IN (SELECT concept_clean FROM transactions"
        "   WHERE flow_type = 'investment' OR category = 'Ahorro e inversion')"
        " GROUP BY t.concept_clean ORDER BY i.state = 'ignorada', ABS(SUM(t.amount)) DESC").fetchall()
    return [Clave(r["key"], r["n"], r["aportado"], r["ultimo"], r["state"], r["code"], r["name"],
                  json.loads(r["candidates"] or "[]"), build_fund_query(r["key"]),
                  conn.execute("SELECT date, amount FROM transactions WHERE concept_clean = ? ORDER BY date DESC",
                               (r["key"],)).fetchall()) for r in filas]


def precio_en(serie: Serie, dia: str) -> float | None:
    """Precio de un día, interpolado entre los conocidos (los planes solo publican el de fin de mes)."""
    i = bisect_right(serie, (dia, float("inf")))
    if i == len(serie):
        return serie[-1][1] if serie else None
    d1, p1 = serie[i]
    d = date.fromisoformat(dia)
    if i == 0:
        return p1 if (date.fromisoformat(d1) - d).days <= DIAS_ANTES else None
    d0, p0 = serie[i - 1]
    a, b = date.fromisoformat(d0), date.fromisoformat(d1)
    return p0 + (p1 - p0) * (d - a).days / (b - a).days


def _ipc_en(ipc: Serie, month: str) -> float:
    """El índice de un mes; si aún no se ha publicado, el último que hay."""
    return ipc[max(0, bisect_right(ipc, (month, float("inf"))) - 1)][1]


def calcula(fondos: list[tuple[str, str, str, Serie, Serie]], ipc: Serie, hoy: str) -> Informe | None:
    """Pura. `fondos`: (ref, código, nombre, precios, aportaciones) con las aportaciones en positivo."""
    tabla = dict(ipc)
    ultimo_ipc = ipc[-1][0] if ipc else None
    out, vivos = [], []
    for ref, code, name, precios, aportes in fondos:
        compras = [(d, a, precio_en(precios, d)) for d, a in aportes]
        validas = [(d, a, p) for d, a, p in compras if p]
        if not validas:
            continue
        saldo, tramos, incompleto = 0.0, [], False
        for d, a, p in validas:
            saldo += a / p
            if saldo < -1e-6:
                incompleto = True
            saldo = max(0.0, saldo)
            tramos.append((d, a, saldo))
        vivos.append((precios, tramos))
        anio = None
        if ultimo_ipc:
            antes = f"{int(ultimo_ipc[:4]) - 1}{ultimo_ipc[4:]}"
            p0, p1 = (precio_en(precios, periods.month_bounds(m)[1]) for m in (antes, ultimo_ipc))
            if p0 and p1 and antes in tabla:
                anio = (p1 / p0 - 1, tabla[ultimo_ipc] / tabla[antes] - 1)
        out.append(Fondo(ref, code, name, sum(a for _, a, _ in validas), saldo * precio_en(precios, hoy),
                         sum(a * _ipc_en(ipc, hoy[:7]) / _ipc_en(ipc, d[:7]) for d, a, _ in validas) if ipc else None,
                         precios[-1][0], len(compras) - len(validas), incompleto, anio))
    if not out:
        return None

    def valor_en(dia: str, con_ese_dia: bool) -> float:
        total = 0.0
        for precios, tramos in vivos:
            hasta = [t for t in tramos if t[0] < dia or (con_ese_dia and t[0] == dia)]
            if hasta:
                total += hasta[-1][2] * (precio_en(precios, dia) or 0.0)
        return total

    meses: list[Mes] = []
    m, fin = min(t[0][0] for _, t in vivos)[:7], hoy[:7]
    while m <= fin:
        dia = min(periods.month_bounds(m)[1], hoy)
        valor = valor_en(dia, True)
        aportado = liston = 0.0
        for _, tramos in vivos:
            hasta = [t for t in tramos if t[0] <= dia]
            if hasta:
                aportado += sum(a for _, a, _ in hasta)
                if ipc:
                    liston += sum(a * _ipc_en(ipc, m) / _ipc_en(ipc, d[:7]) for d, a, _ in hasta)
        rento = None
        if meses and meses[-1].valor > 0:  # encadena tramos entre aportaciones: aportar más no cuenta como ganar
            factor, previo = 1.0, meses[-1].valor
            for d in sorted({t[0] for _, tramos in vivos for t in tramos if m <= t[0][:7] and t[0] <= dia} | {dia}):
                if previo > 0:
                    factor *= valor_en(d, False) / previo
                previo = valor_en(d, True)
            rento = factor - 1
        prev = periods.prev_month(m)
        meses.append(Mes(m, valor, aportado, liston if ipc else None, rento,
                         tabla[m] / tabla[prev] - 1 if m in tabla and prev in tabla else None))
        m = periods.next_month(m)

    comunes = [x for x in meses if x.rento is not None and x.ipc is not None][-12:]
    acumulado = None
    if comunes:
        a = b = 1.0
        for x in comunes:
            a, b = a * (1 + x.rento), b * (1 + x.ipc)
        acumulado = (len(comunes), a - 1, b - 1)
    return Informe(sorted(out, key=lambda f: -f.valor), meses, ultimo_ipc, acumulado)


def informe(conn: sqlite3.Connection, hoy: str) -> Informe | None:
    fondos = []
    for f in conn.execute("SELECT ref, MIN(code) AS code, MIN(name) AS name FROM investments"
                          " WHERE state = 'confirmada' GROUP BY ref"):
        precios = [tuple(r) for r in conn.execute(
            "SELECT date, price FROM investment_prices WHERE ref = ? AND date <= ? ORDER BY date", (f["ref"], hoy))]
        aportes = [tuple(r) for r in conn.execute(
            "SELECT date, -amount FROM transactions WHERE date <= ? AND concept_clean IN"
            " (SELECT key FROM investments WHERE ref = ? AND state = 'confirmada') ORDER BY date", (hoy, f["ref"]))]
        fondos.append((f["ref"], f["code"], f["name"], precios, aportes))
    ipc = [tuple(r) for r in conn.execute("SELECT month, value FROM cpi WHERE month <= ? ORDER BY month", (hoy[:7],))]
    return calcula(fondos, ipc, hoy)


# ---------- lo que habla con Internet ----------


def _guarda(conn: sqlite3.Connection, key: str, state: str, c: Candidato | None = None,
            candidatos: list[Candidato] | None = None) -> None:
    with conn:
        conn.execute("INSERT OR REPLACE INTO investments (key, state, ref, code, name, candidates, updated_at)"
                     " VALUES (?, ?, ?, ?, ?, ?, ?)",
                     (key, state, c and c.ref, c and c.code, c and c.name, candidatos_json(candidatos or []),
                      datetime.now().isoformat(timespec="seconds")))


def descubre(conn: sqlite3.Connection, log: Callable[[str], None], web: Mercados) -> int:
    """Busca por nombre las claves que aún no se han buscado y guarda los candidatos como propuesta."""
    n = 0
    for c in claves(conn):
        if c.state is not None:
            continue
        hay: list[Candidato] = []
        if c.query is None:
            log(f"{c.key}: el concepto no dice qué fondo es; hace falta su código")
        else:
            try:
                hay = web.busca_nombre(c.query)
            except ProviderError as e:
                log(f"{c.key}: {e}")
                continue  # sin guardar: se reintenta la próxima vez
            log(f"{c.key}: {len(hay)} candidato{'' if len(hay) == 1 else 's'}")
        _guarda(conn, c.key, "propuesta", candidatos=hay)
        n += bool(hay)
    return n


def propone_codigo(conn: sqlite3.Connection, key: str, code: str, web: Mercados) -> int:
    """El usuario da el código: se busca y queda como propuesta para que confirme el nombre."""
    hay = web.busca_codigo(code)
    if hay:
        _guarda(conn, key, "propuesta", candidatos=hay)
    return len(hay)


def confirma(conn: sqlite3.Connection, key: str, ref: str) -> bool:
    """Solo vale un candidato que se haya propuesto para esa clave."""
    r = conn.execute("SELECT candidates FROM investments WHERE key = ?", (key,)).fetchone()
    c = next((c for c in json.loads(r["candidates"] or "[]") if c["ref"] == ref), None) if r else None
    if c is None:
        return False
    _guarda(conn, key, "confirmada", Candidato(**c))
    return True


def ignora(conn: sqlite3.Connection, key: str) -> None:
    _guarda(conn, key, "ignorada")


def olvida(conn: sqlite3.Connection, key: str) -> None:
    with conn:
        conn.execute("DELETE FROM investments WHERE key = ?", (key,))


def refresca(conn: sqlite3.Connection, web: Mercados, *, hoy: date | None = None) -> list[str]:
    """Baja los precios y el IPC que falten de lo confirmado. Devuelve los fallos; uno no impide el resto."""
    hoy = hoy or date.today()
    primera = conn.execute("SELECT MIN(t.date) AS d FROM transactions t JOIN investments i ON i.key = t.concept_clean"
                           " WHERE i.state = 'confirmada'").fetchone()["d"]
    if primera is None:
        return []
    fallos = []
    enero = f"{int(primera[:4]) - (primera[5:7] == '01')}-01-01"  # con precios de antes de la primera aportación
    for (ref,) in conn.execute("SELECT DISTINCT ref FROM investments WHERE state = 'confirmada'").fetchall():
        r = conn.execute("SELECT MIN(date) AS lo, MAX(date) AS hi FROM investment_prices WHERE ref = ?", (ref,)).fetchone()
        if r["hi"] and r["hi"] >= (hoy - timedelta(days=1)).isoformat():
            continue
        # si ahora hay movimientos más antiguos que los precios guardados, se piden desde el principio
        entero = r["hi"] is None or r["lo"] > f"{enero[:4]}-02"
        try:
            nuevos = web.precios(ref, enero if entero else r["hi"])
        except ProviderError as e:
            fallos.append(str(e))
            continue
        if not nuevos and r["hi"] is None:
            fallos.append(f"sin precios para {ref}")
        with conn:
            conn.executemany("INSERT OR REPLACE INTO investment_prices (ref, date, price) VALUES (?, ?, ?)",
                             [(ref, d, p) for d, p in nuevos if p > 0])
    r = conn.execute("SELECT MIN(month) AS lo, MAX(month) AS hi FROM cpi").fetchone()
    if r["hi"] is None or r["hi"] < periods.prev_month(hoy.isoformat()[:7]) or r["lo"] > enero[:7]:
        try:
            # entero cada vez: si el INE cambia de base, no se mezclan dos escalas
            serie = web.ipc((hoy.year - int(enero[:4]) + 1) * 12)
            if serie:
                with conn:
                    conn.execute("DELETE FROM cpi")
                    conn.executemany("INSERT INTO cpi (month, value) VALUES (?, ?)", serie)
        except ProviderError as e:
            fallos.append(str(e))
    return fallos
