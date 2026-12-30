"""Solvencia estimada (moooney): una nota propia de 0 a 100 sobre los hábitos que se ven en los movimientos.

No es la puntuación de ningún banco ni agencia. Determinista y local: no llama a modelos, no escribe en la
base y toda entrada sale de transactions con fecha <= as_of, así que la nota de una fecha pasada se puede
reproducir (salvo el límite de la tarjeta y la declaración de deudas, que son los de hoy y vienen del entorno).
Cinco factores con pesos fijos, seis si el usuario declara que se ven todas sus deudas, curvas lineales a tramos y dos topes; los umbrales son
referencias internas de moooney (ver docs/DESIGN.md), no normativa.
"""

import math
import os
import re
import sqlite3
import statistics
from dataclasses import dataclass, field

from moooney.analytics import forecast, periods
from moooney.analytics.insights import _eur
from moooney.analytics.metrics import MonthSummary
from moooney.db.memoria import recuerda
from moooney.dinero import cuantos
from moooney.idioma import MESES, escribe_en

# Curvas (x, puntos): interpolación lineal entre nodos, recortada en los extremos.
CURVAS: dict[str, list[tuple[float, float]]] = {
    "ahorro": [(-0.05, 0), (0.0, 20), (0.10, 60), (0.20, 90), (0.30, 100)],  # tasa de ahorro
    "colchon": [(0, 0), (1, 35), (3, 75), (6, 100)],  # meses de gasto que cubre el saldo
    "estabilidad": [(0.10, 100), (0.30, 50), (0.50, 0)],  # cuánto bajan los ingresos en los meses flojos
    "carga_fija": [(0.35, 100), (0.70, 0)],  # gastos fijos / ingresos
    "cuotas": [(0.20, 100), (0.50, 0)],  # cuotas de préstamo / ingresos
    "uso_tarjeta": [(0.10, 100), (0.30, 80), (1.0, 0)],  # liquidación mensual media / límite
}
UMBRALES = {
    "min_meses": 3,  # meses completos sin hueco para dar nota
    "max_sin_categoria": 0.25,  # parte del dinero movido: con más, un traspaso o una inversión sin categoría falsean la nota
    "max_peso_faltante": 30,  # si faltan factores que pesan más, no hay nota
    "tope_colchon": 64,  # saldo < 1 mes de gasto
    "tope_incidencia": 59,  # cierre negativo o comisión de penalización en los 6 últimos meses
    "meses_incidencia": 6,
    "resta_incidencia": 25,  # puntos de «rojos» por mes con incidencia
    "cuota_nomina": 0.5,  # nómina en al menos la mitad de los meses
    "max_mes_sin_ingreso": 50,  # estabilidad máxima si algún mes no entra nada
    "deuda_alta": 0.35,  # solo para la línea informativa, cuando la deuda no puntúa
    "peso_cuotas": 0.6,  # dentro de la deuda; el resto, el uso de la tarjeta
    "perdida_consejo": 2,  # puntos perdidos mínimos para dar consejo
    "max_consejos": 3,
}
PESOS = {"ahorro": 25, "colchon": 25, "estabilidad": 20, "rojos": 20, "carga_fija": 10}
# Con la deuda declarada completa. Los fijos bajan más: las cuotas ya cuentan dentro de ellos.
PESOS_DEUDA = {"ahorro": 20, "colchon": 20, "estabilidad": 15, "rojos": 20, "carga_fija": 5, "deuda": 20}
BANDAS = [(80, "Sólida"), (65, "Estable"), (45, "Ajustada"), (0, "Frágil")]
NIVELES = ["baja", "media", "alta"]
# Comisiones que delatan un descubierto o un impago (términos bancarios genéricos; el mantenimiento no cuenta).
PENALIZACION = re.compile(r"DESCUBIERTO|RECLAMACION|POSICION DEUDORA|EXCEDIDO")


@dataclass
class Factor:
    key: str
    label: str
    weight: int
    points: float | None
    value: float | None
    detail: str


@dataclass
class Deuda:
    """Lo que se debe al mes. Solo existe si el usuario declara que se ven todas sus deudas."""

    cuotas: dict[str, float]
    tarjeta: dict[str, float]  # liquidaciones de la tarjeta
    limite: float | None


@dataclass
class Solvencia:
    total: int
    band: str
    confidence: str
    confidence_reasons: list[str]
    months: list[str]
    factors: list[Factor]
    cap_reason: str | None
    tips: list[tuple[str, str | None]]  # (texto, enlace o None)
    delta: int | None
    raw_total: int = 0  # antes de los topes
    debt_note: str | None = None
    missing: list[str] = field(default_factory=list)


def _curve(x: float, nodos: list[tuple[float, float]]) -> float:
    """Interpolación lineal entre nodos (x creciente), recortada en los extremos."""
    if x <= nodos[0][0]:
        return float(nodos[0][1])
    for (x0, p0), (x1, p1) in zip(nodos, nodos[1:], strict=False):
        if x <= x1:
            return p0 + (p1 - p0) * (x - x0) / (x1 - x0)
    return float(nodos[-1][1])


def _band(total: int) -> str:
    return next(nombre for corte, nombre in BANDAS if total >= corte)


def _num(x: float, dec: int = 1) -> str:
    return f"{x:.{dec}f}".replace(".", ",")


def _pct(x: float) -> str:
    return f"{x * 100:z.0f}\u00a0%"


def _fecha(iso: str) -> str:
    return f"{int(iso[8:10])} de {MESES[int(iso[5:7]) - 1]} de {iso[:4]}"


def _mes(m: str) -> str:
    return f"{MESES[int(m[5:7]) - 1]} {m[:4]}"


def _mascara(account: str) -> str:
    cola = re.sub(r"\W", "", account)[-4:]
    return f"****{cola}"


def _siguiente(x: float, nodos: list[float]) -> float | None:
    return next((n for n in nodos if n > x + 1e-9), None)


def _ventana(ancla: str) -> set[str]:
    """El mes ancla y los anteriores hasta completar la ventana de incidencias, en calendario."""
    out, m = set(), ancla
    for _ in range(UMBRALES["meses_incidencia"]):
        out.add(m)
        m = periods.prev_month(m)
    return out


def _meta(f: Factor, curva: str) -> float | None:
    """El primer nodo de la curva que da más puntos que los actuales."""
    return next((x for x, p in CURVAS[curva] if p > f.points + 1e-9 and x > f.value), None)


def _ganancia(s: Solvencia, nueva: Solvencia | None) -> str | None:
    """Lo que ganaría la nota, o None si no hay nada que se pueda prometer."""
    if nueva is None or nueva.raw_total <= s.raw_total:
        return None
    if nueva.total > s.total:
        return f"te subiría ~{cuantos(nueva.total - s.total, 'punto')}"
    if s.cap_reason:
        return f"sumaría ~{cuantos(nueva.raw_total - s.raw_total, 'punto')} en cuanto se levante el tope"
    return None


def _factores(summaries: list[MonthSummary], balance: float | None, neg_close_months: set[str],
              penalty_fee_months: set[str], nomina_by_month: dict[str, float] | None, has_balance_accounts: bool,
              bizum_by_month: dict[str, float] | None, objetivo: dict[str, float],
              deuda: Deuda | None = None) -> tuple[list[Factor], dict]:
    """Los factores y lo que hace falta después (tope, consejos, confianza)."""
    ms, n = summaries, len(summaries)
    ctx: dict = {}
    pesos = PESOS_DEUDA if deuda else PESOS

    # a) Capacidad de ahorro: mediana de la tasa; un mes sin ingresos cuenta como -100 %.
    tasas = [h.savings_rate if h.income > 0 else -1.0 for h in ms]
    r = objetivo.get("ahorro", statistics.median(tasas))
    ctx["r"] = r
    if all(h.income <= 0 for h in ms):
        det = "No hay ingresos en estos meses: el ahorro cuenta como 0"
    elif r < 0:
        det = f"Gastas un {_pct(-r)} más de lo que ingresas (mediana de {n} meses)"
    else:
        det = f"Ahorras el {_pct(r)} de lo que ingresas (mediana de {n} meses)"
    f_ahorro = Factor("ahorro", "Capacidad de ahorro", pesos["ahorro"], _curve(r, CURVAS["ahorro"]), r, det)

    # b) Colchón: saldo de las cuentas válidas entre el gasto medio de los 3 últimos meses (si esos meses
    # no hubo gasto, el de toda la ventana).
    gasto = sum(h.expenses for h in ms[-3:]) / len(ms[-3:])
    if gasto <= 0:
        gasto = sum(h.expenses for h in ms) / n
    ctx["gasto3"] = gasto
    if not has_balance_accounts or balance is None:
        f_colchon = Factor("colchon", "Colchón", pesos["colchon"], None, None,
                           "Tu banco no exporta saldo: no se puede medir el colchón")
    elif gasto <= 0:
        f_colchon = Factor("colchon", "Colchón", pesos["colchon"], None, None,
                           "No hay gastos en estos meses: no se puede medir el colchón")
    else:
        m = objetivo.get("colchon", max(0.0, balance) / gasto)
        f_colchon = Factor("colchon", "Colchón", pesos["colchon"], _curve(m, CURVAS["colchon"]), m,
                           f"Tu saldo cubre {_num(m)} meses de gasto")

    # c) Estabilidad de ingresos: nómina si la hay en la mitad de los meses; si no, ingresos sin bizums.
    nom = nomina_by_month or {}
    con_nomina = sum(1 for h in ms if nom.get(h.month, 0) > 0) >= UMBRALES["cuota_nomina"] * n
    ctx["con_nomina"] = con_nomina
    biz = bizum_by_month or {}
    serie = [nom.get(h.month, 0.0) if con_nomina else h.income - biz.get(h.month, 0.0) for h in ms]
    media = sum(serie) / n
    if media <= 0:
        f_estab = Factor("estabilidad", "Estabilidad de ingresos", pesos["estabilidad"], 0.0, None,
                         "No hay ingresos regulares en estos meses")
    else:
        # Solo cuentan los meses en que entra menos de lo normal: una paga extra no hace inestable un sueldo. Por √2, para que valga lo
        # mismo que el coeficiente de variación cuando los ingresos suben y bajan por igual.
        normal = statistics.median(serie)
        cv = objetivo.get("estabilidad", math.sqrt(2 * sum(min(0.0, x - normal) ** 2 for x in serie) / n) / normal if normal > 0
                          else statistics.pstdev(serie) / media)
        p = _curve(cv, CURVAS["estabilidad"])
        quien = f"Tus ingresos ({'nómina' if con_nomina else 'sin contar bizums'})"
        bajos = sum(x < normal * 0.995 for x in serie)
        det = (f"{quien} no bajan ningún mes de lo normal" if cv < 0.005 else f"{quien} solo llegan algunos meses" if normal <= 0
               else f"{quien} bajan de lo normal en {bajos} de {n} meses: una variación del {_pct(cv)}")
        if any(h.income - biz.get(h.month, 0.0) <= 0 for h in ms):  # sin ningún ingreso, no solo sin nómina
            p = min(p, UMBRALES["max_mes_sin_ingreso"])
            det += "; algún mes no entró nada"
        f_estab = Factor("estabilidad", "Estabilidad de ingresos", pesos["estabilidad"], p, cv, det)

    # d) Meses en rojo e incidencias (cierre diario negativo o comisión de penalización).
    meses = {h.month for h in ms}
    rojos = [h.month for h in ms if h.net < 0]
    ctx["meses_rojos"] = rojos
    incid = (neg_close_months | penalty_fee_months) & meses
    base = max(0.0, 100 - 200 * len(rojos) / n)
    p_rojos = max(0.0, base - UMBRALES["resta_incidencia"] * len(incid))
    det = f"{len(rojos)} de {n} meses en rojo"
    if incid:
        det += f"; {len(incid)} {'mes' if len(incid) == 1 else 'meses'} con descubierto o comisión de penalización"
    if not has_balance_accounts:
        det += " · descubiertos: sin saldo, no comprobados"
    f_rojos = Factor("rojos", "Meses en rojo e incidencias", pesos["rojos"], p_rojos, float(len(rojos)), det)

    # e) Peso de los gastos fijos sobre los ingresos (sustituye al esfuerzo de deuda, que no se ve entero).
    if all(h.fixed_expenses == 0 for h in ms):
        f_fija = Factor("carga_fija", "Peso de los gastos fijos", pesos["carga_fija"], None, None,
                        "Aún no hay gastos fijos detectados")
    else:
        ratios = [h.fixed_expenses / h.income for h in ms if h.income > 0]
        if not ratios:
            f_fija = Factor("carga_fija", "Peso de los gastos fijos", pesos["carga_fija"], 0.0, None,
                            "Hay gastos fijos pero ningún ingreso")
        else:
            f = objetivo.get("carga_fija", statistics.median(ratios))
            f_fija = Factor("carga_fija", "Peso de los gastos fijos", pesos["carga_fija"],
                            _curve(f, CURVAS["carga_fija"]), f, f"Los gastos fijos se llevan el {_pct(f)} de tus ingresos")
    out = [f_ahorro, f_colchon, f_estab, f_rojos, f_fija]

    # f) Deuda: cuotas sobre ingresos y, si hay límite y liquidaciones, uso de la tarjeta.
    if deuda:
        cuotas, ingresos = sum(deuda.cuotas.get(m, 0.0) for m in meses), sum(h.income for h in ms)
        dti = max(0.0, cuotas) / ingresos if ingresos > 0 else float(cuotas > 0)
        p = _curve(dti, CURVAS["cuotas"])
        det = f"Las cuotas se llevan el {_pct(dti)} de tus ingresos" if cuotas > 0 else "No se ven cuotas de préstamo"
        usado = sum(deuda.tarjeta.get(m, 0.0) for m in meses) / n
        if deuda.limite and usado > 0:
            uso = usado / deuda.limite
            p = UMBRALES["peso_cuotas"] * p + (1 - UMBRALES["peso_cuotas"]) * _curve(uso, CURVAS["uso_tarjeta"])
            det += f"; la tarjeta usa de media el {_pct(uso)} de su límite"
        elif deuda.limite:
            det += "; sin liquidaciones de tarjeta, su uso no se mide"
        out.append(Factor("deuda", "Deuda", pesos["deuda"], p, dti, det))
    return out, ctx


def score_from(summaries: list[MonthSummary], balance: float | None, neg_close_months: set[str],
               penalty_fee_months: set[str], nomina_by_month: dict[str, float] | None, has_balance_accounts: bool,
               *, bizum_by_month: dict[str, float] | None = None, loan_by_month: dict[str, float] | None = None,
               incidents: list[tuple[str, str]] | None = None, null_balance_accounts: int = 0,
               objetivo: dict[str, float] | None = None, ancla: str | None = None, deuda: Deuda | None = None,
               _consejos: bool = True) -> Solvencia | None:
    """La nota a partir de los agregados. Pura: sin base de datos.

    `incidents`: (fecha, cuenta enmascarada o «comisión») de cada cierre negativo o comisión de
    penalización, para explicar el tope. `objetivo` sustituye el valor de un factor (para calcular cuánto
    subiría la nota en los consejos). `ancla`: último mes cerrado del calendario (por defecto el último de
    summaries); la ventana del tope de incidencia son ese mes y los 5 anteriores, haya hueco o no."""
    ms, n = summaries, len(summaries)
    if n < UMBRALES["min_meses"]:
        return None
    factores, ctx = _factores(ms, balance, neg_close_months, penalty_fee_months, nomina_by_month,
                              has_balance_accounts, bizum_by_month, objetivo or {}, deuda)
    presentes = [f for f in factores if f.points is not None]
    peso = sum(f.weight for f in presentes)
    if 100 - peso > UMBRALES["max_peso_faltante"]:
        return None
    raw = round(sum(f.weight * f.points for f in presentes) / peso)

    # Topes sobre el número (no solo la banda): se queda el menor.
    topes: list[tuple[int, str, str]] = []
    colchon = factores[1]
    # Un tope solo cuenta si de verdad limita (tope < bruto).
    if colchon.value is not None and colchon.value < 1 and UMBRALES["tope_colchon"] < raw:
        topes.append((UMBRALES["tope_colchon"], f"Limitada a {UMBRALES['tope_colchon']}: tu saldo cubre menos"
                      " de un mes de gasto", "colchon"))
    recientes = _ventana(ancla or ms[-1].month)
    inc_rec = sorted(i for i in (incidents or []) if i[0][:7] in recientes)
    ultimo = inc_rec[-1] if inc_rec else None
    if (ultimo or (neg_close_months | penalty_fee_months) & recientes) and UMBRALES["tope_incidencia"] < raw:
        if ultimo is None:
            que = "hubo un descubierto en los últimos 6 meses"
        elif ultimo[1] == "comisión":
            que = f"te cobraron una comisión de penalización el {_fecha(ultimo[0])}"
        else:
            que = f"la cuenta {ultimo[1]} cerró en negativo el {_fecha(ultimo[0])}"
        topes.append((UMBRALES["tope_incidencia"], f"Limitada a {UMBRALES['tope_incidencia']}: {que}", "rojos"))
    tope = min(topes) if topes else None
    total = min(raw, tope[0]) if tope else raw

    # Confianza: por meses de historia, y un nivel menos por cada dato que falta. No toca el número.
    nivel = 0 if n < 6 else 1 if n < 12 else 2
    motivos = [f"{n} meses completos ({_mes(ms[0].month)} a {_mes(ms[-1].month)})"]
    if colchon.points is None:
        nivel, motivos = nivel - 1, [*motivos, "colchón sin medir"]
    for f in factores:
        if f.points is None and f.key != "colchon":
            nivel, motivos = nivel - 1, [*motivos, f"{f.label.lower()}: sin datos"]
    if not ctx["con_nomina"]:
        nivel, motivos = nivel - 1, [*motivos, "sin nómina detectada"]
    if null_balance_accounts:
        nivel -= 1
        motivos.append(f"{null_balance_accounts} {'cuenta' if null_balance_accounts == 1 else 'cuentas'} sin saldo"
                       " en los últimos 90 días")

    nota_deuda = None
    cuotas, ingresos = sum((loan_by_month or {}).get(h.month, 0.0) for h in ms), sum(h.income for h in ms)
    if deuda is None and cuotas > 0 and ingresos > 0:
        nota_deuda = (f"Tus cuotas de préstamo suponen el {_pct(cuotas / ingresos)} de tus ingresos (moooney marca alto"
                      f" a partir del {_pct(UMBRALES['deuda_alta'])}, referencia interna)")

    s = Solvencia(total=total, band=_band(total), confidence=NIVELES[max(0, nivel)], confidence_reasons=motivos,
                  months=[h.month for h in ms], factors=factores, cap_reason=tope[1] if tope else None, tips=[],
                  delta=None, raw_total=raw, debt_note=nota_deuda,
                  missing=[f"{f.label}: {f.detail}" for f in factores if f.points is None])
    if _consejos:
        args = (ms, balance, neg_close_months, penalty_fee_months, nomina_by_month, has_balance_accounts)
        kw = {"bizum_by_month": bizum_by_month, "incidents": incidents, "ancla": ancla, "deuda": deuda,
              "_consejos": False}
        s.tips = _tips(s, ctx, tope[2] if tope else None, ultimo if tope else None, args, kw)
    return s


def _tips(s: Solvencia, ctx: dict, clave_tope: str | None, ultimo: tuple[str, str] | None,
          args: tuple, kw: dict) -> list[tuple[str, str | None]]:
    """Hasta 3 consejos por puntos perdidos; la meta es el siguiente nodo de la curva y la ganancia se
    calcula volviendo a ejecutar score_from con el valor objetivo, para que lo prometido cuadre."""
    ms = args[0]
    peso = sum(f.weight for f in s.factors if f.points is not None)
    perdida = {f.key: f.weight * (100 - f.points) / peso for f in s.factors if f.points is not None}
    orden = sorted((k for k, v in perdida.items() if v >= UMBRALES["perdida_consejo"]), key=lambda k: -perdida[k])
    if clave_tope:
        orden = [clave_tope, *[k for k in orden if k != clave_tope]]
    fac = {f.key: f for f in s.factors}
    out: list[tuple[str, str | None]] = []
    for k in orden:
        f = fac[k]
        if k == "ahorro":
            meta = _meta(f, "ahorro")
            if meta is None:
                continue
            ing, gas = statistics.median(h.income for h in ms), statistics.median(h.expenses for h in ms)
            x = meta * ing - (ing - gas)
            gana = _ganancia(s, score_from(*args, **kw, objetivo={"ahorro": meta}))
            if x <= 0 or gana is None:
                continue
            out.append((f"Ahorrar ~{_eur(x)}/mes más (del {_pct(f.value)} al {_pct(meta)}) {gana}", "/goals"))
        elif k == "colchon":
            meta = _meta(f, "colchon")
            if meta is None:
                continue
            y = meta * ctx["gasto3"] - args[1]
            gana = _ganancia(s, score_from(ms, args[1] + y, *args[2:], **kw))
            if gana is None:
                continue
            luego = _siguiente(meta, [x for x, _ in CURVAS["colchon"]])
            txt = f"Te faltan ~{_eur(y)} para cubrir {_num(meta, 0)} {'mes' if meta == 1 else 'meses'} de gasto"
            txt += f" (luego {_num(luego, 0)})" if luego else ""
            out.append((f"{txt}: {gana}", None))
        elif k == "rojos":
            partes = []
            if ctx["meses_rojos"]:
                partes.append(f"En {', '.join(_mes(m) for m in ctx['meses_rojos'])} gastaste más de lo que ingresaste")
            if ultimo:
                # sale de la ventana cuando el último mes cerrado es X + 6: el último día de ese mes
                levanta = periods.month_of(ultimo[0])
                for _ in range(UMBRALES["meses_incidencia"]):
                    levanta = periods.next_month(levanta)
                que = ("te cobraron una comisión de penalización" if ultimo[1] == "comisión"
                       else f"la cuenta {ultimo[1]} cerró en negativo")
                partes.append(f"{que} el {_fecha(ultimo[0])}; el tope se levanta el"
                              f" {_fecha(periods.month_bounds(levanta)[1])} si no se repite")
            if partes:
                out.append(("; ".join(partes), None))
        elif k == "estabilidad" and f.value is not None:
            out.append((f"Tus ingresos varían un {_pct(f.value)} a la baja: un colchón mayor compensa esa variación", None))
        elif k == "carga_fija" and f.value is not None:
            out.append((f"Tus fijos se llevan el {_pct(f.value)} de tus ingresos; revisa los recurrentes", "/recurring"))
        elif k == "deuda":
            out.append((f"{f.detail}: bajarlo mejora la nota", None))
        if len(out) == UMBRALES["max_consejos"]:
            break
    return out or [("Vas bien: mantén el ahorro y el colchón como hasta ahora", None)]


def leer_limite(texto: str) -> float | None:
    """El límite de la tarjeta en euros, o None si no es un número positivo."""
    try:
        x = float(texto)
    except ValueError:
        return None
    return x if 0 < x < float("inf") else None


def _entradas(conn: sqlite3.Connection, as_of: str, first: str | None) -> tuple[list[MonthSummary], dict]:
    """Los meses completos y los agregados que necesita score_from, todo con fecha <= as_of."""
    # el histórico usa los recibos detectados con los datos de hoy
    first = first or periods.first_date(conn)
    mes = periods.month_of(as_of)
    # desde el mes siguiente: el de as_of entra si está completo (as_of es su último día)
    ms = forecast.full_months_before(conn, periods.next_month(mes), 12, as_of=as_of, first=first, cortar=True)
    if len(ms) < UMBRALES["min_meses"]:
        return ms, {}
    ancla = mes if periods.is_full_month(mes, as_of) else periods.prev_month(mes)
    meses = {h.month for h in ms}
    lo, hi = periods.month_bounds(ms[0].month)[0], periods.month_bounds(ms[-1].month)[1]
    # Cuentas válidas: no de tarjeta (su saldo puede ser deuda) y con algún saldo exportado.
    validas = [a for (a,) in conn.execute(
        "SELECT account FROM transactions WHERE account NOT LIKE 'tarjeta%' AND balance IS NOT NULL AND date <= ?"
        " GROUP BY account ORDER BY account", (as_of,))]
    balance = sum(forecast.account_balance(conn, a, until=as_of) or 0.0 for a in validas) if validas else None
    neg, incid = set(), []
    for a in validas:
        for d, b in forecast.closing_balances(conn, a, lo, hi).items():
            if b < 0 and d[:7] in meses:
                neg.add(d[:7])
                incid.append((d, _mascara(a)))
    pen = set()
    for r in conn.execute("SELECT date, concept_clean FROM transactions WHERE category = 'Comisiones bancarias'"
                          " AND date BETWEEN ? AND ?", (lo, hi)):
        if r["date"][:7] in meses and PENALIZACION.search((r["concept_clean"] or "").upper()):
            pen.add(r["date"][:7])
            incid.append((r["date"], "comisión"))

    def por_mes(where: str, signo: int) -> dict[str, float]:
        return {r["m"]: signo * float(r["s"]) for r in conn.execute(
            f"SELECT substr(date, 1, 7) AS m, SUM(amount) AS s FROM transactions WHERE {where}"
            " AND date BETWEEN ? AND ? GROUP BY m", (lo, hi))}

    cuotas = por_mes("subcategory = 'hipoteca y prestamo'", -1)
    deuda = None
    if os.environ.get("MOOONEY_DEBTS_COMPLETE") == "1":
        # shortcut: la liquidación es lo facturado, no lo pendiente; si se aplaza el pago (revolving) se queda
        # corta. Pedir el saldo dispuesto si algún día el banco lo exporta.
        deuda = Deuda(cuotas, por_mes("flow_type IN ('card_settlement', 'card_settlement_covered')", -1),
                      leer_limite(os.environ.get("MOOONEY_CARD_LIMIT", "")))
    nulos = 0
    if validas:
        ph = ",".join("?" for _ in validas)
        nulos = conn.execute(
            f"SELECT COUNT(DISTINCT account) AS n FROM transactions WHERE balance IS NULL AND account IN ({ph})"
            " AND date > date(?, '-90 day') AND date <= ?", (*validas, as_of, as_of)).fetchone()["n"]
    return ms, {
        "balance": balance, "neg_close_months": neg, "penalty_fee_months": pen,
        "nomina_by_month": por_mes("subcategory = 'nomina'", +1), "has_balance_accounts": bool(validas),
        "bizum_by_month": por_mes("subcategory = 'bizum recibido' AND flow_type = 'income'", +1),
        "loan_by_month": cuotas, "deuda": deuda,
        "incidents": incid, "null_balance_accounts": nulos, "ancla": ancla,
    }


def _sin_categoria(conn: sqlite3.Connection, ms: list[MonthSummary]) -> float:
    """Qué parte del dinero que entra y sale en esos meses no tiene categoría."""
    return conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN category IS NULL THEN ABS(amount) END) / SUM(ABS(amount)), 0) FROM transactions"
        " WHERE flow_type != 'transfer_internal' AND date BETWEEN ? AND ?",
        (periods.month_bounds(ms[0].month)[0], periods.month_bounds(ms[-1].month)[1])).fetchone()[0]


def _score(conn: sqlite3.Connection, as_of: str, first: str | None) -> Solvencia | None:
    ms, kw = _entradas(conn, as_of, first)
    return score_from(ms, **kw) if kw and _sin_categoria(conn, ms) <= UMBRALES["max_sin_categoria"] else None


def _fin_mes_anterior(month: str) -> str:
    return periods.month_bounds(periods.prev_month(month))[1]


@recuerda
@escribe_en("es")
def score(conn: sqlite3.Connection, as_of: str, first: str | None) -> Solvencia | None:
    """La nota a fecha as_of, con la variación respecto al cierre del mes anterior."""
    s = _score(conn, as_of, first)
    if s is not None:
        prev = _score(conn, _fin_mes_anterior(periods.month_of(as_of)), first)
        s.delta = s.total - prev.total if prev else None
    return s


@recuerda
@escribe_en("es")
def faltan(conn: sqlite3.Connection, as_of: str, first: str | None) -> list[str]:
    """Por qué no hay nota: lo que falta, para enseñarlo cuando score devuelve None."""
    ms, kw = _entradas(conn, as_of, first)
    if not kw:
        return [f"Faltan datos: hacen falta al menos {UMBRALES['min_meses']} meses completos (hay {len(ms)})"]
    if (parte := _sin_categoria(conn, ms)) > UMBRALES["max_sin_categoria"]:
        return [f"El {_pct(parte)} del dinero que has movido no tiene categoría: pónsela en Comercios para ver la nota"]
    factores, _ = _factores(ms, kw["balance"], kw["neg_close_months"], kw["penalty_fee_months"],
                            kw["nomina_by_month"], kw["has_balance_accounts"], kw["bizum_by_month"], {}, kw["deuda"])
    return ["Datos insuficientes", *[f"{f.label}: {f.detail}" for f in factores if f.points is None]]


@recuerda
@escribe_en("es")
def history(conn: sqlite3.Connection, as_of: str, first: str | None, n: int = 12) -> list[tuple[str, int, str]]:
    """La nota al cierre de cada uno de los n últimos meses cerrados (sin persistir nada). Los meses sin
    nota se omiten: no se pintan como 0."""
    meses, m = [], periods.month_of(as_of)
    for _ in range(n):
        m = periods.prev_month(m)
        if first is not None and m < periods.month_of(first):
            break
        meses.append(m)
    out = []
    for m in reversed(meses):
        s = _score(conn, periods.month_bounds(m)[1], first)
        if s is not None:
            out.append((m, s.total, s.band))
    return out
