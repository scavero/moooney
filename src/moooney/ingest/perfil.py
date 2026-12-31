"""Perfil de un banco: qué columna es cada cosa y cómo se escriben sus fechas e importes.

`propone` lo deduce de las filas: los nombres de las columnas, en varios idiomas, y lo que hay en ellas. Cuando el extracto trae
saldo, manda la aritmética: el saldo de partida de cada movimiento tiene que ser el final de otro, y con eso se sabe si el signo,
los decimales y las columnas están bien. `aplica` lee con el perfil ya fijado y es estricto: una celda que no encaja
es un error con su fila. Un perfil no guarda ningún movimiento, así que se puede compartir (`compartible`).
"""

import json
import re
import sqlite3
from collections import Counter
from statistics import fmean

import yaml
from pydantic import BaseModel, Field

from moooney.idioma import _
from moooney.ingest.columnas import ALIAS, NETOS, RESTA, SUMA, TODOS
from moooney.ingest.operaciones import forma_interna
from moooney.ingest.parse_santander import (
    IBAN_RE,
    InspectResult,
    ParseError,
    extract_account,
    extract_card_account,
    normalize_name,
)
from moooney.ingest.valores import (
    CODIGOS,
    codigo_de,
    decimal_de,
    es_fecha,
    es_importe,
    es_moneda,
    lee_fecha,
    lee_importe,
    moneda_escrita,
    orden_de_fechas,
    una_moneda,
)
from moooney.monedas import AMBIGUOS, MONEDAS

MAX_CABECERA = 60
MUESTRA = 200

_DESCARTA = re.compile(r"PEND|DECLIN|REVERT|FAIL|CANCEL|RECHAZ|DENEG|REJECT|VORGEMERKT|ANNUL|EN ATTENTE")
# Filas que solo dicen un saldo o un total, aunque lleven fecha e importe
_NO_ES_MOVIMIENTO = re.compile(r"(?:OPENING|CLOSING|INITIAL|FINAL|PREVIOUS) BALANCE|BALANCE (?:BROUGHT|CARRIED) FORWARD|TURNOVER|"
                               r"SALDO (?:INICIAL|FINAL|ANTERIOR|INIZIALE|FINALE|PRECEDENTE)|(?:ANCIEN|NOUVEAU) SOLDE|"
                               r"(?:ALTER|NEUER|ANFANGS|END)\s?SALDO|ALGSALDO|LOPPSALDO|KAIVE")


class Mezcla(ParseError):
    """El extracto dice la moneda fila a fila y trae varias: hay que elegir cuál se carga. `monedas`, la que más sale primero."""

    def __init__(self, monedas: list[str]):
        super().__init__(_("trae importes en {monedas}: súbelo en «Importar» para elegir cuál se carga", monedas=_(" y ").join(monedas)))
        self.monedas = monedas


class Perfil(BaseModel):
    banco: str = Field(default="", max_length=60)
    cabecera: list[str] = []  # normalizada; vacía si el fichero no la trae
    columnas: dict[str, int]
    fecha: str = Field(default="dmy", pattern="^(dmy|mdy|ymd)$")
    decimal: str = Field(default=",", pattern="^[.,]$")
    invertir: bool = False  # el banco escribe los gastos en positivo
    tarjeta: bool = False
    moneda: str = Field(default="", pattern=f"^({CODIGOS}|)$")  # la que dijo la persona, si el fichero no lo aclara
    anio: int | None = Field(default=None, ge=1990, le=2100)  # el del último movimiento, si un PDF no lo dice: vale para ese fichero
    cuenta: str = Field(default="", max_length=60)  # "": la dice el propio fichero (IBAN o número de tarjeta)


def vacia(v: object) -> bool:
    return v is None or (isinstance(v, str) and v.strip() in ("", "—"))


def _recorta(fila: tuple) -> list:
    f = list(fila)
    while f and vacia(f[-1]):
        f.pop()
    return f


_LATINAS = str.maketrans("aceiopxy", "асеіорху")


def _titulo(v: object) -> str:
    """«Betrag (EUR)», «Importe EUR» y «Importe (€)» son el mismo nombre de columna."""
    n = normalize_name("" if v is None else v).replace("_", " ")
    if re.search("[а-я]", n):  # hay bancos que mezclan letras latinas que se ven igual
        n = n.translate(_LATINAS)
    n = re.sub(rf"\s*(?:\([^)]*\)|\[[^]]*\]|\ben euros?\b|\b(?:{CODIGOS.lower()})\b|€)\s*$", "", n).strip(" :.*") or n
    partes = [p.strip() for p in n.split("/")]
    if n not in TODOS and any(set(partes) <= set(nombres) for nombres in ALIAS.values()):  # «Deposits/Additions»: dos nombres de lo mismo
        return partes[0]
    return n


def firma(fila: tuple | list) -> list[str]:
    return [normalize_name("" if v is None else v) for v in _recorta(tuple(fila))]


_DINERO = ("importe", "cargo", "abono", "saldo", "comision")


def _es_movimiento(fila: tuple) -> bool:
    return any(es_fecha(c) for c in fila if not vacia(c)) and any(es_importe(c) for c in fila if not vacia(c))


def _nombrada(fila: tuple) -> bool:
    """¿Es una fila de títulos con nombres conocidos, uno al menos de fecha y otro de dinero?"""
    titulos = {_titulo(c) for c in fila if isinstance(c, str)}
    return bool(titulos & {*ALIAS["fecha"]}) and bool(titulos & {*ALIAS["importe"], *ALIAS["cargo"], *ALIAS["abono"]})


def busca_cabecera(filas: list[tuple]) -> tuple[int, int | None]:
    """(índice del primer movimiento, índice de la cabecera o None). ParseError si no hay movimientos."""
    for j, fila in enumerate(filas[:MAX_CABECERA]):
        if _nombrada(fila) and (i := next((i for i in range(j + 1, len(filas)) if _es_movimiento(filas[i])), None)) is not None:
            return i, j
    for i, fila in enumerate(filas[:MAX_CABECERA]):  # sin nombres conocidos: por lo que hay en las celdas
        if not _es_movimiento(fila):
            continue
        siguiente = next((f for f in filas[i + 1:] if _recorta(f)), None)
        if siguiente is not None and not _es_movimiento(siguiente):
            continue  # «Saldo a 01/02/2026: 1.000,00» suelto encima de la tabla
        previas = [j for j in range(i) if _recorta(filas[j])]
        if previas and len([c for c in filas[previas[-1]] if not vacia(c)]) >= 2 and not any(
                es_fecha(c) or es_importe(c) for c in filas[previas[-1]] if not vacia(c)):
            return i, previas[-1]
        return i, None
    raise ParseError(_("no encuentro ninguna fila con una fecha y un importe"))


def _columna(filas: list[tuple], i: int) -> list:
    return [f[i] for f in filas if i < len(f) and not vacia(f[i])]


def _vale(objetivo: str, valores: list) -> bool:
    """¿Lo que hay en la columna es lo que dice su nombre?"""
    textos = [normalize_name(v).upper() for v in valores]
    if objetivo in ("fecha", "fecha_valor"):
        return bool(valores) and sum(map(es_fecha, valores)) >= 0.9 * len(valores)
    if objetivo in _DINERO:
        # un cargo o un abono pueden estar enteros en blanco en un extracto corto
        return sum(map(es_importe, valores)) >= 0.9 * len(valores) and (bool(valores) or objetivo not in ("importe", "saldo"))
    if objetivo == "sentido":
        return bool(valores) and all(t in RESTA | SUMA for t in textos)
    if objetivo == "moneda":
        return bool(valores) and all(map(es_moneda, textos))
    return bool(valores)


def _por_nombre(cabecera: list, filas: list[tuple]) -> dict[str, int]:
    titulos = [_titulo(c) for c in cabecera]
    out: dict[str, int] = {}
    for objetivo, alias in ALIAS.items():
        if objetivo in ("cargo", "abono") and "importe" in out:
            continue
        for a in alias:
            i = next((i for i, t in enumerate(titulos) if t == a and i not in out.values() and _vale(objetivo, _columna(filas, i))), None)
            if i is not None:
                out[objetivo] = i
                break
    if "importe" in out and titulos[out["importe"]] in NETOS:
        out.pop("comision", None)
    if ("cargo" in out) != ("abono" in out):  # una sola de las dos no dice los ingresos o no dice los gastos
        out.pop("cargo", out.pop("abono", None))
    return out


def _identificadores(valores: list) -> bool:
    """IBAN, números de cuenta, referencias: una sola palabra, larga y con cifras. No le dicen nada a nadie."""
    return bool(valores) and all(re.fullmatch(r"(?=.*\d.*\d.*\d)[\w.\-/*]{8,}|[A-Z]{2}\d{2}[A-Z0-9 ]{10,40}", str(v).strip()) for v in valores)


def _sentido(columnas: dict[str, int], filas: list[tuple], ancho: int) -> None:
    """La columna que dice si suma o resta, se llame como se llame: solo tiene esas palabras, y de las dos clases."""
    if "importe" not in columnas or "sentido" in columnas:
        return
    if any(str(v).strip().startswith(("-", "\u2212", "(")) or isinstance(v, (int, float)) and v < 0 for v in _columna(filas, columnas["importe"])):
        return  # el signo ya está en el importe
    for i in range(ancho):
        suyos = {normalize_name(v).upper() for v in _columna(filas, i)}
        if i not in {columnas.get(c) for c in columnas if c != "tipo"} and suyos <= RESTA | SUMA and suyos & RESTA and suyos & SUMA:
            columnas["sentido"] = i
            if columnas.get("tipo") == i:
                del columnas["tipo"]
            return


def _por_contenido(out: dict[str, int], filas: list[tuple], ancho: int) -> None:
    """Lo que el nombre no ha aclarado: la primera columna de fechas, la de importes que cuadre con el saldo y el texto más largo."""
    libres = [i for i in range(ancho) if i not in out.values()]
    if "fecha" not in out and (i := next((i for i in libres if _vale("fecha", _columna(filas, i))), None)) is not None:
        out["fecha"] = i
        libres.remove(i)
    if "importe" not in out and "cargo" not in out:
        dinero = [i for i in libres if (c := _columna(filas, i)) and _vale("importe", c)
                  and any(not isinstance(v, str) or re.search(r"[.,]\d", v) for v in c)]
        saldos = [out["saldo"]] if "saldo" in out else dinero
        for imp in dinero:
            for sal in saldos:
                if imp != sal and len(filas) >= 3 and _cuadra_crudo(filas, imp, sal):
                    out["importe"], out["saldo"] = imp, sal
                    break
            if "importe" in out:
                break
        if "importe" not in out:
            _sin_saldo(out, filas, dinero)
        libres = [i for i in libres if i not in out.values()]
    if "importe" in out and "saldo" not in out and len(filas) >= 3:  # con un saldo, aunque se llame de otra manera, se comprueba todo
        out.update({"saldo": i} if (i := next((i for i in libres if (c := _columna(filas, i)) and _vale("importe", c)
                                               and _cuadra_crudo(filas, out["importe"], i)), None)) is not None else {})
        libres = [i for i in libres if i not in out.values()]
    if "concepto" not in out and "nombre" not in out:
        largo = {i: sum(len(v) for v in c if isinstance(v, str)) for i in libres
                 if not _vale("importe", c := _columna(filas, i)) and not _vale("fecha", c) and not _identificadores(c)}
        if largo and max(largo.values()):
            out["concepto"] = max(largo, key=largo.get)


def _sin_saldo(out: dict[str, int], filas: list[tuple], dinero: list[int]) -> None:
    """El importe, sin nombres ni saldo que lo aclaren: la única columna de dinero o, si hay varias, la única con negativos. Con otra que
    solo se llena cuando esa está vacía, son cargos y abonos."""
    negativas = [i for i in dinero if any(str(v).strip().startswith(("-", "\u2212")) for v in _columna(filas, i))]
    if len(dinero) == 1:
        out["importe"] = dinero[0]
    elif len(negativas) == 1:
        cargo = negativas[0]
        abono = next((i for i in dinero if i != cargo and all((i < len(f) and not vacia(f[i])) != (cargo < len(f) and not vacia(f[cargo]))
                                                              for f in filas)), None)
        out.update({"importe": cargo} if abono is None else {"cargo": cargo, "abono": abono})


def _cuadra_crudo(filas: list[tuple], imp: int, sal: int) -> bool:
    utiles = [(f[imp], f[sal] if sal < len(f) and not vacia(f[sal]) else None) for f in filas if imp < len(f) and not vacia(f[imp])]
    dec = decimal_de([v for par in utiles for v in par if v is not None])[0]
    try:
        pares = [(lee_importe(i, dec), None if s is None else lee_importe(s, dec)) for i, s in utiles]
    except ParseError:
        return False
    # en positivo o en negativo: hay bancos que escriben los gastos sin signo
    return sum(s is not None for _, s in pares) >= 3 and not min(descuadres(pares), descuadres([(-i, s) for i, s in pares]))


def descuadres(movs: list[tuple[float, float | None]]) -> int:
    """Saldos que no salen de ningún otro sumando lo que hay entre los dos, sin contar el primero del extracto.

    Si todos los movimientos (importe, saldo) llevan el suyo no depende del orden de las filas: cada banco las pone a su manera. Hay
    bancos que solo lo dan al acabar el día: entonces se suma lo que hay de uno al siguiente, y el orden es el del fichero o su contrario.
    De un saldo se tiene que poder llegar a todos los demás: unos que solo casan entre ellos («1000 a 990» y «990 a 1000») son otro trozo.
    """
    def mal(filas: list[tuple[float, float | None]]) -> int:
        tramos, suma = [], 0
        for i, s in filas:
            suma += round(i * 100)
            if s is not None:
                tramos.append((round(s * 100) - suma, round(s * 100)))
                suma = 0
        trozo: dict[int, int] = {}  # cada saldo, con otro de su mismo trozo

        def raiz(x: int) -> int:
            while trozo.setdefault(x, x) != x:
                trozo[x] = x = trozo[trozo[x]]
            return x

        for a, b in tramos:
            trozo[raiz(a)] = raiz(b)
        empiezan = Counter(raiz(s) for s in (Counter(a for a, _ in tramos) - Counter(b for _, b in tramos)).elements())
        return max(0, sum(max(1, empiezan[r]) for r in {raiz(a) for a, _ in tramos}) - 1)

    return min(mal(movs), mal(movs[::-1])) if any(s is None for _, s in movs) else mal(movs)


def _iban_de(filas: list[tuple]) -> str:
    """El IBAN de una columna en la que todas las filas llevan el mismo: es el de la cuenta. El de la otra parte cambia."""
    for i in range(max((len(f) for f in filas), default=0)):
        col = {re.sub(r"\s", "", str(v)).upper() for v in _columna(filas, i)}
        if len(col) == 1 and len(filas) >= 2 and len(_columna(filas, i)) == len(filas) and re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{10,30}", v := col.pop()):
            return f"****{v[-4:]}"
    return ""


def cuenta_del_fichero(antes: list[tuple], filas: list[tuple], tarjeta: bool) -> str:
    """La que dice el propio extracto, o «»."""
    if tarjeta:
        c = extract_card_account(antes)
        return "" if c == "tarjeta" else c
    if any(isinstance(c, str) and IBAN_RE.search(c.upper()) for f in antes for c in f) and (c := extract_account(antes)) != "principal":
        return c
    return _iban_de(filas)


def _movimientos(filas: list[tuple], desde: int) -> list[tuple]:
    return [f for f in filas[desde:] if _recorta(f)]


def _moneda_por_filas(filas: list[tuple], i: int, elegida: str) -> str | None:
    """La de la columna «moneda», si es una sola, o la elegida, si está entre ellas."""
    cuantas = Counter(moneda_escrita(str(v)) or normalize_name(v).upper()[:3] for f in filas if _es_movimiento(f) for v in _columna([f], i))
    conocidas = [m for m, _ in cuantas.most_common() if m in MONEDAS]
    for m in cuantas if not conocidas else ():
        codigo_de(m)
    if cuantas.keys() <= MONEDAS.keys() | AMBIGUOS.keys():
        try:
            return una_moneda(set(cuantas))
        except ParseError:
            if not conocidas:  # «$» y «¥»: ni la persona puede decir a la vez cuáles son
                raise
    if elegida not in conocidas:
        raise Mezcla(conocidas)
    return elegida


def propone(filas: list[tuple], moneda: str = "") -> tuple[Perfil, list[str]]:
    """(perfil, qué no está claro: «fecha», «decimal», «signo»). ParseError si no hay por dónde cogerlo."""
    inicio, cab = busca_cabecera(filas)
    cabecera = _recorta(filas[cab]) if cab is not None else []
    muestra = [f for f in _movimientos(filas, inicio) if _es_movimiento(f)][:MUESTRA]  # sin títulos ni totales
    columnas = _por_nombre(cabecera, muestra)
    ancho = max(len(f) for f in muestra)
    _por_contenido(columnas, muestra, ancho)
    _sentido(columnas, muestra, ancho)
    dudas = []
    todas = _movimientos(filas, inicio)
    orden, seguro = orden_de_fechas([v for v in _columna(todas, columnas["fecha"]) if es_fecha(v)]) if "fecha" in columnas else ("dmy", True)
    if not seguro:
        dudas.append("fecha")
    dec, seguro = decimal_de([v for c in ("importe", "cargo", "abono", "saldo", "comision") if c in columnas
                              for v in _columna(todas, columnas[c]) if es_importe(v)])
    if not seguro:
        dudas.append("decimal")
    perfil = Perfil(cabecera=firma(cabecera), columnas=columnas, fecha=orden, decimal=dec, moneda=moneda)
    if not {"fecha"} <= columnas.keys() or not columnas.keys() & {"importe", "cargo"}:
        return perfil, dudas
    if "saldo" in columnas:
        try:
            leido = aplica(filas, perfil, "x")
            malo = comprueba(leido.movs)["descuadres"]
            if not malo and getattr(filas, "tarjeta", False) and "importe" in columnas and "sentido" not in columnas and fmean(m["amount"] < 0 for m in leido.movs) < 0.5:
                de_tarjeta = perfil.model_copy(update={"tarjeta": True, "invertir": True})  # su saldo es lo que se debe: comprar lo sube
                if not comprueba(aplica(filas, de_tarjeta, "x").movs)["descuadres"]:
                    return de_tarjeta, dudas
            otros = [perfil.model_copy(update={"invertir": True})] if "sentido" not in columnas else []
            if "comision" in columnas:  # hay bancos que ya la llevan descontada en el importe
                otros.append(perfil.model_copy(update={"columnas": {k: i for k, i in columnas.items() if k != "comision"}}))
            for otro in otros if malo else []:
                if comprueba(aplica(filas, otro, "x").movs)["descuadres"] < (1 if "cargo" in columnas else malo / 2):  # con su columna cada uno, darles la vuelta solo si lo cuadra todo
                    perfil = otro
                    break
        except ParseError:
            pass  # lo dirá la vista previa, con su fila
    elif columnas.keys() & {"importe"} and "sentido" not in columnas:
        try:
            leido = aplica(filas, perfil, "x")
            gastos = fmean(m["amount"] < 0 for m in leido.movs)
            # en una tarjeta las compras suben lo que se debe, y suelen ir sin signo
            otros = [{"tarjeta": True, "invertir": True}] if gastos < 0.5 and getattr(filas, "tarjeta", False) else []
            if leido.extremos and comprueba_pdf(leido)["descuadres"]:
                # con los saldos de un PDF: si va del final al inicial, o todo son gastos sin signo o es lo que se debe en una tarjeta
                otros.append({"tarjeta": True} if gastos else {"invertir": True})
            for otro in otros:
                if not comprueba_pdf(aplica(filas, perfil.model_copy(update=otro), "x"))["descuadres"]:
                    return perfil.model_copy(update=otro), dudas
            if gastos < 0.5:
                dudas.append("signo")  # en una cuenta hay más gastos que ingresos, y no hay saldo con que comprobarlo
        except ParseError:
            pass
    return perfil, dudas


def localiza(filas: list[tuple], perfil: Perfil) -> int:
    """Índice de la primera fila de movimientos, o ParseError si la cabecera no es la del perfil."""
    if not perfil.cabecera:
        return busca_cabecera(filas)[0]
    for i, f in enumerate(filas[:MAX_CABECERA]):
        if firma(f) == perfil.cabecera:
            return i + 1
    raise ParseError(_("la cabecera no es la de este banco"))


def aplica(filas: list[tuple], perfil: Perfil, cuenta: str = "", hoja: str = "") -> InspectResult:
    """Lee los movimientos. `cuenta` manda sobre la del perfil y esta, sobre la del fichero."""
    inicio, col = localiza(filas, perfil), perfil.columnas
    if "fecha" not in col or not ("importe" in col or {"cargo", "abono"} <= col.keys()) or not col.keys() & {"concepto", "nombre", "tipo"}:
        raise ParseError(_("falta decir cuál es la columna de la fecha, la del importe o la del concepto"))
    antes, cuerpo = filas[:inicio], _movimientos(filas, inicio)
    titulos = filas[inicio - 1] if perfil.cabecera else ()

    def celda(f: tuple, objetivo: str):
        i = col.get(objetivo)
        return None if i is None or i >= len(f) or vacia(f[i]) else f[i]

    def descartada(f: tuple) -> bool:
        return (e := celda(f, "estado")) is not None and bool(_DESCARTA.search(normalize_name(e).upper()))

    def es_otra_cosa(f: tuple) -> bool:
        return any(_NO_ES_MOVIMIENTO.fullmatch(normalize_name(v).upper()) for c in ("concepto", "nombre", "tipo") if (v := celda(f, c)) is not None)

    en_titulo = {c: moneda_escrita(titulos[i], titulo=True) for c, i in col.items() if c in _DINERO and i < len(titulos)}
    monedas, una = set(en_titulo.values()), None
    if "moneda" in col and not any(en_titulo.get(c) for c in ("importe", "cargo", "abono")):  # si el título del importe ya la dice, esa columna es la de la compra
        monedas.add(una := _moneda_por_filas([f for f in cuerpo if not descartada(f) and not es_otra_cosa(f)], col["moneda"], perfil.moneda))
    cuenta = cuenta or perfil.cuenta or cuenta_del_fichero(antes, cuerpo, perfil.tarjeta)
    if not cuenta:
        raise ParseError(_("no dice de qué cuenta es"))

    cargos = [v for f in cuerpo if (v := celda(f, "cargo")) is not None and es_importe(v)]
    # hay bancos que ya escriben los cargos en negativo
    resta = -1 if any(lee_importe(v, perfil.decimal) > 0 for v in cargos) else 1
    movs, incompletas, descartadas, otra_moneda = [], 0, 0, 0

    def sigue(desde: int) -> list:
        """El resto del concepto, si el banco lo parte en varias líneas: filas en las que no hay nada más."""
        i, texto = col.get("concepto"), []
        for f in filas[desde:]:
            if i is None or i >= len(f) or [k for k, c in enumerate(f) if not vacia(c)] != [i]:
                break
            texto.append(str(f[i]))
        return texto

    supuesto = getattr(filas, "anio", 0)

    def dia_iso(v: object) -> str:
        """La fecha, en el año que haya dicho la persona si el PDF no lo pone."""
        d = lee_fecha(v, perfil.fecha)
        return lee_fecha(f"{int(d[:4]) + perfil.anio - supuesto:04}{d[4:]}", "ymd") if supuesto and perfil.anio else d

    for n, f in enumerate(filas[inicio:], start=inicio + 1):
        if not _recorta(f):
            continue
        if descartada(f):
            descartadas += 1
            continue
        if es_otra_cosa(f):
            continue
        if una and (m := celda(f, "moneda")) is not None and _es_movimiento(f) and (m := moneda_escrita(str(m))) != una and una not in AMBIGUOS.get(m, ()):
            otra_moneda += 1
            continue
        dia = celda(f, "fecha")
        partes = [celda(f, c) for c in (("importe",) if "importe" in col else ("cargo", "abono"))]
        if dia is None or not re.search(r"\d", str(dia)) or all(p is None for p in partes):
            # títulos y totales. Con solo una de las dos cosas podría ser un movimiento: se cuenta y se avisa
            incompletas += (dia is None or not re.search(r"\d", str(dia))) != all(p is None for p in partes)
            continue
        try:
            monedas |= {moneda_escrita(celda(f, c)) for c in _DINERO}
            fecha = dia_iso(dia)
            if "importe" in col:
                importe = lee_importe(partes[0], perfil.decimal)
                if s := celda(f, "sentido"):
                    s = normalize_name(s).upper()
                    if s not in RESTA | SUMA:
                        raise ParseError(_("no entiendo si suma o resta"))
                    importe = -abs(importe) if s in RESTA else abs(importe)
            else:
                cargo, abono = (lee_importe(p, perfil.decimal) if p is not None else 0.0 for p in partes)
                importe = abono + resta * cargo
            if perfil.invertir:
                importe = -importe
            if (c := celda(f, "comision")) is not None:
                importe -= abs(lee_importe(c, perfil.decimal))
            v, s = celda(f, "fecha_valor"), celda(f, "saldo")
            nota = " ".join([str(celda(f, "concepto") or ""), *sigue(n)])
            movs.append({
                "date": fecha, "value_date": dia_iso(v) if v is not None and es_fecha(v) else None,
                "concept": forma_interna(nota, celda(f, "nombre"), celda(f, "tipo"), importe, tarjeta=perfil.tarjeta) or "SIN CONCEPTO",
                "escrito": " ".join(f"{celda(f, 'nombre') or ''} {nota}".split()),  # como lo pone el banco, para compararlo al revisar
                "amount": round(importe, 2), "balance": None if s is None else lee_importe(s, perfil.decimal), "account": cuenta})
        except ParseError as e:
            raise ParseError(_("{motivo} (fila {n})", motivo=e, n=n)) from None
    if not movs:
        raise ParseError(_("no trae ningún movimiento"))
    try:
        extremos = [tuple(lee_importe(x, perfil.decimal) if x else None for x in par) for par in getattr(filas, "extremos", ())]
    except ParseError:
        extremos = []  # sin ellos no se da por comprobado
    if perfil.tarjeta:  # lo que se debe: comprar lo sube
        pares = [(m["amount"], m["balance"]) for m in movs]
        if descuadres(pares) and not descuadres([(i, None if s is None else -s) for i, s in pares]):
            for m in movs:
                m["balance"] = None if m["balance"] is None else -m["balance"]
        extremos += [tuple(None if x is None else -x for x in par) for par in extremos]
    return InspectResult(sheet_name=hoja, header_row=inicio, bank=perfil.banco or "otro banco", account_found=not perfil.cuenta,
                         mapping={k: (perfil.cabecera[i] if i < len(perfil.cabecera) else f"columna {i + 1}") for k, i in col.items()},
                         incompletas=incompletas, descartadas=descartadas, otra_moneda=otra_moneda, fuera=getattr(filas, "fuera", 0), dudosas=getattr(filas, "dudosas", 0), es_tarjeta=getattr(filas, "tarjeta", False) and not perfil.tarjeta, falta_anio=bool(supuesto and not perfil.anio), quiza_tarjeta=getattr(filas, "quiza_tarjeta", False) and not perfil.tarjeta, extremos=extremos, moneda=una_moneda(monedas, perfil.moneda), moneda_escrita=una_moneda(monedas), movs=movs)


def comprueba(movs: list[dict]) -> dict:
    """Lo que se puede asegurar de lo leído: cuántos, de cuándo, cuánto entra y sale y si los saldos encadenan."""
    cuentas: dict[str, list[dict]] = {}
    for m in movs:
        cuentas.setdefault(m["account"], []).append(m)
    return {
        "n": len(movs), "desde": min(m["date"] for m in movs), "hasta": max(m["date"] for m in movs),
        "ingresos": round(sum(m["amount"] for m in movs if m["amount"] > 0), 2),
        "gastos": round(-sum(m["amount"] for m in movs if m["amount"] < 0), 2),
        "con_saldo": sum(m["balance"] is not None for m in movs),
        "descuadres": sum(min(descuadres([(m["amount"], m["balance"]) for m in d]) for d in (g, sorted(g, key=lambda m: m["date"])))
                          for g in cuentas.values()),
    }


def comprueba_pdf(leido: InspectResult) -> dict:
    """`comprueba` más lo que hace falta en un PDF, donde una línea se puede perder o leer mal sin que nadie lo note.

    El camino de los saldos tiene que empezar por el primer día y acabar en el último, y si el extracto da su saldo inicial o el final, ir de uno
    a otro. `sin_comprobar`: movimientos que ningún saldo respalda. `seguro`: todo comprobado y nada apartado."""
    r = comprueba(leido.movs)
    # de más antiguo a más nuevo, salvo que los saldos ya casen tal como está escrito
    casan = all(b["balance"] is not None and a["balance"] is not None and round((a["balance"] + b["amount"] - b["balance"]) * 100) == 0
                for a, b in zip(leido.movs, leido.movs[1:], strict=False))
    movs = leido.movs if casan or leido.movs[0]["date"] <= leido.movs[-1]["date"] else leido.movs[::-1]
    tramos, suma, cuantos = [], 0, 0  # (de qué saldo sale, a cuál llega, cuántos movimientos, día en que empieza, día en que acaba)
    for m in movs:
        suma += round(m["amount"] * 100)
        cuantos += 1
        if m["balance"] is not None:
            fin = round(m["balance"] * 100)
            tramos.append((fin - suma, fin, cuantos, movs[sum(t[2] for t in tramos)]["date"], m["date"]))
            suma, cuantos = 0, 0
    total = sum(round(m["amount"] * 100) for m in movs)
    abren, cierran = ({None if x is None else round(x * 100) for x in lado} - {None} for lado in zip(*leido.extremos, strict=True)) if leido.extremos else (set(), set())
    if abren and cierran:
        cuadra = any(a + total in cierran for a in abren)
    elif tramos and (abren or cierran):
        cuadra = tramos[0][0] in abren or tramos[-1][1] in cierran
    else:
        cuadra = None  # no hay con qué
    if tramos and not r["descuadres"] and any(a[1] != b[0] for a, b in zip(tramos, tramos[1:], strict=False)):  # cada banco ordena el día a su manera
        salidas = Counter(t[0] for t in tramos) - Counter(t[1] for t in tramos)
        dias = [d for t in tramos for d in t[3:]]
        r["descuadres"] = int(bool(salidas) and not any(t[0] in salidas and t[3] == min(dias) for t in tramos))
    if cuadra is False:
        r["descuadres"] += 1 if tramos else 2
    if cuadra is not None and not tramos:
        r["con_saldo"] = 2  # el inicial y el final
    sin = 0 if cuadra and abren and cierran else cuantos + (tramos[0][2] - 1 if tramos and not (cuadra and abren) else 0)
    # con solo el inicial y el final, lo que se debe en una tarjeta cuadra igual que lo que hay en una cuenta: que lo diga una persona
    gastos = sum(m["amount"] < 0 for m in movs) * 2
    pocos_gastos = gastos < len(movs)
    al_reves = "importe" in leido.mapping and (leido.es_tarjeta or leido.quiza_tarjeta and (gastos <= len(movs) or not tramos) or not tramos and r["ingresos"] and pocos_gastos)
    return r | {"sin_comprobar": sin, "al_reves": bool(al_reves), "seguro": r["con_saldo"] > 1 and not (r["descuadres"] or sin or al_reves or leido.incompletas or leido.fuera or leido.dudosas or leido.falta_anio)}


# ---------- lo aprendido ----------

def guarda(conn: sqlite3.Connection, sha256: str, perfil: Perfil, cuenta: str) -> None:
    """Con qué se leyó este fichero, para que releerlo dé siempre lo mismo, y cómo escribe el banco, para reconocer el siguiente.
    Sin cabecera no hay con qué reconocerlo: solo se guarda lo primero."""
    conn.execute("INSERT OR REPLACE INTO import_profiles (sha256, profile) VALUES (?, ?)",
                 (sha256, perfil.model_copy(update={"cuenta": cuenta}).model_dump_json()))
    if perfil.cabecera:
        conn.execute("INSERT OR REPLACE INTO bank_profiles (header, profile) VALUES (?, ?)",
                     (json.dumps(perfil.cabecera, ensure_ascii=False), perfil.model_copy(update={"anio": None}).model_dump_json()))
    conn.commit()


def del_fichero(conn: sqlite3.Connection, sha256: str) -> Perfil | None:
    r = conn.execute("SELECT profile FROM import_profiles WHERE sha256 = ?", (sha256,)).fetchone()
    return Perfil.model_validate_json(r[0]) if r else None


def conocido(conn: sqlite3.Connection, filas: list[tuple]) -> Perfil | None:
    """El perfil guardado cuya cabecera, idéntica, está en estas filas."""
    guardados = {tuple(json.loads(h)): p for h, p in conn.execute("SELECT header, profile FROM bank_profiles")}
    for f in filas[:MAX_CABECERA] if guardados else []:
        if p := guardados.get(tuple(firma(f))):
            return Perfil.model_validate_json(p)
    return None


def compartible(perfil: Perfil) -> str:
    """El perfil en YAML para enseñárselo a otros: sin la cuenta y con cualquier número largo de la cabecera tapado."""
    d = perfil.model_dump(exclude={"cuenta", "anio"})
    d["cabecera"] = [re.sub(r"\d{3,}", "…", c) for c in d["cabecera"]]
    return yaml.safe_dump(d, allow_unicode=True, sort_keys=False)
