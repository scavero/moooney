"""Inversiones frente al IPC: lo que valen y lo que tendrían que valer para no perder poder de compra.

Las participaciones no salen en el extracto: se estiman dividiendo cada aportación entre el precio de su día
(un reembolso las resta). El listón es cada aportación actualizada con el IPC desde su mes, así aportar más no
parece rentabilidad. Los cálculos no tocan la red; `refresca` y `descubre` sí, con enrich/markets.py.
"""

import json
import re
import sqlite3
from bisect import bisect_right
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from math import prod

from moooney import pais
from moooney.analytics import periods
from moooney.categorize.normalize import titulos
from moooney.enrich.markets import DGS, Candidato, Mercados, candidatos_json
from moooney.enrich.providers import ProviderError
from moooney.enrich.query import build_fund_query
from moooney.idioma import _, ngettext

AHORRO = "cuenta de ahorro o efectivo"  # subcategoría de «Ahorro e inversion» que no se revaloriza
# lo que cuenta como inversión de verdad, con sus reembolsos
DE_INVERSION = f"(flow_type = 'investment' OR category = 'Ahorro e inversion') AND COALESCE(subcategory, '') <> '{AHORRO}'"
MIN_TRASPASO = 0.05  # parte del fondo de origen; menos es redondeo o el precio de otro día, no un traspaso
YA_ESTABA = 35  # días desde el principio del extracto: una aportación mensual que ya venía de antes cae dentro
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
    ahorro: bool = False  # dinero apartado en otra cuenta o en efectivo


@dataclass
class Fondo:
    ref: str
    code: str
    name: str
    aportado: float
    valor: float
    fecha_precio: str
    fuera: Serie  # aportaciones anteriores al primer precio: solo se sabe lo que costaron
    incompleto: bool  # se ha reembolsado más de lo que se vio entrar
    un_anio: tuple[float, float] | None  # (fondo, IPC) en los 12 meses hasta el último IPC
    ajuste: float = 0.0  # euros de `aportado` que no salen del extracto: cuadran con lo que el usuario dijo que valía
    apuntado: str | None = None  # el día que lo dijo
    traspasos: list["Traspaso"] = field(default_factory=list)

    @property
    def sin_precio(self) -> int:
        return len(self.fuera)


@dataclass
class Traspaso:
    """Dinero que cambió de fondo sin pasar por la cuenta."""

    dia: str
    de: str  # nombres de los fondos
    a: str
    euros: float
    coste: float  # lo que se había puesto por esas participaciones: se va con ellas


@dataclass
class _Extracto:
    """Lo que el extracto dice de un fondo y, si el usuario apuntó lo que vale, lo que no cuadra."""

    ref: str
    code: str
    name: str
    precios: Serie
    aportes: Serie
    dia: str | None = None  # del apunte
    falta: float = 0.0  # participaciones que hay ese día de más, o de menos, frente a las que se ven comprar

    def compras(self) -> list[tuple[str, float, float]]:
        """(día, euros, participaciones)"""
        return [(d, a, a / p) for d, a in self.aportes if (p := precio_en(self.precios, d))]

    def primera(self) -> str:
        return min([d for d, *_ in self.compras()[:1]] + [self.dia])


@dataclass
class Mes:
    month: str
    valor: float
    aportado: float
    liston: float | None
    rento: float | None
    ipc: float | None  # None: sin publicar


@dataclass
class Anio:
    """Lo que va de año, en tanto por uno."""

    anio: str
    hasta: str | None  # último mes de este año con IPC publicado; None: aún ninguno
    ipc: float | None
    propio: float | None  # en los mismos meses que el IPC; None si no había inversiones desde enero
    hoy: float | None  # con los meses sin IPC, hasta hoy


@dataclass
class Informe:
    fondos: list[Fondo]
    meses: list[Mes]
    ultimo_ipc: str | None
    acumulado: tuple[int, float, float] | None  # (meses, inversiones, IPC), como mucho 12
    anio: Anio
    huecos: list[str] = field(default_factory=list)  # meses sin IPC en medio de la serie, estimados


def claves(conn: sqlite3.Connection) -> list[Clave]:
    filas = conn.execute(
        "SELECT t.concept_clean AS key, COUNT(*) AS n, -SUM(t.amount) AS aportado, MAX(t.date) AS ultimo,"
        " i.state, i.code, i.name, i.candidates,"
        f" MAX(COALESCE(t.subcategory, '') = '{AHORRO}') AS ahorro FROM transactions t LEFT JOIN investments i ON i.key = t.concept_clean"
        " WHERE t.concept_clean IN (SELECT concept_clean FROM transactions"
        "   WHERE flow_type = 'investment' OR category = 'Ahorro e inversion')"
        " GROUP BY t.concept_clean ORDER BY i.state = 'ignorada', ABS(SUM(t.amount)) DESC").fetchall()
    return [Clave(r["key"], r["n"], r["aportado"], r["ultimo"], r["state"], r["code"], r["name"],
                  json.loads(r["candidates"] or "[]"), build_fund_query(r["key"]),
                  conn.execute("SELECT date, amount FROM transactions WHERE concept_clean = ? ORDER BY date DESC",
                               (r["key"],)).fetchall(), bool(r["ahorro"])) for r in filas]


def _en_orden(aportes: Serie) -> Serie:
    """Por día y, dentro de él, primero lo que entra: el extracto no trae la hora, y un reembolso no sale de lo que aún no hay."""
    return sorted(aportes, key=lambda x: (x[0], -x[1]))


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


def _sin_huecos(ipc: Serie) -> tuple[Serie, list[str]]:
    """La serie con los meses que faltan en medio, y cuáles son. La subida entre los dos publicados se reparte por igual: si no, encadenar
    mes a mes se la saltaría. En Estados Unidos no hubo dato de octubre de 2025."""
    out, huecos = ipc[:1], []
    for mes, valor in ipc[1:]:
        antes, base = out[-1]
        faltan, m = [], periods.next_month(antes)
        while m < mes:
            faltan.append(m)
            m = periods.next_month(m)
        out += [(m, base * (valor / base) ** (i / (len(faltan) + 1))) for i, m in enumerate(faltan, 1)]
        out.append((mes, valor))
        huecos += faltan
    return out, huecos


def _ipc_en(ipc: Serie, month: str) -> float:
    """El índice de un mes; si aún no se ha publicado, el último que hay."""
    return ipc[max(0, bisect_right(ipc, (month, float("inf"))) - 1)][1]


def _este_anio(meses: list[Mes], tabla: dict[str, float], ultimo_ipc: str | None, hoy: str) -> Anio:
    y = hoy[:4]
    dic = f"{int(y) - 1}-12"
    hasta = ultimo_ipc if ultimo_ipc and ultimo_ipc[:4] == y and dic in tabla else None
    suyos = [x for x in meses if x.month[:4] == y and x.rento is not None]

    def encadena(xs: list[Mes]) -> float | None:
        return prod(1 + x.rento for x in xs) - 1 if xs else None

    # con un mes sin inversiones en medio, los dos lados de la comparación no cubrirían los mismos meses
    con_ipc = [x for x in suyos if x.month <= hasta] if hasta else []
    propio = encadena(con_ipc) if hasta and len(con_ipc) == int(hasta[5:]) else None
    return Anio(y, hasta, tabla[hasta] / tabla[dic] - 1 if hasta else None, propio, encadena(suyos))


def calcula(fondos: list[tuple[str, str, str, Serie, Serie]], ipc: Serie, hoy: str) -> Informe | None:
    """Pura. `fondos`: (ref, código, nombre, precios, aportaciones) con las aportaciones en positivo."""
    ipc, huecos = _sin_huecos(ipc)
    tabla = dict(ipc)
    ultimo_ipc = ipc[-1][0] if ipc else None
    out, vivos = [], []
    for ref, code, name, precios, aportes in fondos:
        compras = [(d, a, precio_en(precios, d)) for d, a in _en_orden(aportes)]
        validas = [(d, a, p) for d, a, p in compras if p]
        if not validas:
            continue
        saldo, tramos, incompleto = 0.0, [], False
        for d, a, p in validas:
            saldo += a / p
            if saldo * p < -0.01:
                incompleto = True
            if saldo * p < 0.01:  # menos de un céntimo es el redondeo de las participaciones, no lo que queda
                saldo = 0.0
            tramos.append((d, a, saldo))
        vivos.append((precios, tramos))
        anio = None
        if ultimo_ipc:
            antes = f"{int(ultimo_ipc[:4]) - 1}{ultimo_ipc[4:]}"
            p0, p1 = (precio_en(precios, periods.month_bounds(m)[1]) for m in (antes, ultimo_ipc))
            # los precios tienen que cubrir el año entero: si no, se compararía menos tiempo que el del IPC
            if p0 and p1 and antes in tabla and precios[0][0] <= periods.month_bounds(antes)[1] and precios[-1][0][:7] >= ultimo_ipc:
                anio = (p1 / p0 - 1, tabla[ultimo_ipc] / tabla[antes] - 1)
        out.append(Fondo(ref, code, name, sum(a for _, a, _ in validas), saldo * precio_en(precios, hoy),
                         precios[-1][0], [(d, a) for d, a, p in compras if not p], incompleto, anio))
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
        for _i, tramos in vivos:
            hasta = [t for t in tramos if t[0] <= dia]
            if hasta:
                aportado += sum(a for _d, a, _k in hasta)
                if ipc:
                    liston += sum(a * _ipc_en(ipc, m) / _ipc_en(ipc, d[:7]) for d, a, _ in hasta)
        rento = None
        if meses and meses[-1].valor > 0:  # encadena tramos entre aportaciones: aportar más no cuenta como ganar
            factor, previo = 1.0, meses[-1].valor
            for d in sorted({t[0] for _c, tramos in vivos for t in tramos if m <= t[0][:7] and t[0] <= dia} | {dia}):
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
    return Informe(sorted(out, key=lambda f: -f.valor), meses, ultimo_ipc, acumulado,
                   _este_anio(meses, tabla, ultimo_ipc, hoy), [m for m in huecos if m >= meses[0].month])


def _coste_medio(compras: list[tuple[str, float, float]], antes: float, precio: float) -> float:
    """Lo que costó, de media, cada participación que queda. `compras`, en orden: (día, euros, participaciones); `antes`, las que ya había,
    a `precio`. Un reembolso se lleva la parte del coste de lo que se vende, valga lo que valga ese día."""
    n, coste = antes, antes * precio
    for _i, euros, m in compras:
        coste = coste + euros if m > 0 else coste * max(0.0, 1 + m / n) if n else 0.0
        n = max(0.0, n + m)
    return coste / n if n else 0.0


def _traspasos(fs: list[_Extracto], limite: str) -> list[tuple[str, str, Traspaso]]:
    """(ref de origen, ref de destino, traspaso). Pasar dinero de un fondo a otro no sale en el extracto, pero se nota: en
    uno faltan participaciones y en otro sobran. Se fecha en la primera compra del que recibe, o después si el otro aún
    no tenía tantas. Entre un fondo y un plan de pensiones no se puede. Si en el que recibe aún sobra, también venía del
    otro, de antes del extracto: siempre que ese ya se comprara al empezar (hasta `limite`) y el que recibe, no.
    Lo apunta en `aportes` y deja en `falta` lo que siga sin explicar."""
    movs = []  # [de, a, día, participaciones de origen, lo que se vio comprar del origen]
    for de in [x for x in fs if x.falta < 0]:
        compras, saldo, desde = de.compras(), 0.0, None  # desde qué día tiene siempre lo que falta
        for d, _k, n in compras:
            saldo += n
            desde = None if saldo < -de.falta - 1e-6 else desde or d
        for a in sorted(fs, key=lambda x: -x.falta * (precio_en(x.precios, x.dia) or 0.0)):
            if a.falta <= 0 or bool(DGS.fullmatch(de.code)) != bool(DGS.fullmatch(a.code)):
                continue
            dia = max(a.primera(), desde or de.dia)
            p, q = precio_en(de.precios, dia), precio_en(a.precios, dia)
            tenia = sum(n for d, _, n in compras if d <= dia)
            if dia > min(de.dia, a.dia) or not p or not q or tenia <= 0:
                continue
            n = min(-de.falta, a.falta * q / p)
            if n < MIN_TRASPASO * tenia:
                continue
            movs.append([de, a, dia, n, [x for x in compras if x[0] <= dia]])
            de.falta, a.falta = de.falta + n, a.falta - n * p / q
    for m in sorted(movs, key=lambda m: -m[3] * precio_en(m[0].precios, m[2])):
        de, a, dia = m[:3]
        if a.falta > 0 and de.primera() <= limite < a.primera():
            n = a.falta * precio_en(a.precios, dia) / precio_en(de.precios, dia)
            m[3], de.falta, a.falta = m[3] + n, de.falta + n, 0.0
    out, salidas = [], {}
    for de, a, dia, n, vistas in sorted(movs, key=lambda m: m[2]):
        antes = max(0.0, de.falta)
        euros = n * precio_en(de.precios, dia)
        coste = _coste_medio(_en_orden([*vistas, *salidas.get(de.ref, [])]), antes, precio_en(de.precios, de.primera()))
        salidas.setdefault(de.ref, []).append((dia, -euros, -n))  # el siguiente traspaso ya no cuenta con estas
        out.append((de.ref, a.ref, Traspaso(dia, de.name, a.name, euros, n * coste)))
        de.aportes, a.aportes = (_en_orden([*x.aportes, (dia, e)]) for x, e in ((de, -euros), (a, euros)))
    return out


def _cuadra(x: _Extracto) -> tuple[str, float] | None:
    """La aportación que falta para que el día apuntado haya justo esas participaciones. Si hay más de las que se ven
    comprar, ya estaban antes de la primera aportación y entran con ella, a su precio; si hay menos, salieron ese día."""
    cuando = x.primera() if x.falta > 0 else x.dia
    p = precio_en(x.precios, cuando)
    return (cuando, x.falta * p) if p and abs(x.falta * p) >= 0.01 else None


def informe(conn: sqlite3.Connection, hoy: str) -> Informe | None:
    fs, apuntados = [], {}
    for f in conn.execute("SELECT ref, MIN(code) AS code, MIN(name) AS name FROM investments"
                          " WHERE state = 'confirmada' GROUP BY ref"):
        precios = [tuple(r) for r in conn.execute(
            "SELECT date, price FROM investment_prices WHERE ref = ? AND date <= ? ORDER BY date", (f["ref"], hoy))]
        aportes = [tuple(r) for r in conn.execute(
            f"SELECT date, -amount FROM transactions WHERE date <= ? AND {DE_INVERSION} AND concept_clean IN"
            " (SELECT key FROM investments WHERE ref = ? AND state = 'confirmada') ORDER BY date, amount", (hoy, f["ref"]))]
        x = _Extracto(f["ref"], f["code"], f["name"], precios, aportes)
        if dicho := apunte(conn, f"fondo:{x.ref}"):
            apuntados[x.ref] = dicho[0]
            x.dia = min(dicho[0], hoy)  # el extracto puede ir unos días por detrás
            x.falta = dicho[1] - sum(n for d, _, n in x.compras() if d <= x.dia)
        fs.append(x)
    inicio = conn.execute("SELECT MIN(date) AS d FROM transactions WHERE account IN"  # el de la tarjeta puede ser más antiguo
                          f" (SELECT account FROM transactions WHERE {DE_INVERSION})").fetchone()["d"] or hoy
    limite = (date.fromisoformat(inicio) + timedelta(days=YA_ESTABA)).isoformat()
    traspasos = _traspasos([x for x in fs if x.dia], limite)
    ajustes = {x.ref: ajuste for x in fs if x.dia and (ajuste := _cuadra(x))}
    ipc = [tuple(r) for r in conn.execute("SELECT month, value FROM cpi WHERE month <= ? ORDER BY month", (hoy[:7],))]
    if pais.sin_ipc(conn) or _ipc_de(conn) != pais.guardado(conn):
        ipc = []
    inf = calcula([(x.ref, x.code, x.name, x.precios, [*x.aportes, *([ajustes[x.ref]] if x.ref in ajustes else [])]) for x in fs], ipc, hoy)
    for f in inf.fondos if inf else []:
        f.ajuste, f.apuntado = ajustes.get(f.ref, ("", 0.0))[1], apuntados.get(f.ref)
        for de, a, t in traspasos:
            if f.ref in (de, a):
                f.traspasos.append(t)
                f.aportado += (t.euros - t.coste) * (1 if f.ref == de else -1)  # se lleva lo que costó, no lo que valía
    return inf


def _ipc_de(conn: sqlite3.Connection) -> str:
    """De qué país es el IPC guardado. Sin apuntar, del INE: es de antes de que hubiera otros."""
    r = conn.execute("SELECT value FROM meta WHERE key = 'ipc_pais'").fetchone()
    return r["value"] if r else pais.ESPANA


def dia_valor(conn: sqlite3.Connection, as_of: str) -> str:
    """Hasta qué día se valora: el último precio conocido o, si es posterior, el último movimiento."""
    d = conn.execute("SELECT MAX(date) AS d FROM investment_prices WHERE date <= ?", (date.today().isoformat(),)).fetchone()["d"]
    return max(as_of, d or as_of)


def apunte(conn: sqlite3.Connection, que: str) -> tuple[str, float] | None:
    """(día, cantidad) de lo que el usuario dijo que había ese día: euros en `aparte` (ahorro) y en `sin_precio` (cripto
    y demás), o participaciones en `fondo:<ref>`."""
    r = conn.execute("SELECT value FROM meta WHERE key = ?", (f"hoy_{que}",)).fetchone()
    return (r["value"][:10], float(r["value"][11:])) if r else None


def apunta(conn: sqlite3.Connection, que: str, cantidad: float | None) -> None:
    with conn:
        if cantidad is None:
            conn.execute("DELETE FROM meta WHERE key = ?", (f"hoy_{que}",))
        else:
            conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (f"hoy_{que}", f"{date.today().isoformat()} {cantidad:.6f}"))


def apunta_valor(conn: sqlite3.Connection, ref: str, euros: float | None) -> None:
    """Lo que vale hoy un fondo según el banco, guardado como participaciones: así sigue al precio y a lo que se aporte."""
    precios = [tuple(r) for r in conn.execute("SELECT date, price FROM investment_prices WHERE ref = ? ORDER BY date", (ref,))]
    precio = precio_en(precios, date.today().isoformat())
    if euros is None or precio:
        apunta(conn, f"fondo:{ref}", None if euros is None else euros / precio)


def _queda(movs: list[tuple], hasta: str) -> float:
    """Lo puesto menos lo retirado, cosa por cosa, en lo que no tiene precio. Vender por más de lo puesto es ganancia,
    no una deuda: no resta de lo demás. Comprar y vender por transferencia son claves distintas (A y DE).
    En bolsa el concepto dice cuántos títulos son: si se venden todos no queda nada, aunque se perdiera."""
    saldo: dict[str, float] = {}
    quedan: dict[str, float] = {}
    for _d, a, k, n in sorted((m for m in movs if m[0][:7] <= hasta), key=lambda m: (m[0], -m[1])):
        k = re.sub(r"^TRANSFERENCIA (A|DE) PARTICULAR( [A-Z]{4})? ", "", k)
        saldo[k] = max(0.0, saldo.get(k, 0.0) + a)
        if n is not None:
            quedan[k] = max(0.0, quedan.get(k, 0.0) + n)
            if not quedan[k]:
                saldo[k] = 0.0
    return sum(saldo.values())


def valoracion(conn: sqlite3.Connection, months: list[str], inf: Informe | None) -> dict:
    """Mes a mes, lo que vale todo lo invertido: los fondos identificados a su precio y el resto (sin identificar,
    sin seguir o sin precio) por lo que costó o, desde que el usuario lo apunta, por lo que dijo. `liston` suma ese resto igual, así la diferencia es solo de los fondos."""
    con_precio = {f.ref for f in inf.fondos} if inf else set()
    keys = {r["key"] for r in conn.execute("SELECT key, ref FROM investments WHERE state = 'confirmada'") if r["ref"] in con_precio}
    resto = [(r["date"], -r["amount"], r["k"], titulos(r["concept"])) for r in conn.execute(
        f"SELECT date, amount, concept, concept_clean AS k FROM transactions WHERE flow_type = 'investment' AND {DE_INVERSION}")
        if r["k"] not in keys] + [(*x, f.ref, None) for f in (inf.fondos if inf else []) for x in f.fuera]
    por_mes = {m.month: m for m in inf.meses} if inf else {}
    dicho = apunte(conn, "sin_precio")

    def otros(m: str) -> float:
        # shortcut: lo apuntado es el total sin precio; si luego se identifica algo de ahí, hay que volver a apuntarlo
        if not dicho or m < min(dicho[0][:7], months[-1]):
            return _queda(resto, m)
        return max(0.0, dicho[1] + sum(a for d, a, *_ in resto if d > dicho[0] and d[:7] <= m))

    out: dict = {"valor": [], "aportado": [], "liston": [], "sin_precio_apuntado": dicho and dicho[0]}
    for m in months:
        r, x = otros(m), por_mes.get(m)
        out["valor"].append(round(r + (x.valor if x else 0), 2))
        out["aportado"].append(round(r + (x.aportado if x else 0), 2))
        out["liston"].append(round(r + x.liston, 2) if x and x.liston is not None else None)
    out["sin_valorar"] = round(otros("9999-12"), 2)
    return out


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
        if c.state is not None or c.ahorro:
            continue
        hay: list[Candidato] = []
        if c.query is None:
            log(_("{concepto}: el concepto no dice qué fondo es; hace falta su código", concepto=c.key))
        else:
            try:
                hay = web.busca_nombre(c.query)
            except ProviderError as e:
                log(f"{c.key}: {e}")
                continue  # sin guardar: se reintenta la próxima vez
            log(ngettext("{concepto}: {n} candidato", "{concepto}: {n} candidatos", len(hay), concepto=c.key))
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
    # el mismo fondo puede venir de otra fuente: con la referencia ya confirmada no sale dos veces en la cartera
    ya = conn.execute("SELECT ref, code, name FROM investments WHERE state = 'confirmada' AND code = ?", (c["code"],)).fetchone()
    _guarda(conn, key, "confirmada", Candidato(**(ya or c)))
    return True


def ignora(conn: sqlite3.Connection, key: str) -> None:
    _guarda(conn, key, "ignorada")


def olvida(conn: sqlite3.Connection, key: str) -> None:
    with conn:
        conn.execute("DELETE FROM investments WHERE key = ?", (key,))


def refresca(conn: sqlite3.Connection, web: Mercados, *, hoy: date | None = None) -> list[str]:
    """Baja los precios y el IPC que falten de lo confirmado. Devuelve lo que no se ha podido bajar; uno no impide el resto."""
    hoy = hoy or date.today()
    primera = conn.execute("SELECT MIN(t.date) AS d FROM transactions t JOIN investments i ON i.key = t.concept_clean"
                           " WHERE i.state = 'confirmada'").fetchone()["d"]
    if primera is None:
        return []
    fallos = []
    enero = f"{int(primera[:4]) - (primera[5:7] == '01')}-01-01"  # con precios de antes de la primera aportación
    for ref, nombre in conn.execute("SELECT ref, MAX(COALESCE(name, key)) FROM investments WHERE state = 'confirmada' GROUP BY ref").fetchall():
        r = conn.execute("SELECT MIN(date) AS lo, MAX(date) AS hi FROM investment_prices WHERE ref = ?", (ref,)).fetchone()
        if r["hi"] and r["hi"] >= (hoy - timedelta(days=1)).isoformat():
            continue
        # si ahora hay movimientos más antiguos que los precios guardados, se piden desde el principio
        entero = r["hi"] is None or r["lo"] > f"{enero[:4]}-02"
        try:
            nuevos = web.precios(ref, enero if entero else r["hi"])
        except ProviderError:  # el detalle queda en web_calls
            fallos.append(_("los precios de {fondo}", fondo=nombre))
            continue
        if not nuevos and r["hi"] is None:
            fallos.append(_("los precios de {fondo}", fondo=nombre))
        with conn:
            conn.executemany("INSERT OR REPLACE INTO investment_prices (ref, date, price) VALUES (?, ?, ?)",
                             [(ref, d, p) for d, p in nuevos if p > 0])
    r = conn.execute("SELECT MIN(month) AS lo, MAX(month) AS hi FROM cpi").fetchone()
    codigo = pais.guardado(conn)
    if pais.sin_ipc(conn):
        return fallos
    if _ipc_de(conn) != codigo or r["hi"] is None or r["hi"] < periods.prev_month(hoy.isoformat()[:7]) or r["lo"] > enero[:7]:
        try:
            # entero cada vez: si la fuente cambia de base, no se mezclan dos escalas
            serie = web.ipc(codigo, (hoy.year - int(enero[:4]) + 1) * 12)
            if serie:
                with conn:
                    conn.execute("DELETE FROM cpi")
                    conn.executemany("INSERT INTO cpi (month, value) VALUES (?, ?)", serie)
                    conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('ipc_pais', ?)", (codigo,))
            else:
                fallos.append(_("el IPC"))
        except ProviderError:
            fallos.append(_("el IPC"))
    return fallos
