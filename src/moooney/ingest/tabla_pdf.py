"""De un extracto en PDF, sea del banco que sea, a las mismas filas que daría su Excel. Sin plantillas por banco.

Un PDF no tiene celdas, solo palabras con su sitio (letras_pdf.py). La tabla sale de los nombres de columna que ya se conocen (columnas.py)
y de dónde caen fechas e importes; sin nombres, solo de lo segundo. Lo demás (signo, decimales, moneda, revisión) es el camino
de siempre, perfil.py. Los saldos inicial y final del extracto van aparte, en `Filas.extremos`: con ellos o con los de cada fila se
comprueba que no falta ni sobra nada, y lo que no se puede comprobar no entra sin que lo mire una persona.
"""

import re
from collections import Counter
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from itertools import combinations, islice, pairwise, product
from statistics import median
from typing import NamedTuple

from moooney.idioma import _
from moooney.ingest.columnas import ALIAS, TODOS
from moooney.ingest.letras_pdf import Linea, Palabra, lineas_pdf, pies
from moooney.ingest.parse_santander import IBAN_RE, ParseError, _iban_valido, normalize_name
from moooney.ingest.perfil import _titulo
from moooney.ingest.valores import (
    CODIGOS,
    _mes,
    decimal_de,
    es_fecha,
    lee_fecha,
    lee_importe,
    moneda_escrita,
)


class Filas(list):
    """Las filas de `lee_tabla` y lo que un PDF dice fuera de la tabla."""

    extremos: list[tuple[str, str]] = []  # (saldo inicial, saldo final) que pone el extracto, como los escribe; «» el que no pone
    fuera: int = 0  # movimientos de otras tablas del documento, con otras columnas, que no se cargan
    anio: int = 0  # el año supuesto para el último movimiento, si el PDF no lo dice en ningún sitio
    tarjeta: bool = False  # el documento dice cuánto hay que pagar como mínimo: sus importes son lo que se debe
    quiza_tarjeta: bool = False  # solo habla de tarjetas o de crédito, y puede ser un anuncio
    dudosas: int = 0  # movimientos con la fecha de otra línea y con otra posible, o que se han quedado sin ella


# ---------- importes y fechas dentro de una línea ----------

_MON = rf"(?:[€£$¥₽₺₴₹₩₪₱₦₫฿₲]|(?:R|US|MX|CA?|AU?|NZ|HK|S)\$|(?:{CODIGOS}|EUROS?|Kč|zł|Ft|kr\.?|лв\.?|руб\.?))"
_MARCA = r"(?:CR|DR|DB|[DHCS]|[-+\u2212\u2013])"
_CIFRA = r"(?:\d{1,3}(?:[.,'’]\d{3})+(?![.,]?\d)|(?:\d{1,3}(?:[ .,'’]\d{3})+|\d{1,2}(?:,\d{2})+,\d{3}|\d{1,12})?[.,]\d{2})"
_ENTERO = r"(?:\d{1,3}(?:[ .,'’]\d{3})+|\d{1,9})"
_IMPORTE, _IMPORTE_ENTERO = (re.compile(rf"(?i)[-+\u2212\u2013(]?\s?(?:{_MON}\s?)?[-+\u2212\u2013(]?\s?{c}\s?\)?\s?(?:{_MON}\s?)?(?:{_MARCA}\.?)?(?:\s?{_MON})?")
                             for c in (_CIFRA, _ENTERO))
# dentro de una columna de importes, también «445», «90,350» o «5.5»
_FLOJO = re.compile(rf"(?i)[-+\u2212\u2013(]?\s?(?:{_MON}\s?)?(?:{_ENTERO}|\d*[.,]\d)\s?\)?\s?(?:{_MON}\s?)?(?:{_MARCA}\.?)?")
_CORTA = re.compile(r"(\d{1,2})[./\- ](\d{1,2})\.?")
_CORTA_MES = re.compile(r"(\d{1,2})(?:st|nd|rd|th|\.)?[ ./\-]?(?:de )?([^\W\d]{3,10})\.?")
_CORTA_MES_DELANTE = re.compile(r"([^\W\d]{3,10})\.?(?: ?[-–] ?| )(\d{1,2})(?:st|nd|rd|th)?")
_ENTERA = re.compile(r"\d{4}[./\- ]\d{1,2}[./\- ]\d{1,2}\.?|\d{1,2}[./\- ]\d{1,2}[./\- ](?:\d{4}|\d{2})\.?|\d{8}|[^\W\d]{3,10}\.? \d{1,2},? \d{4}|"
                     r"\d{1,2}(?:st|nd|rd|th|\.)?[ ./\-]?(?:de )?[^\W\d]{3,10}\.?,?[ ./\-]?(?:de )?(?:\d{4}|\d{2})")
_ANIO = re.compile(r"(?:19|20)\d\d")


def _mes_o_nada(s: str) -> int:
    try:
        return _mes(s)
    except ParseError:
        return 0


def _dia_sin_anio(s: str) -> tuple[str, str] | None:
    """(«12/03», «») o («3 Jan», «con mes»), listo para ponerle el año detrás. None si no es una fecha sin año."""
    if m := _CORTA.fullmatch(s):
        a, b = int(m[1]), int(m[2])
        return (f"{m[1]}/{m[2]}/", "") if 1 <= min(a, b) <= 12 and max(a, b) <= 31 else None
    if (m := _CORTA_MES.fullmatch(s)) and _mes_o_nada(m[2]) and 1 <= int(m[1]) <= 31:
        return f"{m[1]} {m[2]} ", "con mes"
    if (m := _CORTA_MES_DELANTE.fullmatch(s)) and _mes_o_nada(m[1]) and 1 <= int(m[2]) <= 31:
        return f"{m[2]} {m[1]} ", "con mes"
    return None


class Trozo(NamedTuple):
    """Unas palabras seguidas que son una sola cosa: un importe, una fecha, un título."""
    x0: float
    x1: float
    desde: int  # palabras de la línea
    hasta: int
    texto: str


def _trozo(ps: list[Palabra], i: int, j: int) -> Trozo:
    return Trozo(ps[i].x0, ps[j - 1].x1, i, j, " ".join(p.texto for p in ps[i:j]))


def _seguidas(ps: list[Palabra], i: int, cuantas: int, hueco: float) -> Iterable[int]:
    """Hasta qué palabra llega cada tramo que empieza en `i`, del más largo al más corto, sin saltarse un hueco de columna."""
    j = i + 1
    while j < len(ps) and j - i < cuantas and ps[j].x0 - ps[j - 1].x1 <= hueco * ps[j].alto:
        j += 1
    return range(j, i, -1)


def _importes(ps: list[Palabra], entero: bool = False) -> list[Trozo]:
    patron, out, i = _IMPORTE_ENTERO if entero else _IMPORTE, [], 0
    while i < len(ps):
        for j in _seguidas(ps, i, 6, 1.2):
            t = _trozo(ps, i, j)
            # los miles separados por un espacio van muy juntos, un carácter como mucho: «REF 12 345,00» son dos cosas
            if patron.fullmatch(t.texto) and all(ps[k + 1].x0 - ps[k].x1 < 0.62 * ps[k].alto for k in range(i, j - 1)
                                                 if ps[k].texto[-1].isdigit() and ps[k + 1].texto[0].isdigit()):
                out.append(t)
                i = j - 1
                break
        i += 1
    return out


def _fechas(ps: list[Palabra]) -> list[Trozo]:
    out, i = [], 0
    while i < len(ps):
        for j in _seguidas(ps, i, 5, 1.0):
            t = _trozo(ps, i, j)
            if re.search(r"\d", t.texto) and (_dia_sin_anio(t.texto) or _ENTERA.fullmatch(t.texto) and es_fecha(t.texto)):
                out.append(t)
                i = j - 1
                break
        i += 1
    return out


# ---------- la cabecera ----------

_DE_FECHA = {*ALIAS["fecha"], *ALIAS["fecha_valor"], "valor", "value"}
_DE_DINERO = {a for c in ("importe", "cargo", "abono", "saldo", "comision") for a in ALIAS[c]}
_MOVIDO = {a for c in ("importe", "cargo", "abono") for a in ALIAS[c]}
_PALABRAS_FECHA = {p for a in ALIAS["fecha"] for p in a.split()}
_PALABRAS_DINERO = {p for a in _MOVIDO for p in a.split()}


@dataclass
class Celda:
    x0: float
    x1: float
    texto: str
    nombre: str = ""  # el alias conocido, o «»


@dataclass
class Seccion:
    """Una cabecera y las líneas que lleva debajo, hasta la siguiente."""
    celdas: list[Celda]
    lineas: list[Linea] = field(default_factory=list)
    titulo: str = ""  # la línea de encima: «Deposits», «Checks paid (continued)»
    antes: list[Linea] = field(default_factory=list)  # lo que hay entre la tabla anterior y esta cabecera
    corre: float = 0.0  # cuánto se ha movido respecto a la primera

    @property
    def firma(self) -> tuple[str, ...]:
        return tuple(normalize_name(c.texto) for c in self.celdas)


def _nombres(ps: list[Palabra]) -> list[Celda]:
    """Los títulos de una línea: el nombre conocido más largo y, lo que no se conoce, por los huecos."""
    out: list[Celda] = []
    i = 0
    while i < len(ps):
        for j in _seguidas(ps, i, 5, 1.2):
            t = _trozo(ps, i, j)
            if (n := _titulo(t.texto)) in TODOS:
                a = out[-1] if out else None
                if a and t.x0 - a.x1 < 0.7 * ps[i].alto and a.nombre in ALIAS["importe"] and n in _MOVIDO:
                    a.x1, a.texto, a.nombre = t.x1, t.texto, n  # «Betrag Soll»: manda la palabra que dice si entra o sale
                    break
                if a and not a.nombre and ps[i - 1].texto == "/" and t.x0 - ps[i - 1].x1 < 0.7 * ps[i].alto:
                    a.x1, a.texto, a.nombre = t.x1, f"{n} ({a.texto})", n  # «Establecimiento / Concepto»: una sola columna
                    break
                out.append(Celda(t.x0, t.x1, t.texto, n))
                break
        else:
            j = i + 1
            p, a = ps[i], out[-1] if out else None
            if not re.search(r"\w|[€£$]", p.texto):
                pass
            elif a and p.x0 - a.x1 < 0.7 * p.alto:
                a.x1 = p.x1
                if not a.nombre:
                    a.texto += " " + p.texto
                elif m := moneda_escrita(p.texto.strip("()"), titulo=True):  # «Betrag in EUR»
                    a.texto = f"{a.texto} ({m})"
            else:
                out.append(Celda(p.x0, p.x1, p.texto))
        i = j
    return out


def _cabecera(ventana: list[Linea]) -> tuple[int, list[Celda]]:
    """(cuántos títulos conocidos, celdas) si esas líneas son la cabecera de una tabla de movimientos; (0, []) si no."""
    if len(ventana) == 1:
        celdas = _nombres(ventana[0].palabras)
    else:
        grupos: list[list[Palabra]] = []  # las palabras de cada columna, de arriba abajo
        for ln in ventana:
            juntas: list[list[Palabra]] = []
            for p in ln.palabras:
                if juntas and p.x0 - juntas[-1][-1].x1 < 0.7 * p.alto:
                    juntas[-1].append(p)
                else:
                    juntas.append([p])
            for s in juntas:
                if len(grupos) > 60:  # ninguna cabecera, y compararlos todos con todos no acabaría nunca
                    return 0, []
                encima = [g for g in grupos if min(p.x0 for p in g) < s[-1].x1 and s[0].x0 < max(p.x1 for p in g)]
                if encima:
                    encima[0] += [p for g in encima[1:] for p in g] + s
                    grupos = [g for g in grupos if not any(g is e for e in encima[1:])]
                else:
                    grupos.append(s)
        celdas = []
        for g in sorted(grupos, key=lambda g: min(p.x0 for p in g)):
            texto = " ".join(p.texto for p in g)
            if (n := _titulo(texto)) not in TODOS:  # «Fecha» encima de «Date»: vale el primero que se conozca
                n = next((t for p in range(len(g)) for q in range(min(len(g), p + 5), p, -1) if (t := _titulo(" ".join(w.texto for w in g[p:q]))) in TODOS), "")
                texto = f"{n} ({texto})" if n else texto
            celdas.append(Celda(min(p.x0 for p in g), max(p.x1 for p in g), texto, n))
    conocidas = [c.nombre for c in celdas if c.nombre]
    palabras = sum(len(ln.palabras) for ln in ventana)
    if not any(c in ALIAS["fecha"] for c in conocidas) or not any(c in _MOVIDO for c in conocidas):
        return 0, []
    if len(celdas) > 25 or sum(c.nombre in _DE_DINERO for c in celdas) > 8:  # ningún extracto; y casar títulos con importes no acabaría nunca
        return 0, []
    # una frase que habla de «la fecha y el importe» no es una cabecera
    if sum(len(c.texto.split()) for c in celdas if c.nombre) < 0.5 * palabras:
        return 0, []
    return len(set(conocidas)), celdas


_CADA_DIA = re.compile(r"\b(?:daily|diarios?|diaria|journaliers?|quotidiens?|taglich\w*|tages\w*|giornalier[oi]|dagelijks\w*|dzienn\w*|ledger)\b")


def _de_saldos(cabecera: list[Linea], titulo: str = "") -> bool:
    """«Fecha Saldo Fecha Saldo», o «Fecha Importe» bajo «Daily ending balance»: una tabla de saldos diarios. Lo que va debajo no son movimientos."""
    if _CADA_DIA.search(titulo) and re.search(rf"\b{_N_SALDO}s?\b|salden", titulo):
        return True
    nombres = [c.nombre for c in _nombres(cabecera[0].palabras)]
    return len(nombres) > 1 and all(n in ALIAS["fecha"] or n in ALIAS["saldo"] and n not in _MOVIDO for n in nombres) and any(n in ALIAS["saldo"] for n in nombres)


def _secciones(lineas: list[Linea]) -> tuple[list[Linea], list[Seccion]]:
    """(lo que va antes de la primera cabecera, las tablas)."""
    posibles = []
    for i, _ln in enumerate(lineas):
        for n in (1, 2, 3):
            v = lineas[i:i + n]
            if len(v) < n or v[0].pagina != v[-1].pagina or any(b.y - a.y > 2.2 * max(a.alto, b.alto) for a, b in pairwise(v)) or _importes(v[-1].palabras):
                break
            palabras = {normalize_name(p.texto).strip("()/*") for ln in v for p in ln.palabras}
            if palabras & _PALABRAS_FECHA and palabras & _PALABRAS_DINERO and (nota := _cabecera(v))[0]:
                posibles.append((-nota[0], n, i, nota[1]))
    inicio: dict[int, tuple[int, list[Celda]]] = {}
    tomadas: set[int] = set()
    for _nota, n, i, celdas in sorted(posibles, key=lambda p: p[:3]):
        if not tomadas & set(range(i, i + n)):
            tomadas |= set(range(i, i + n))
            inicio[i] = n, celdas
    antes: list[Linea] = []
    secciones: list[Seccion] = []
    diarios: set[tuple[str, ...]] = set()
    i = 0
    while i < len(lineas):
        if i in inicio:
            n, celdas = inicio[i]
            titulo = re.sub(r"\W*\b(continued|cont|suite|fortsetzung|continuacion|segue)\b\W*", "", normalize_name(lineas[i - 1].texto)) if i else ""
            if len({c.nombre for c in celdas if c.nombre}) == 2 and _de_saldos(lineas[i:i + 1], titulo):
                diarios.add(tuple(c.nombre for c in celdas))
                celdas = []
            elif tuple(c.nombre for c in celdas) in diarios and secciones and not secciones[-1].celdas:
                celdas = []  # la misma tabla, en la página siguiente
            secciones.append(Seccion(celdas, titulo=titulo))
            i += n
            continue
        if secciones and _de_saldos(lineas[i:i + 1]):
            secciones.append(Seccion([]))
        (secciones[-1].lineas if secciones else antes).append(lineas[i])
        i += 1
    return antes, secciones


# ---------- las columnas ----------

@dataclass
class Tabla:
    celdas: list[Celda]
    dinero: list[tuple[float, float, int]]  # por dónde caen los importes de cada columna: x0, x1 y su celda
    fechas: list[int]
    textos: list[int]
    entero: bool = False
    borde: float | None = None  # dónde empieza el concepto
    sitio: dict[int, tuple[float, float]] = field(default_factory=dict)  # por dónde caen las fechas de cada columna

    def fechas_en(self, ln: Linea, corre: float) -> list[tuple[float, float, int, Trozo]]:
        """Las fechas de la línea con la columna que tienen más cerca, empezando por la que esté bajo su título: puede haber otra en el concepto."""
        ts = _fechas([p._replace(x0=p.x0 - corre, x1=p.x1 - corre) for p in ln.palabras]) if self.fechas else []
        return sorted((*min((_lejos(t, c), abs(t.x0 - c.x0), k) for k, c in enumerate(self.celdas)), t) for t in ts)

    def reparte(self, ln: Linea, s: Seccion) -> tuple[dict[int, str], float | None]:
        """Cada palabra de la línea, a su columna. Y dónde empieza su texto."""
        corre = s.corre
        izquierda = [(s.celdas[k].x0 - corre if k < len(s.celdas) else self.celdas[k].x0, k) for k in self.textos]  # hay PDF que cambian el ancho de las columnas en cada página
        ps = [p._replace(x0=p.x0 - corre, x1=p.x1 - corre) for p in ln.palabras]
        usadas: set[int] = set()
        out: dict[int, str] = {}
        for t in _importes(ps, self.entero):
            for x0, x1, k in self.dinero:
                if t.x0 < x1 and x0 < t.x1 and k not in out:
                    out[k] = t.texto
                    usadas |= set(range(t.desde, t.hasta))
                    break
        for i, p in enumerate(ps):  # lo que cae en una columna de importes, aunque no lleve céntimos
            k = next((k for x0, x1, k in self.dinero if p.x0 < x1 and x0 < p.x1), None)
            if k is not None and k not in out and i not in usadas:
                t = next((t for j in _seguidas(ps, i, 3, 1.2) if _FLOJO.fullmatch((t := _trozo(ps, i, j)).texto)), None)
                x0, x1 = next((a, b) for a, b, c in self.dinero if c == k)
                if t and min(abs(t.x0 - x0), abs(t.x1 - x1)) < p.alto and (not i or p.x0 - ps[i - 1].x1 > p.alto):
                    out[k] = t.texto
                    usadas |= set(range(t.desde, t.hasta))
        for _l, _d, k, t in self.fechas_en(ln, corre):
            if usadas & set(range(t.desde, t.hasta)):
                continue
            x0, x1 = self.sitio.get(k, (t.x0, t.x1))
            if k in self.fechas and k not in out and t.x0 <= x1 and x0 <= t.x1:
                out[k] = t.texto
                usadas |= set(range(t.desde, t.hasta))
        for i, p in enumerate(ps):  # el año, partido en la línea de debajo de su fecha
            if _ANIO.fullmatch(p.texto) and (k := next((k for k in self.fechas if k not in out and abs(p.x0 - self.celdas[k].x0) < p.alto), None)) is not None:
                out[k] = p.texto
                usadas.add(i)
        libres = [p for i, p in enumerate(ps) if i not in usadas]
        partes: dict[int, list[str]] = {}
        for p in libres:
            k = max(((x, k) for x, k in izquierda if x <= p.x0 + p.alto), default=(0, self.textos[0]))[1]
            partes.setdefault(k, []).append(p.texto)
        return out | {k: " ".join(v) for k, v in partes.items()}, libres[0].x0 if libres else None


def _lejos(t: Trozo, c: Celda) -> float:
    return max(0.0, c.x0 - t.x1, t.x0 - c.x1)


def _pilas(trozos: list[Trozo]) -> list[list[Trozo]]:
    """Los importes de una misma columna se pisan unos a otros en horizontal; los de columnas distintas, no."""
    out: list[list[Trozo]] = []
    tope = 0.0
    for t in sorted(trozos):
        if out and t.x0 < tope:
            out[-1].append(t)
            tope = max(tope, t.x1)
        else:
            out.append([t])
            tope = t.x1
    return out


def _sueltos(ps: list[Palabra], entero: bool) -> list[Trozo]:
    """Los importes de la línea que no van metidos dentro de una frase («100,00 USD al 1,10 de cambio»)."""
    out = []
    for t in _importes(ps, entero):
        a, b = ps[t.desde - 1] if t.desde else None, ps[t.hasta] if t.hasta < len(ps) else None
        if b is not None and b.x0 - t.x1 < 0.8 * b.alto and re.search(r"[^\W\d]", b.texto) or a is not None and t.x0 - a.x1 < 0.35 * a.alto:
            continue
        out.append(t)
    return out


def _tabla(secciones: list[Seccion]) -> Tabla | None:
    """Qué columna es cada pila de importes: la del título que tenga encima, sin cruzarse, con los títulos a un lado o al otro."""
    celdas = [Celda(c.x0, c.x1, c.texto, c.nombre) for c in secciones[0].celdas]
    de_dinero = [k for k, c in enumerate(celdas) if c.nombre in _DE_DINERO]
    fechas = [k for k, c in enumerate(celdas) if c.nombre in _DE_FECHA]
    primero = min((celdas[k].x0 for k in de_dinero if k not in fechas), default=min(celdas[k].x0 for k in de_dinero))  # «Valor» puede ser la fecha
    lineas = [[p._replace(x0=p.x0 - s.corre, x1=p.x1 - s.corre) for p in ln.palabras] for s in secciones for ln in s.lineas]
    for entero in (False, True):  # hay monedas sin céntimos
        trozos = [t for ps in lineas for t in _sueltos(ps, entero) if not entero or t.x1 > primero]
        if any(t.x1 > primero for t in trozos):
            break
    else:
        return None
    pilas = _pilas(trozos)
    datos = [(min(t.x0 for t in p), max(t.x1 for t in p), len(p)) for p in pilas]
    # con más pilas que títulos sobran las que caen en el concepto: se quedan las de más a la derecha, contando con una sin título
    datos = sorted(sorted(datos, key=lambda d: (-d[2], -d[1]))[:len(de_dinero) + 4])
    fin = max(d[1] for d in datos)
    alto = median(p.alto for ps in lineas for p in ps)

    def coste(d: tuple, i: int, por_la_izquierda: bool) -> float:
        c = celdas[de_dinero[i]]
        if por_la_izquierda:  # el título marca dónde empieza la columna
            sig = celdas[de_dinero[i] + 1].x0 if de_dinero[i] + 1 < len(celdas) else max(fin, c.x1) + 1
            fuera = max(0, c.x0 - d[0]) + max(0, d[1] - sig)
        else:  # o dónde acaba
            ant = celdas[de_dinero[i] - 1].x1 if de_dinero[i] else 0.0
            fuera = max(0, ant - d[0]) + max(0, d[1] - c.x1)
        return fuera + 0.1 * min(abs(d[1] - c.x1), abs(d[0] - c.x0), abs(d[0] + d[1] - c.x0 - c.x1) / 2)

    n = min(len(datos), len(de_dinero))
    mejor: tuple[float, list[tuple[int, int]]] | None = None
    for lado in (True, False):
        for ds in combinations(range(len(datos)), n):
            peso = 3 * alto * sum(datos[i][2] for i in range(len(datos)) if i not in ds) / len(trozos)
            for ts in combinations(range(len(de_dinero)), n):
                c = sum(coste(datos[d], t, lado) for d, t in zip(ds, ts, strict=True)) + peso
                if mejor is None or c < mejor[0]:
                    mejor = c, list(zip(ds, ts, strict=True))
    dinero = [(datos[d][0], datos[d][1], de_dinero[t]) for d, t in mejor[1]]
    for k in set(de_dinero) - {d[2] for d in dinero}:  # vacía, o sin céntimos: vale lo que esté bajo el título
        if not any(d[0] < celdas[k].x1 and celdas[k].x0 < d[1] for d in dinero):
            dinero.append((celdas[k].x0, celdas[k].x1, k))
    textos = [k for k in range(len(celdas)) if k not in de_dinero and k not in fechas]
    if not textos:  # el concepto va sin título: entre las fechas y los importes
        celdas.append(Celda(max(celdas[k].x1 for k in fechas), min(d[0] for d in dinero), ""))
        textos = [len(celdas) - 1]
    return Tabla(celdas, dinero, fechas, textos, entero)


def _forma(t: Trozo) -> str:
    """«12/03/2026» y «1/4/2026» son «0/0/0»."""
    return re.sub(r"\d+", "0", re.sub(r"[^\W\d]+", "a", t.texto))


def _con_su_fecha(lineas: list[Linea]) -> tuple[list[Linea], int]:
    """La fecha escrita como título de los movimientos de ese día, o en la línea de debajo de cada uno, pasa a la línea del importe:
    a su izquierda, fuera del papel y todas en el mismo sitio, para que no pise el concepto. Y cuántos importes se quedan sin la suya."""
    def con_fecha(ln: Linea, f: list[Palabra]) -> Linea:
        return ln._replace(palabras=[p._replace(x0=p.x0 - f[0].x0 - 1000, x1=p.x1 - f[0].x0 - 1000) for p in f] + ln.palabras)

    fechas = [_fechas(ln.palabras) for ln in lineas]
    con_dinero = [i for i, ln in enumerate(lineas) if _sueltos(ln.palabras, False) and not _es_resumen(ln.texto)]
    def sin_usar(desde: int, usadas: Collection[int]) -> int:
        """Líneas que empiezan por otra fecha: pueden ser la buena sin que se haya reconocido, así que lo mira una persona."""
        return sum(i >= desde and i not in usadas and i not in con_dinero and bool(f) and f[0].desde <= 1 for i, f in enumerate(fechas))

    # una fecha que no va delante («Compra 12/03 Cine») es parte del concepto
    sin_fecha = sum(not fechas[i] or bool(fechas[i][0].desde) for i in con_dinero)
    if 2 * sin_fecha <= len(con_dinero):  # cada uno lleva la suya, y los del mismo día toman la de arriba
        return lineas, sin_usar(con_dinero[0] - 1, ()) if sin_fecha else 0
    acaban = {i: _sueltos(lineas[i].palabras, False)[-1].x1 for i in con_dinero}

    def en_columna(i: int, otros: Iterable[int]) -> bool:
        return any(abs(acaban[i] - acaban[j]) < 1.5 * lineas[i].alto for j in otros)

    debajo = {i: j for i, sig in pairwise([*con_dinero, len(lineas)]) if (j := next((j for j in range(i + 1, min(i + 4, sig)) if fechas[j] and not fechas[j][0].desde), 0))}
    if len(debajo) > 1 and len(debajo) >= 0.8 * len(con_dinero):
        sin_ella = sum(i not in debajo and (min(debajo) < i < max(debajo) or en_columna(i, debajo)) for i in con_dinero)
        sin_ella += sin_usar(con_dinero[0] - 1, debajo.values())
        out = list(lineas)
        for i, j in debajo.items():
            n = fechas[j][0].hasta
            out[i], out[j] = con_fecha(lineas[i], lineas[j].palabras[:n]), lineas[j]._replace(palabras=lineas[j].palabras[n:])
        return [ln for ln in out if ln.palabras], sin_ella
    # «Sábado, 28 de noviembre de 2026»: la fecha y, como mucho, el día de la semana
    titulos = {i for i, f in enumerate(fechas) if len(f) == 1 and f[0].desde <= 1 and f[0].hasta == len(lineas[i].palabras)}
    if len(titulos) < 2:
        return lineas, 0
    # y los que llevan algo detrás: «Viernes, 27 de noviembre de 2026 (2 movimientos)»
    como = {(_forma(fechas[i][0]), round(lineas[i].palabras[0].x0)) for i in titulos}
    titulos |= {i for i, f in enumerate(fechas) if f and f[0].desde <= 1 and i not in con_dinero and (_forma(f[0]), round(lineas[i].palabras[0].x0)) in como
                and re.fullmatch(r"\(.*\)", " ".join(p.texto for p in lineas[i].palabras[f[0].hasta:]))}
    despues = [i for i in con_dinero if i > min(titulos)]
    sin_ella = sum(i < min(titulos) and en_columna(i, despues) for i in con_dinero)
    sin_ella += sin_usar(min(titulos), titulos)
    out, dia = [], []
    for i, ln in enumerate(lineas):
        if i in titulos:
            dia = ln.palabras[fechas[i][0].desde:fechas[i][0].hasta]
        else:
            out.append(con_fecha(ln, dia) if dia and i in con_dinero else ln)
    return out, sin_ella


_ROTULO_SALDO = re.compile(r"(?:saldo|balance|solde|kontostand)(?: disponible| after| nach buchung)?")
_ROTULO_VALOR = re.compile("|".join(re.escape(a) for a in ALIAS["fecha_valor"]))


def _quita_rotulos(lineas: list[Linea]) -> tuple[list[Linea], dict[int, str]]:
    """Hay bancos que ponen bajo cada movimiento «Saldo: 1.234,56» y «Fecha valor: 12/03/2026». Ni lo uno es un importe ni lo otro parte del
    concepto. Devuelve las líneas sin eso y el saldo que llevaba cada una."""
    def rotulo(ps: list[Palabra], t: Trozo, patron: re.Pattern) -> int | None:
        if patron is _ROTULO_SALDO and not (t.desde and ps[t.desde - 1].texto.endswith(":")):  # «SALDO 12,00» puede ser un total
            return None
        return next((i for i in range(max(0, t.desde - 3), t.desde) if patron.fullmatch(normalize_name(" ".join(p.texto for p in ps[i:t.desde])))), None)

    def busca(trozos, patron: re.Pattern) -> dict[int, tuple[int, Trozo]]:
        return {n: (i, t) for n, ln in enumerate(lineas) for t in trozos(ln.palabras) if (i := rotulo(ln.palabras, t, patron)) is not None}

    saldos, valores = busca(_importes, _ROTULO_SALDO), busca(_fechas, _ROTULO_VALOR)
    saldos = {n: v for n, v in saldos.items() if not _ABRE.search(t := normalize_name(lineas[n].texto)) and not _CIERRA.search(t)}  # esos son los del extracto
    if len(saldos) < 2:
        saldos = {}
    if sum(len(_fechas(ln.palabras)) for ln in lineas) < 2 * len(valores):  # la fecha valor es la única que hay
        valores = {}
    out: list[Linea] = []
    de_linea: dict[int, str] = {}
    for n, ln in enumerate(lineas):
        fuera = {k for i, t in (d[n] for d in (saldos, valores) if n in d) for k in range(i, t.hasta)}
        if len(fuera) < len(ln.palabras):
            out.append(ln._replace(palabras=[p for k, p in enumerate(ln.palabras) if k not in fuera]) if fuera else ln)
        if n in saldos and out:
            de_linea[id(out[-1])] = saldos[n][1].texto
    return out, de_linea


def _sin_cabecera(lineas: list[Linea]) -> tuple[Tabla, Seccion] | None:
    """Un listado sin títulos: las líneas que empiezan por una fecha y acaban en importes, si van alineadas."""
    buenas = []
    for ln in lineas:
        f = _fechas(ln.palabras)
        if f and f[0].desde <= 1 and (imp := _sueltos(ln.palabras[f[0].hasta:], False)):
            buenas.append((ln, f, imp))
    if len(buenas) < 2:
        return None
    alto = median(ln.alto for ln, _f, _i in buenas)
    margen = Counter(round(f[0].x0 / alto) for _ln, f, _i in buenas).most_common(1)[0][0]
    buenas = [b for b in buenas if abs(b[1][0].x0 / alto - margen) <= 1.5]
    if len(buenas) < 2:
        return None
    pilas = _pilas([t for _ln, _f, imp in buenas for t in imp])
    celdas = [Celda(min(f[0].x0 for _ln, f, _i in buenas), max(f[0].x1 for _ln, f, _i in buenas), "")]
    celdas.append(Celda(celdas[-1].x1 + 0.1, min(t.x0 for t in pilas[0]), ""))
    dinero = []
    for p in pilas:
        celdas.append(Celda(min(t.x0 for t in p), max(t.x1 for t in p), ""))
        dinero.append((celdas[-1].x0, celdas[-1].x1, len(celdas) - 1))
    fechas = [0]
    for p in _pilas([t for _ln, f, _i in buenas for t in f[1:] if _forma(t) == _forma(f[0])]):  # la fecha valor: otra columna de fechas, alineada y escrita igual
        if len(p) >= 0.9 * len(buenas) and max(t.x0 for t in p) - min(t.x0 for t in p) < alto:
            celdas.append(Celda(min(t.x0 for t in p), max(t.x1 for t in p), ""))
            fechas.append(len(celdas) - 1)
    primera = lineas.index(buenas[0][0])
    return Tabla(celdas, dinero, fechas, [1]), Seccion(celdas, lineas[primera:], lineas[:primera])


# ---------- los saldos del principio y del final ----------

_N_SALDO = r"(?:saldo|solde|balance|kontostand|zustatek|stanje|egyenleg|sold|saldo contable|konto saldo)"
_ABRE = re.compile(rf"\b(?:(?:opening|previous|beginning|starting|start|initial|old|ancien|alter|vorig|vorige|oud|pocatecni|nyito) (?:\w+ )?{_N_SALDO}|{_N_SALDO} (?:\w+ )?(?:inicial|anterior|previo|"
                   r"iniziale|precedente|precedent|initial|poczatkowe|brought forward|b/f|at start)|balance forward|last month\W?s balance|(?:anfangs|start|begin|alku|ingaende |inngaende )saldo|saldovortrag|anfangsbestand|algsaldo)\b")
_CIERRA = re.compile(rf"\b(?:(?:closing|ending|new|final|nouveau|neuer|nieuw|nieuwe|konecny|zaro) (?:\w+ )?{_N_SALDO}|{_N_SALDO} (?:\w+ )?(?:final|finale|koncowe|at end)|"
                     r"total amount due|(?:end|schluss|slut|eind|loppu|utgaende )saldo|endbestand|loppsaldo)\b")
_DE_UN_DIA = re.compile(rf"\b{_N_SALDO}(?: \w+)?(?: a| al| au| am| on| at| as of| as at| per| dia| del| de| op| vom| zum| na| ao| em)+ (?=\d|[a-z]{{3}})")


_TARJETA = re.compile(r"\b(?:minimum (?:payment|amount due|due)|payment due date|total amount due|credit card statement|extracto de (?:la |su )?tarjeta|kreditkartenabrechnung|pago minimo|mindestbetrag|paiement minimum|pagamento minimo|minimale betaling)\b")
_QUIZA_TARJETA = re.compile(r"credit ?card|kreditkarte|(?:tarjetas?|cartao|cartoes|cartes?|carta|limite) d[ei] credit|credit(?:o disponible| limit)|available credit|payment due")


# ---------- las filas ----------

# Una línea hecha solo de estas palabras, y con alguna de las primeras, es un total o un saldo y no un movimiento.
_SALDO = set("""saldo saldos solde balance kontostand ubertrag uebertrag saldovortrag endsaldo anfangssaldo schlusssaldo startsaldo eindsaldo beginsaldo
    riporto zustatek stanje egyenleg sold anfangsbestand endbestand slutsaldo loppusaldo alkusaldo algsaldo loppsaldo""".split())
_TOTAL = _SALDO | set("""total totals totales totale totali totais totaux totaal suma sumas summe somme subtotal subtotales zwischensumme razem turnover umsatze
    reporte report sigue""".split())
_RELLENO = set("""de del della di do da la el los las al a au of the for this in im on at as per to from und and y et e i en le les du des der die das den dem zum vom het van
    inicial inicio final anterior previo actual contable disponible apertura cierre iniziale finale precedente initial opening closing previous beginning
    starting ending start end new old available current brought carried forward b/f c/f bf cf ancien nouveau precedent crediteur debiteur crediteurs debiteurs
    alter neuer altes neues am vorig vorige nieuw oud begin eind koncowe poczatkowe koncove pocatecni konecny periodo periode period mes month monat
    mois cargos abonos cargo abono debe haber debitos creditos debits credits debit credit gastos ingresos entradas salidas payments receipts withdrawals
    deposits money out paid entrate uscite dare avere addebiti accrediti sorties entrees soll haben movimientos movimiento operaciones transactions
    movements mouvements operations movimenti pagina page seite cuenta account konto compte conto suma sigue y nuevo a reportar extracto statement
    importe amount betrag montant importo eur usd gbp euro euros h d cr dr acreedor deudor""".split())


def _es_resumen(texto: str, clave: set[str] | None = _TOTAL) -> bool:
    palabras = [p for p in re.findall(r"[^\W\d_]+(?:/[^\W\d_]+)?", normalize_name(texto)) if not _mes_exacto(p)]
    return (clave is None or any(p in clave for p in palabras)) and all(p in _TOTAL or p in _RELLENO for p in palabras)


def _suma(v: str) -> int:
    return int(re.sub(r"\D", "", v)[:18] or 0)


def _mes_exacto(p: str) -> bool:
    return bool(_mes_o_nada(p)) and p not in _TOTAL


@dataclass
class _Mov:
    celdas: dict[int, str]
    lineas: list[Linea]
    textos: list[tuple[float, dict[int, str]]]  # (orden en el documento, trozos de texto por columna)
    seccion: int = 0
    heredada: bool = False  # la fecha no está en su línea: es la última que se vio


def _de_operacion(tabla: Tabla) -> int:
    """La columna de la fecha del movimiento; las demás son la fecha valor."""
    return next((k for k in tabla.fechas if tabla.celdas[k].nombre in ALIAS["fecha"]), tabla.fechas[0])


def _movimientos(tabla: Tabla, secciones: list[Seccion]) -> list[_Mov]:
    """Agrupa las líneas en movimientos: uno por importe, con la fecha de su línea o la última que se vio."""
    movidos = {k for _a, _b, k in tabla.dinero if tabla.celdas[k].nombre not in ALIAS["saldo"] or tabla.celdas[k].nombre in _MOVIDO}
    if not any(c.nombre for c in tabla.celdas):  # sin títulos no se sabe cuál es el saldo: cualquiera vale para empezar un movimiento
        movidos = {k for _a, _b, k in tabla.dinero}
    dineros = {k for _a, _b, k in tabla.dinero}
    dia_col = _de_operacion(tabla)
    for s in secciones:
        for ln in s.lineas:
            for lejos, _d, k, t in tabla.fechas_en(ln, s.corre):
                if not lejos:
                    x0, x1 = tabla.sitio.get(k, (t.x0, t.x1))
                    tabla.sitio[k] = min(x0, t.x0), max(x1, t.x1)
    repartidas = [(n, ln, *tabla.reparte(ln, s)) for n, s in enumerate(secciones) for ln in s.lineas]
    con_todo = [(c, x) for _n, _ln, c, x in repartidas if c.keys() & set(tabla.fechas) and c.keys() & movidos]
    bordes = Counter(round(x) for _c, x in con_todo if x is not None).most_common(1)
    tabla.borde = bordes[0][0] if bordes else None
    saltos = [b[1].y - a[1].y for a, b in pairwise(repartidas) if a[1].pagina == b[1].pagina and a[0] == b[0]]
    paso = median(saltos) if saltos else 12.0

    movs: list[_Mov] = []
    abierto: _Mov | None = None  # tiene fecha y le falta el importe
    dia, orden = "", 0
    espera: list[tuple[Linea, dict[int, str], int]] = []  # texto que aún no se sabe si es del de arriba o del de abajo
    anterior: tuple[int, Linea] | None = None  # la última línea de la tabla
    cerrada = -1  # la sección que ya ha puesto su total o su saldo: lo que siga sin fecha no es suyo
    dentro, vista = True, -1
    rotulo: Linea | None = None  # «Neuer Saldo», con su importe en la línea de debajo
    # ¿el importe va en la primera línea del movimiento o en la última?
    al_final = sum(bool(a[2].keys() & set(tabla.fechas)) and not a[2].keys() & dineros and bool(b[2].keys() & movidos)
                   for a, b in pairwise(repartidas))
    al_final_gana = al_final * 2 > len(con_todo)

    sumas: Counter[tuple[int, int]] = Counter()  # lo que lleva sumado cada columna de cada sección
    contados = 0

    def es_total(n: int, texto: str, dinero: dict[int, str]) -> bool:
        """«Total Deposits and Additions 1,525.25»: empieza por una de esas palabras y suma lo que hay encima. «TOTAL GASOLINERA», no.
        Sin ninguna palabra, si suma lo de encima en más de una columna."""
        nonlocal contados
        if texto and normalize_name(texto).split(" ")[0] not in _TOTAL or not texto and len(dinero) < 2:
            return False
        cerrados = len(movs) - (abierto is not None)  # el último puede estar esperando su importe
        for m in movs[contados:cerrados]:
            for k, v in m.celdas.items():
                if k in dineros:
                    sumas[m.seccion, k] += _suma(v)
                    sumas[-1, k] += _suma(v)  # y la de todas juntas
        contados = cerrados
        return (any if texto else all)(0 < _suma(v) in (sumas[n, k], sumas[-1, k]) for k, v in dinero.items())

    def reparte_espera(hasta: Linea | None) -> list[tuple[Linea, dict[int, str], int]]:
        """Lo que espera va con el movimiento de arriba o con el que empieza: se corta por el hueco más grande."""
        nonlocal espera
        if not espera:
            return []
        arriba = movs[-1] if movs and anterior is not None else None
        corte = len(espera)  # todo al de arriba
        if hasta is not None:
            ls = [*([anterior[1]] if anterior is not None else []), *(e[0] for e in espera), hasta]
            huecos = [b.y - a.y if a.pagina == b.pagina else None for a, b in pairwise(ls)]
            medibles = [h for h in huecos if h is not None]
            if len(medibles) > 1 and max(medibles) > 1.04 * min(medibles) + 0.3:
                corte = huecos.index(max(medibles))
                corte -= anterior is None
            elif al_final_gana or arriba is None:
                corte = 0
        corte = max(corte, 0)
        if arriba is not None:
            arriba.textos += [(o, c) for _ln, c, o in espera[:corte]]
            arriba.lineas += [ln for ln, _c, _o in espera[:corte]]
        abajo = espera[corte:]
        espera = []
        return abajo

    def nuevo(celdas: dict[int, str], ln: Linea, previos: list[tuple[Linea, dict[int, str], int]], n: int) -> _Mov:
        return _Mov(celdas, [ln, *(e[0] for e in previos)], [*((o, c) for _ln, c, o in previos), (orden, textos)], n)

    for n, ln, celdas, x in repartidas:
        orden += 1
        if n != vista:
            vista, dentro = n, True
        fechas = {k: v for k, v in celdas.items() if k in tabla.fechas}
        for k in [k for k, v in fechas.items() if _ANIO.fullmatch(v)]:
            anio = fechas.pop(k)
            if movs and (corta := _dia_sin_anio(movs[-1].celdas.get(k, ""))):
                movs[-1].celdas[k] = corta[0] + anio
                dia = movs[-1].celdas[k] if k == dia_col else dia
        dinero = {k: v for k, v in celdas.items() if k in dineros}
        if not fechas and not any(map(_suma, dinero.values())):
            dinero = {}  # «0,00» bajo un movimiento: es una línea más de su concepto
        textos = {k: v for k, v in celdas.items() if k in tabla.textos}
        texto = " ".join(textos.values())
        cambia = anterior is not None and (anterior[1].pagina != ln.pagina or anterior[0] != n)
        nueva_seccion = anterior is None and dentro or anterior is not None and anterior[0] != n
        lejos = anterior is not None and not cambia and ln.y - (espera[-1][0] if espera else anterior[1]).y > 3.5 * max(paso, ln.alto)
        # un saldo nunca es un movimiento. «TOTAL», sin fecha, lo es si no suma lo de encima: hay gasolineras que se llaman así
        plano = normalize_name(texto)
        de_saldo = _es_resumen(texto, _SALDO) or not fechas and len(texto) < 60 and (_ABRE.search(plano) or _CIERRA.search(plano) or _DE_UN_DIA.match(plano))
        de_saldo = de_saldo or bool(rotulo and dinero and not fechas and rotulo.pagina == ln.pagina and ln.y - rotulo.y < 3 * ln.alto and _es_resumen(texto, None))
        rotulo = ln if de_saldo and not dinero else rotulo
        if de_saldo or dinero and (not dinero.keys() & movidos and _es_resumen(texto) or not fechas and es_total(n, texto, dinero)):
            reparte_espera(None)
            if fechas.get(dia_col):
                dia = fechas[dia_col]
            if not fechas and dinero and (_CIERRA.search(plano) or es_total(n, texto, dinero)):
                cerrada = n
            abierto = anterior = None
            continue
        solo_total = not fechas and abierto is None and _es_resumen(texto)
        if fechas and dinero.keys() & movidos or not solo_total and dinero.keys() & movidos and (cerrada != n and (dentro and not lejos and not cambia or nueva_seccion) or abierto is not None and not fechas):
            if dia_col in fechas:
                dia, cerrada = fechas[dia_col], -1
            if abierto is not None and not fechas:
                abierto.textos += [(o, c) for _l, c, o in espera]
                abierto.lineas += [e[0] for e in espera]
                espera = []
                abierto.celdas |= dinero
                abierto.textos.append((orden, textos))
                abierto.lineas.append(ln)
                abierto = None
            else:
                previos = reparte_espera(ln)
                movs.append(nuevo(({dia_col: dia} if dia else {}) | fechas | dinero, ln, previos, n))
                movs[-1].heredada = dia_col not in fechas
                abierto = None
            anterior, dentro = (n, ln), True
        elif fechas.get(dia_col) or fechas and texto:
            previos = reparte_espera(ln)
            dia = fechas.get(dia_col, dia)
            abierto = nuevo({dia_col: dia} | fechas | dinero, ln, previos, n)
            movs.append(abierto)
            anterior, dentro = (n, ln), True
        elif dinero.keys() & movidos:
            # un importe sin fecha y lejos de la tabla: puede ser de otra cosa. Se cuenta como fila incompleta y se avisa
            reparte_espera(None)
            movs.append(_Mov(dinero, [ln], [(orden, textos)], n))
            abierto, anterior, dentro = None, None, False
        elif (dinero and texto and dia and dentro and not lejos and cerrada != n and plano.split(" ")[0] not in _SALDO
              and not any(_suma(v) == _suma(movs[-1].celdas.get(k, "")) for k, v in dinero.items() if movs)):
            # otro saldo y ningún importe que se entienda: que se vea como fila incompleta. Si es el mismo, es un «suma y sigue»
            movs.append(nuevo({dia_col: dia} | dinero, ln, reparte_espera(ln), n))
            abierto, anterior = None, (n, ln)
        elif texto and not dinero:
            sangrado = tabla.borde is None or x is None or abs(x - tabla.borde) <= 3 * ln.alto
            if lejos or cambia and not nueva_seccion or not sangrado:
                reparte_espera(None)
                anterior, dentro = (None, False) if lejos or cambia else (anterior, dentro)
            elif anterior is not None or nueva_seccion:
                espera.append((ln, textos, orden))
    reparte_espera(None)
    return movs


def _con_otra_fecha(movs: list[_Mov], dia_col: int, movidas: bool) -> int:
    """Movimientos con una fecha tomada de otra línea y otra igual de escrita al empezar una de las suyas: no se sabe cuál es la buena.
    `movidas`: todas las fechas vienen de otra línea."""
    def primera(texto: str) -> str:
        f = _fechas([Palabra(10 * i, 10 * i + 9, 0, 10, p) for i, p in enumerate(texto.split()[:7])])
        return _forma(f[0]) if f and (not f[0].desde or f[0].desde == 1 and texto.split()[0].endswith(",")) else ""

    formas = {primera(m.celdas.get(dia_col, "")) for m in movs} - {""}
    return sum((movidas or m.heredada) and any(primera(" ".join(t.values())) in formas for _o, t in m.textos) for m in movs)


def _fila(tabla: Tabla, m: _Mov) -> list[str]:
    fila = [m.celdas.get(k, "") for k in range(len(tabla.celdas))]
    for _o, textos in sorted(m.textos, key=lambda t: t[0]):
        for k, v in textos.items():
            fila[k] = f"{fila[k]} {v}".strip()
    return fila


# ---------- el año que falta ----------

_CON_ANIO = re.compile(r"\d{4}[./-]\d{1,2}[./-]\d{1,2}|\d{1,2}[./-]\d{1,2}[./-](?:\d{4}|\d{2})\b|\d{1,2}(?:st|nd|rd|th|\.)?[ -]?(?:de )?[^\W\d]{3,10}\.?,?[ -]?(?:del? )?\d{4}"
                       r"|[^\W\d]{3,10}\.? \d{1,2},? \d{4}")
_MES_Y_ANIO = re.compile(r"([^\W\d]{3,10})\.?(?: del?| of)?[ ,/-]{1,2}(20\d\d)\b")


def _fechas_enteras(texto: str, ordenes: tuple[str, ...] = ("dmy", "mdy")) -> list[date]:
    """Las fechas con año de una línea, todas en el mismo orden: «05/01/2026 - 05/31/2026» es mayo."""
    mejor: list[date] = []
    for orden in ordenes:
        out = []
        for m in _CON_ANIO.finditer(texto):
            try:
                out.append(date.fromisoformat(lee_fecha(re.sub(r"\bdel\b|,(?=\d)", "de", m[0]) if "del" in m[0] else m[0], orden)))
            except ParseError:
                pass
        mejor = max(mejor, out, key=len)
    return mejor


def _periodo(lineas: list[Linea]) -> list[tuple[tuple[date, date], tuple[date, date]]]:
    """De cuándo a cuándo puede ir el extracto, de lo más claro a lo menos: dos fechas en una línea, un mes con su año o la última fecha escrita.
    Cada periodo, leído con el día delante y con el mes delante: «01/03/2026 - 02/04/2026» puede ser marzo o enero."""
    textos = [ln.texto for ln in lineas]
    fechas = [_fechas_enteras(t) for t in textos]
    dobles = []
    for t, f in zip(textos, fechas, strict=True):
        if len(f) == 2 and (valen := [(g[0], g[1]) if len(g) == 2 and 1 <= (g[1] - g[0]).days <= 400 else None for g in (_fechas_enteras(t, ("dmy",)), _fechas_enteras(t, ("mdy",)))]) != [None, None]:
            dobles.append((valen[0] or valen[1], valen[1] or valen[0]))
    out = []
    for t in textos:
        if (m := _MES_Y_ANIO.search(t)) and (mes := _mes_o_nada(m[1])):
            out.append((date(int(m[2]), mes, 1), date(int(m[2]) + mes // 12, mes % 12 + 1, 1) - timedelta(days=1)))
    ultimas = [max((d for t in textos for d in _fechas_enteras(t, (orden,)) if d <= date.today() + timedelta(days=7)), default=None) for orden in ("dmy", "mdy")]
    una = [(d - timedelta(days=60), d) for d in ultimas if d]
    return dobles + [(p, p) for p in out] + ([(una[0], una[-1])] if una else [])


def _supuesto(dias: list[tuple[str, str]]) -> tuple[date, date]:
    """Sin ninguna pista del año: el más reciente. El extracto acaba justo antes del hueco más largo del calendario, y así «28 dic, 3 ene» no son once meses."""
    mejor: tuple[int, date] | None = None
    for orden in ("dmy", "mdy"):
        try:
            del_anio = sorted({date.fromisoformat(lee_fecha(f"{d}2024", orden)) for d, _con_mes in dias})
        except ParseError:
            continue
        huecos = [((b - a).days, a) for a, b in pairwise([*del_anio, del_anio[0] + timedelta(days=366)])]
        mejor = max(mejor or (0, date.min), max(huecos))
    if mejor is None:
        raise ParseError(_("fecha con formato no reconocido"))
    hoy, bisiesto = date.today() + timedelta(days=1), any(re.match(r"29\W*(?:0?2\b|f)", d.lower()) for d, _c in dias)
    fin = next(f for a in range(hoy.year, 0, -1) if (a % 4 == 0 or not bisiesto and mejor[1].day * mejor[1].month != 58) and (f := mejor[1].replace(year=a)) <= hoy)
    return fin - timedelta(days=364), fin


def _pon_anio(filas: list[list[str]], columnas: list[int], antes: list[Linea]) -> int:
    """«03 Jan» pasa a «2026-01-03»: el año que lo deja dentro del periodo del extracto. Si «05/04» puede ser abril o mayo, se queda en
    «05/04/2026» y ya lo resolverá, o lo preguntará, perfil.py. Devuelve el año del último si ha habido que suponerlo."""
    cortas = [(f, k, d) for f in filas for k in columnas if f[k] and not es_fecha(f[k]) and (d := _dia_sin_anio(f[k]))]
    if not cortas:
        return 0

    de_operacion = any(k == columnas[0] for _f, k, _d in cortas)

    def completa(orden: str, desde: date, hasta: date) -> tuple[int, list[tuple[str, str]]]:
        lejos, out = 0, []
        for f_, k, (dia, _con_mes) in cortas:
            opciones = []
            for a in range(desde.year - 1, hasta.year + 2):
                try:
                    f = date.fromisoformat(lee_fecha(f"{dia}{a}", orden))
                except ParseError:
                    continue
                opciones.append((max((desde - f).days, (f - hasta).days, 0), f.isoformat(), f"{dia}{a}"))
            if not opciones:
                if k != columnas[0]:  # el orden lo dice la fecha del movimiento; lo de esta columna no era una fecha
                    out.append((f_[k], f_[k]))
                    continue
                return 10**9, []
            mejor = min(opciones)
            lejos += mejor[0] if k == columnas[0] or not de_operacion else 0
            out.append(mejor[1:])
        return lejos, out

    supuesto = _supuesto([d for _f, _k, d in cortas])
    supuestos = [(supuesto, supuesto)]
    for periodos in (_periodo(antes), supuestos):
        for con_dia, con_mes in periodos:
            dmy, mdy = completa("dmy", *con_dia), completa("mdy", *con_mes)
            lejos, puestas = min(dmy, mdy, key=lambda c: c[0])
            if lejos <= 45 * len(cortas):
                dudosa = dmy[0] == mdy[0] and dmy[1] != mdy[1]
                for (f, k, _d), nueva in zip(cortas, puestas, strict=True):
                    f[k] = nueva[dudosa]
                return supuesto[1].year if periodos is supuestos else 0
    raise ParseError(_("fecha con formato no reconocido"))


def _saldos(lineas: list[Linea]) -> list[tuple[str, str]]:
    """Los pares (inicial, final) que podrían ser, con lo que pone el extracto junto a esas palabras o justo debajo."""
    abren, cierran, dias = [], [], []
    for i, ln in enumerate(lineas):
        texto, sitios = "", []
        for p in ln.palabras:
            sitios.append(len(texto))
            texto += normalize_name(p.texto) + " "
        marcas = sorted([(m.start(), m.end(), lista) for patron, lista in ((_ABRE, abren), (_CIERRA, cierran)) for m in patron.finditer(texto)], key=lambda m: m[:2])
        if not marcas and (m := _DE_UN_DIA.search(texto)) and (f := _fechas_enteras(ln.texto)):
            marcas = [(m.start(), m.end(), f[-1])]
        importes = _importes(ln.palabras)
        for k, (a, b, lista) in enumerate(marcas):
            sigue = marcas[k + 1][0] if k + 1 < len(marcas) else len(texto) + 1
            suyos = [t for t in importes if b - 1 <= sitios[t.desde] < sigue]
            if not suyos:
                ps = [p for p, s in zip(ln.palabras, sitios, strict=True) if a <= s < b]
                filas = [_importes(otra.palabras) for otra in lineas[i + 1:i + 3] if otra.pagina == ln.pagina and otra.y - ln.y < 4 * ln.alto]
                debajo = [t for ts in filas for t in ts if ps and ps[0].x0 - ln.alto < t.x1
                          and (t.x0 < ps[-1].x1 + ln.alto or len(ts) == 1 and k + 1 == len(marcas))]
                suyos = debajo[:1]
            if not suyos:
                continue
            v = suyos[-1].texto  # con cargos y abonos en la misma línea, el saldo es el último
            if re.search(r"debiteur|deudor|debit\b|soll", texto[a:sigue]) and not _con_signo(v):
                v = f"-{v}"
            if isinstance(lista, date):
                dias.append((lista, v))
            else:
                lista.append(v)
    if len({d for d, _v in dias}) > 1:
        primero, ultimo = min(d for d, _v in dias), max(d for d, _v in dias)
        abren = abren or [v for d, v in dias if d == primero]
        cierran = cierran or [v for d, v in dias if d == ultimo]
    if not abren and not cierran:
        return []
    return list(islice(product(dict.fromkeys(abren or [""]), dict.fromkeys(cierran or [""])), 200))


# ---------- todo junto ----------

_N_CUENTA = re.compile(r"\b(?:cuenta|account|compte|konto|kontonummer|conto|conta|rekening|rekeningnummer|a/c)\b[^\d]{0,25}((?:\d[ ./-]?){6,24})")


def _iban(ln: Linea) -> str:
    for m in IBAN_RE.finditer(ln.texto.upper()):
        trozos = m[0].split()  # lo que siga en la línea («… 00 EUR») no es suyo
        for n in range(len(trozos), 0, -1):
            if len(c := re.sub(r"[^A-Z0-9]", "", "".join(trozos[:n]))) > 14 and _iban_valido(c):
                return c
    return ""


def _cuentas(secciones: list[Seccion], antes: list[Linea]) -> list[set[str]]:
    """Qué cuenta se nombra encima de cada tabla con movimientos, si se nombra alguna."""
    out = []
    for s in secciones:
        lineas = s.antes or (antes if s is secciones[0] else [])
        ids = {v for ln in lineas if (v := _iban(ln))} or {re.sub(r"\D", "", m[1]) for ln in lineas if (m := _N_CUENTA.search(normalize_name(ln.texto)))}
        out.append(ids)
    return out


def _centimos(v: str, dec: str) -> int:
    return round(lee_importe(v, dec) * 100)


def _con_signo(v: str) -> bool:
    return bool(re.search(r"[-+\u2212\u2013(]|\d\s?(?:CR|DR|DB|[DHCS])\.?$", re.sub(f"(?i){_MON}", "", v).strip(), re.IGNORECASE))


def _elige_grupos(grupos: list[list[int]], libres: list[bool], extremos: list[tuple[str, str]], dec: str) -> list[int] | None:
    """Hay bancos que ponen los ingresos en una tabla y los gastos en otra igual y sin signo, y cuentan aparte los cheques. Para cada tabla,
    1 si suma, -1 si resta y 0 si no es de esta cuenta: lo que haga que el saldo inicial llegue al final dejando fuera lo menos posible.
    Solo vale si no hay más que una manera."""
    if not extremos or not all(extremos[0]) or len(grupos) > 9:
        return None
    sumas = [sum(g) for g in grupos]
    pares = [(_centimos(a, dec), _centimos(b, dec)) for a, b in extremos]
    valen = {signos for signos in product(*[(1, -1, 0) if libre else (1, 0) for libre in libres]) for a, b in pares
             if any(signos) and a + sum(s * n for s, n in zip(signos, sumas, strict=True)) == b}
    menos = min((v.count(0) for v in valen), default=0)
    mejores = [v for v in valen if v.count(0) == menos]
    return list(mejores[0]) if len(mejores) == 1 else None


def _signos_del_saldo(filas: list[list[str]], imp: int, sal: int, extremos: list[tuple[str, str]], dec: str) -> None:
    """Importes sin signo con el saldo al lado: suma o resta según suba o baje el saldo. Si falla uno solo, no se toca nada."""
    utiles = [f for f in filas if f[imp]]
    if len(utiles) < 2 or not all(f[sal] for f in utiles):
        return
    for orden in (utiles, utiles[::-1]):
        importes, saldos = [_centimos(f[imp], dec) for f in orden], [_centimos(f[sal], dec) for f in orden]
        antes = next((o for a, _b in extremos if a and abs(saldos[0] - (o := _centimos(a, dec))) == importes[0]), None)
        pasos = [b - a for a, b in pairwise(saldos)]
        if antes is not None and all(abs(p) == i for p, i in zip(pasos, importes[1:], strict=True)):
            for f, p in zip(orden, [saldos[0] - antes, *pasos], strict=True):
                f[imp] = f"-{f[imp]}" if p < 0 else f[imp]
            return


def _nombra_sin_titulos(tabla: Tabla, filas: list[list[str]], dec: str) -> None:
    """Sin títulos, dos columnas que no se llenan a la vez y un saldo: cuál es el cargo y cuál el abono lo dice la suma."""
    columnas = [k for _a, _b, k in tabla.dinero]
    if len(columnas) != 3:
        return
    for sal in columnas:
        a, b = (k for k in columnas if k != sal)
        utiles = [f for f in filas if f[sal] and bool(f[a]) != bool(f[b])]
        if len(utiles) < max(3, 0.9 * len(filas)):
            continue
        for cargo, abono in ((a, b), (b, a)):
            for orden in (utiles, utiles[::-1]):
                if all(_centimos(y[sal], dec) - _centimos(x[sal], dec) == (_centimos(y[abono], dec) if y[abono] else -abs(_centimos(y[cargo], dec)))
                       for x, y in pairwise(orden)):
                    for k, nombre in ((tabla.fechas[0], "fecha"), (tabla.textos[0], "concepto"), (cargo, "cargo"), (abono, "abono"), (sal, "saldo")):
                        tabla.celdas[k].texto = tabla.celdas[k].nombre = nombre
                    return


def _junta(tabla: Tabla, otra: Tabla, m: _Mov) -> _Mov | None:
    """El movimiento de otra tabla del documento, puesto en las columnas de la principal. None si no caben."""
    def que_es(t: Tabla, k: int) -> str:
        return next((c for c in ("fecha", "importe", "cargo", "abono", "saldo", "fecha_valor") if t.celdas[k].nombre in ALIAS[c]), "")

    sitio = {que_es(tabla, k): k for k in range(len(tabla.celdas) - 1, -1, -1)}
    if any(que_es(otra, k) not in sitio for k in m.celdas):
        return None
    return _Mov({sitio[que_es(otra, k)]: v for k, v in m.celdas.items()}, m.lineas,
                [(o, {tabla.textos[0]: " ".join(t.values())}) for o, t in m.textos], m.seccion)


def filas_pdf(content: bytes) -> Filas:
    lineas, saldo_de = _quita_rotulos(lineas_pdf(content))
    antes, secciones = _secciones(lineas)
    sobran = pies(lineas)
    for s in secciones:
        # y lo escrito en grande es el resumen del extracto, no una fila
        cuerpo = median([ln.alto for ln in s.lineas if _fechas(ln.palabras)] or [ln.alto for ln in s.lineas] or [0])
        s.lineas = [ln for ln in s.lineas if id(ln) not in sobran and (ln.alto <= 1.35 * cuerpo or _fechas(ln.palabras))]
    leidas: list[tuple[list[Seccion], Tabla, list[_Mov]]] = []
    por_firma: dict[tuple, list[Seccion]] = {}
    for s in secciones:
        if not s.celdas:
            continue
        por_firma.setdefault(s.firma, []).append(s)
    for grupo in por_firma.values():
        for s in grupo:
            s.corre = s.celdas[0].x0 - grupo[0].celdas[0].x0
        if tabla := _tabla(grupo):
            leidas.append((grupo, tabla, _movimientos(tabla, grupo)))

    def completos(leida: tuple) -> int:
        return sum(bool(m.celdas.keys() & set(leida[1].fechas) and m.celdas.keys() & {d[2] for d in leida[1].dinero}) for m in leida[2])

    leidas = [x for x in leidas if completos(x)]
    sin, sin_ella, movidas = None, 0, False
    if not leidas:
        utiles = [ln for ln in lineas if id(ln) not in sobran]
        colocadas, sin_ella = _con_su_fecha(utiles)
        movidas = colocadas is not utiles
        sin = _sin_cabecera(colocadas)
    if sin:
        tabla, seccion = sin
        antes, secciones = seccion.antes, [seccion]
        leidas = [([seccion], tabla, _movimientos(tabla, [seccion]))]
    if not leidas:
        raise ParseError(_("no encuentro en el PDF una tabla de movimientos con fechas e importes"))
    leidas.sort(key=completos, reverse=True)
    grupo, tabla, movs = leidas[0]
    con_titulos = any(c.nombre for c in tabla.celdas)

    # lo que queda tras el último movimiento de cada tabla es lo que hay antes de la siguiente
    usadas = {id(ln) for _g, _t, ms in leidas for m in ms if len(m.celdas) > 1 for ln in m.lineas}
    for a, b in pairwise(secciones):
        ultima = max((i for i, ln in enumerate(a.lineas) if id(ln) in usadas), default=-1)
        b.antes = a.lineas[ultima + 1:]
    con_movs = [s for s in secciones if any(id(ln) in usadas for ln in s.lineas)]
    nombradas = [c for c in _cuentas(con_movs, antes) if c]
    if len(nombradas) > 1 and not set.intersection(*nombradas):
        raise ParseError(_("el PDF trae varias cuentas: descarga un extracto por cuenta"))

    en_tabla = {id(ln) for _g, _t, ms in leidas for m in ms for ln in m.lineas}
    resto = [ln for ln in lineas if id(ln) not in en_tabla]
    out = Filas()
    out.extremos = _saldos(resto)
    dinero = [k for _a, _b, k in tabla.dinero]
    importe = next((k for k in dinero if tabla.celdas[k].nombre in ALIAS["importe"]), None)
    saldo = next((k for k in dinero if tabla.celdas[k].nombre in ALIAS["saldo"]), None)
    dec = decimal_de([v for m in movs for k, v in m.celdas.items() if k in dinero])[0]

    grupos: dict[tuple, list[_Mov]] = {}
    sin_fecha: list[_Mov] = []  # se quedan en la lista, a la vista como filas incompletas
    for i, (g, t, ms) in enumerate(leidas):
        for m in ms:
            if not m.celdas.keys() & set(t.fechas):
                sin_fecha += [m] if not i else []
            elif (j := _junta(tabla, t, m) if i else m) is not None:
                grupos.setdefault((i, g[m.seccion].titulo if len(leidas) > 1 or len(g) > 1 else ""), []).append(j)
    try:
        if importe is not None:
            for ms in grupos.values():
                _marca_gastos([m.celdas for m in ms], importe)
        if len(grupos) > 1 and saldo is None:
            sumas = [[_centimos(m.celdas[importe], dec) for m in ms if m.celdas.get(importe)] if importe is not None else
                     [_centimos(v, dec) * (-1 if tabla.celdas[k].nombre in ALIAS["cargo"] else 1) for m in ms for k, v in m.celdas.items() if k in dinero]
                     for ms in grupos.values()]
            libres = [importe is not None and not any(_con_signo(m.celdas.get(importe, "")) for m in ms) for ms in grupos.values()]
            if elegidos := _elige_grupos(sumas, libres, out.extremos, dec):
                movs = sin_fecha
                for (i, _nombre), ms, signo in zip(grupos, grupos.values(), elegidos, strict=True):
                    if signo:
                        movs += ms
                    elif not i:
                        out.fuera += len(ms)
                    if signo < 0:
                        for m in ms:
                            if m.celdas.get(importe):
                                m.celdas[importe] = f"-{m.celdas[importe]}"
                movs.sort(key=lambda m: (m.lineas[0].pagina, m.lineas[0].y))
                leidas = [x if not i else (x[0], x[1], [] if any(s and g[0] == i for g, s in zip(grupos, elegidos, strict=True)) else x[2]) for i, x in enumerate(leidas)]
        filas = [_fila(tabla, m) for m in movs]
        if not con_titulos:
            _nombra_sin_titulos(tabla, filas, dec)
        elif importe is not None and saldo is not None:
            _signos_del_saldo(filas, importe, saldo, out.extremos, dec)
    except ParseError:  # un importe que no se entiende: que lo diga perfil.py, con su fila
        filas = [_fila(tabla, m) for m in movs]
    out.fuera += sum(map(completos, leidas[1:]))
    # una fecha escrita detrás de la tabla puede ser de unas condiciones de hace años
    primera = min((ln.pagina, ln.y) for m in movs for ln in m.lineas)
    dia_col = _de_operacion(tabla)
    out.dudosas = sin_ella + _con_otra_fecha(movs, dia_col, movidas)
    out.anio = _pon_anio(filas, [dia_col, *(k for k in tabla.fechas if k != dia_col)], [ln for ln in resto if (ln.pagina, ln.y) < primera])
    escrito = [normalize_name(ln.texto) for ln in resto]
    out.tarjeta = any(map(_TARJETA.search, escrito))
    out.quiza_tarjeta = out.tarjeta or any(map(_QUIZA_TARJETA.search, escrito))
    for f in filas if saldo is not None else ():  # un saldo que no se entiende no impide leer el movimiento: se queda sin comprobar
        try:
            _centimos(f[saldo], dec) if f[saldo] else None
        except ParseError:
            f[saldo] = ""
    if saldo is None and saldo_de:
        tabla.celdas.append(Celda(0, 0, "saldo", "saldo" if con_titulos else ""))
        for f, m in zip(filas, movs, strict=True):
            f.append(next((saldo_de[id(ln)] for ln in m.lineas if id(ln) in saldo_de), ""))
    ibanes = {v for ln in resto if (v := _iban(ln))}
    if len(ibanes) == 1:  # con más de uno no se sabe cuál es el de la cuenta: se pregunta
        out.append((ibanes.pop(),))
    if any(c.nombre for c in tabla.celdas):
        out.append(tuple(c.texto for c in tabla.celdas))
    out += map(tuple, filas)
    return out


def _marca_gastos(celdas: list[dict[int, str]], k: int) -> None:
    """«CR» solo en los ingresos: lo que no lleva nada es un gasto."""
    escritos = [re.sub(f"(?i){_MON}", "", c[k]).strip() for c in celdas if c.get(k)]
    marcas = {m[1].upper() if (m := re.search(r"(?i)\d\s?(CR|DR|DB|[DHCS])\.?$", v)) else "" for v in escritos}
    if marcas & {"CR", "C", "H"} and "" in marcas and marcas <= {"", "CR", "C", "H"} and not any(re.search(r"[-+\u2212\u2013(]", v) for v in escritos):
        for c in celdas:
            if c.get(k) and not _con_signo(c[k]):
                c[k] = f"-{c[k]}"
