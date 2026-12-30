"""Las gráficas que se dibujan en el servidor: el flujo del dinero, el saldo y la línea de cada categoría en Tendencias.

Salen ya hechas en la página, en SVG que solo se estira a lo ancho (`preserveAspectRatio="none"`): se ven sin JavaScript, en papel
y en la demo estática. Aquí va la geometría; el color lo pone el CSS, y el navegador solo añade elegir y leer un punto."""

from math import ceil, floor, log10

from moooney.categorize.taxonomy import nombre_categoria
from moooney.idioma import _

ALTO = 260  # lo que mide, en px, todo lo que entra
FILA, FUENTE = 40, 52  # alto mínimo de una fila de gasto y de un ingreso: lo que pide su texto
MAX_GASTOS, MAX_INGRESOS = 8, 5  # los demás van juntos en una fila
GROSOR = 2  # lo mínimo para que se vea


def _cts(x: float) -> int:
    return round(x * 100)


def _juntar(nodos: list[dict], cuantos: int, nombre: str, tipo: str) -> list[dict]:
    """Los mayores y una fila con el resto, que lleva los suyos en `resto`. Uno solo no se junta: ocuparía lo mismo."""
    if len(nodos) <= cuantos + 1:
        return nodos
    resto = nodos[cuantos:]
    return [*nodos[:cuantos], {"tipo": tipo, "nombre": nombre.format(n=len(resto)), "cts": sum(n["cts"] for n in resto), "resto": resto}]


def _filas(nodos: list[dict], minimo: int, k: float) -> int:
    """Lo que mide cada nodo: su barra (`h`) y la fila que la lleva (`fila`). Devuelve el alto de todas."""
    for n in nodos:
        n["importe"] = n["cts"] / 100
        n["h"] = round(max(GROSOR, n["cts"] * k), 1)
        n["fila"] = max(minimo, ceil(n["h"]) + 6)
    return sum(n["fila"] for n in nodos)


def _cinta(a0: float, a1: float, b0: float, b1: float) -> str:
    """Una cinta de x = 0 a x = 100: del tramo a0–a1 al tramo b0–b1."""
    a0, a1, b0, b1 = (round(v, 1) for v in (a0, a1, b0, b1))
    return f"M0 {a0}C50 {a0} 50 {b0} 100 {b0}V{b1}C50 {b1} 50 {a1} 0 {a1}Z"


def flujo(ingresos: list[dict], gastos: list[dict], apartado: float) -> dict | None:
    """De dónde viene y en qué se va el dinero de un periodo, en un solo dibujo que cuadra al céntimo: lo que entra es igual a lo que
    se gasta, se aparta y queda; si se ha gastado más, la diferencia sale de lo que ya había. En una categoría en la que han devuelto
    más de lo gastado, el dinero entra. `ingresos` son los de `queries.income_sources`; `gastos` lleva `nombre`, `importe` y lo que
    la plantilla quiera enseñar en su fila. None si no se ha movido nada."""
    entra = [{"tipo": "ingreso", "nombre": i["sub"], "cts": _cts(i["total"]), "categoria": i["category"]} for i in ingresos]
    sale = [{**g, "tipo": "gasto", "cts": _cts(g["importe"])} for g in gastos]
    devuelto = [{"tipo": "devuelto", "nombre": g["nombre"], "cts": -g["cts"]} for g in sale if g["cts"] < 0]
    quitado = [{**i, "tipo": "quitado", "nombre": _("{nombre}, devuelto", nombre=nombre_categoria(i["nombre"])), "cts": -i["cts"], "importe": -i["cts"] / 100} for i in entra if i["cts"] < 0]
    entra = sorted([*(i for i in entra if i["cts"] > 0), *devuelto], key=lambda e: -e["cts"])
    sale = sorted([*(g for g in sale if g["cts"] > 0), *quitado], key=lambda g: -g["cts"])
    aparta = _cts(apartado)
    queda = sum(e["cts"] for e in entra) - sum(s["cts"] for s in sale) - aparta
    # lo que no es ingreso va aparte, detrás: juntarlo con «Otras entradas» lo escondería
    entra = _juntar(entra, MAX_INGRESOS, _("Otras {n} entradas"), "ingreso")
    entra += [{"tipo": "ahorro", "nombre": _("De tus ahorros"), "cts": -aparta}] * (aparta < 0)
    entra += [{"tipo": "saldo", "nombre": _("De lo que ya tenías"), "cts": -queda}] * (queda < 0)
    total = sum(e["cts"] for e in entra)
    if total <= 0:
        return None
    guardado = [{"tipo": "queda", "nombre": _("Te queda"), "cts": queda}] * (queda > 0)
    guardado += [{"tipo": "ahorro", "nombre": _("Apartado"), "cts": aparta}] * (aparta > 0)
    sale = [*guardado, *_juntar(sale, MAX_GASTOS, _("Otras {n} categorías"), "gasto")]

    k = ALTO / total
    altos = _filas(entra, FUENTE, k), _filas(sale, FILA, k)
    alto = max(*altos, ALTO)
    margen = [(alto - x) / 2 for x in altos]  # cada lado, centrado
    centro = (alto - ALTO) / 2  # por donde pasa todo junto antes de repartirse
    for nodos, y, entrando in ((entra, margen[0], True), (sale, margen[1], False)):
        y_centro = centro
        for n in nodos:
            barra = (y + (n["fila"] - n["h"]) / 2, y + (n["fila"] + n["h"]) / 2)
            tramo = (y_centro, y_centro + n["cts"] * k)
            n["cinta"] = _cinta(*barra, *tramo) if entrando else _cinta(*tramo, *barra)
            y, y_centro = y + n["fila"], tramo[1]
    return {"entra": entra, "sale": sale, "alto": alto, "centro": centro, "margen": margen, "total": total / 100}


def marcas(lo: float, hi: float) -> list[float]:
    """Las rayas de un eje, tres o cuatro, en números redondos (1, 2 o 5 por diez, cien, mil…), dentro de `lo` y `hi`."""
    paso = 10 ** floor(log10(max(hi - lo, 3) / 3))  # de euro en euro como poco: los rótulos no llevan céntimos
    paso *= next((m for m in (1, 2, 5) if (hi - lo) / (paso * m) <= 4), 10)
    return [paso * i for i in range(ceil(lo / paso), floor(hi / paso) + 1)]


ALTO_SALDO, AIRE = 196, (22, 46)  # px; arriba caben los cobros; abajo, el punto más bajo y, en otra línea, las fechas


def saldo(real: list[tuple[str, float]], previsto: list[dict] = (), proximos: list[dict] = ()) -> dict | None:
    """La línea del saldo: lo que ha habido cada día (`forecast.saldos_diarios`) y, detrás, lo previsto (`forecast.saldo_previsto`), con
    los cobros y pagos que más la mueven y el punto más bajo de hoy en adelante (o de lo pasado, si no hay previsión). Todo va en
    porcentajes del ancho y del alto. None con menos de dos días."""
    puntos = [*real, *((p["date"], p["saldo"]) for p in previsto)]
    if len(real) < 2:
        return None
    lo, hi = min(v for _d, v in puntos), max(v for _d, v in puntos)
    lo, hi = (min(lo, 0.0), max(hi, 0.0)) if lo < hi / 2 else (lo, hi)  # con el saldo siempre alto, desde cero sería una raya plana
    alto = ALTO_SALDO - sum(AIRE)

    def x(i: int) -> float:
        return round(i / (len(puntos) - 1) * 100, 2)

    def y(v: float) -> float:
        return round(AIRE[0] + (hi - v) / ((hi - lo) or 1.0) * alto, 1)

    hoy = len(real) - 1
    linea = f"M0 {y(real[0][1])}" + "".join(f"H{x(i)}V{y(v)}" for i, (_d, v) in enumerate(real) if i)
    bajo = min(range(hoy if previsto else 0, len(puntos)), key=lambda i: puntos[i][1])
    dia = {d: i for i, (d, _v) in enumerate(puntos)}
    hitos: list[dict] = []
    for r in sorted(proximos, key=lambda r: -abs(r["amount_avg"])):
        i = dia.get(r["next_expected"], 0)
        # los que se notan en la línea, y con sitio para su rótulo
        if i > hoy and abs(r["amount_avg"]) > (hi - lo) / 8 and all(abs(i - h["i"]) > len(puntos) / 9 for h in hitos) and len(hitos) < 3:
            entra = r["amount_avg"] > 0
            hitos.append({"i": i, "x": x(i), "y": y(puntos[i][1]) if entra else y(puntos[i - 1][1]), "entra": entra,
                          "nombre": r["key"], "importe": r["amount_avg"]})
    # fechas en el eje: una por semana, por mes, por trimestre… las que caben también en un móvil
    dias = [(i, d) for i, (d, _v) in enumerate(puntos)][::7]
    salto = 0
    if len(puntos) > 35:
        meses = [(i, d) for i, (d, _v) in enumerate(puntos) if d[8:] == "01"]
        salto = 1 if len(meses) <= 12 else 3 if len(meses) <= 18 else 6 if len(meses) <= 36 else 12
        dias = [(i, d) for i, d in meses if (int(d[5:7]) - 1) % salto == 0]
    return {
        "alto": ALTO_SALDO, "linea": linea, "area": f"{linea}V{y(max(lo, 0.0))}H0Z" if lo <= 0 else "",
        "prevista": "M" + "L".join(f"{x(i)} {y(puntos[i][1])}" for i in range(hoy, len(puntos))) if previsto else "",
        "hoy": {"x": x(hoy), "y": y(real[-1][1]), "dia": real[-1][0]},
        "bajo": {"x": x(bajo), "y": y(puntos[bajo][1]), "dia": puntos[bajo][0], "saldo": puntos[bajo][1], "ultimo": bajo == len(puntos) - 1, "hoy": bajo == hoy},
        "eje": [{"y": y(v), "valor": v} for v in marcas(lo, hi)],
        "dias": [{"x": x(i), "dia": d} for i, d in dias], "salto": salto,
        "hitos": hitos,
        "datos": {"dias": [d for d, _v in puntos], "saldos": [v for _d, v in puntos], "hoy": hoy, "cobros": [p["cobros"] for p in previsto]},
    }


ALTO_MINI = 40


def mini(serie: list[float], previsto: list[tuple[str, float, float, float]], hueco: int = 0) -> dict:
    """Hasta dos años y los meses previstos con su rango, en una línea del tamaño de una fila. Desde cero y con escala propia: cuenta la forma,
    que el importe ya va escrito al lado. `hueco` son los meses que aún no se conocen enteros, casi siempre solo el que está en curso."""
    n = len(serie) + hueco + len(previsto)
    lo, hi = min(0.0, *serie), max(*serie, *(f[3] for f in previsto), 1.0)

    def punto(i: int, v: float) -> str:
        return f"{round(i / (n - 1) * 100, 1)} {round(3 + (hi - v) / (hi - lo) * (ALTO_MINI - 6), 1)}"

    ultimo, futuro = len(serie) - 1, range(len(serie) + hueco, n)
    sube = [punto(ultimo, serie[-1]), *(punto(i, f[3]) for i, f in zip(futuro, previsto, strict=True))]
    baja = [punto(i, f[2]) for i, f in zip(futuro, previsto, strict=True)]
    return {"alto": ALTO_MINI, "linea": "M" + "L".join(punto(i, v) for i, v in enumerate(serie)),
            "prevista": "M" + "L".join([sube[0], *(punto(i, f[1]) for i, f in zip(futuro, previsto, strict=True))]),
            "banda": "M" + "L".join([*sube, *reversed(baja)]) + "Z"}
