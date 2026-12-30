"""Fechas e importes escritos como los escribe cada país.

Una celda suelta no basta para saber si 03/04 es marzo o abril, ni si 1,234 son mil o uno: eso se decide mirando la
columna entera (`orden_de_fechas`, `decimal_de`) y se queda en el perfil del banco. Con eso fijado, leer es estricto: lo
que no encaja es un error, nunca una aproximación.
"""

import re
import unicodedata
from datetime import date, datetime, timedelta

from moooney.ingest.parse_santander import ParseError

ORDENES = {"dmy": "día/mes/año", "mdy": "mes/día/año", "ymd": "año/mes/día"}

# Tres letras bastan para los meses en español, inglés, francés, alemán, portugués, italiano y neerlandés, salvo en francés
# (juin, juillet), que se miran con cuatro.
_MESES = {m: n for n, ms in enumerate((
    "ene jan gen", "feb fev", "mar mrz maa", "abr apr avr", "may mai mag mei", "jun juin giu", "jul juil lug",
    "ago aug aou", "sep set", "oct okt ott out", "nov", "dic dec dez"), start=1) for m in ms.split()}
_NUM = re.compile(r"(\d{1,4})[./\- ](\d{1,2})[./\- ](\d{2,4})(?:[ T,].*)?")
_CON_MES = re.compile(r"(\d{1,2})(?:st|nd|rd|th|\.)?[ ./\-]*(?:de )?([^\W\d]{3,})\.?[ ./\-,]*(?:de )?(\d{2,4})(?:[ T,].*)?")
_MES_DELANTE = re.compile(r"([^\W\d]{3,})\.? (\d{1,2}),? (\d{4})(?:[ T,].*)?")


def _mes(nombre: str) -> int:
    n = "".join(c for c in unicodedata.normalize("NFD", nombre.lower()) if not unicodedata.combining(c))
    if m := _MESES.get(n[:4]) or _MESES.get(n[:3]):
        return m
    raise ParseError("fecha con formato no reconocido")


def lee_fecha(valor: object, orden: str) -> str:
    """ISO AAAA-MM-DD. `orden` solo decide lo que la propia fecha no aclara."""
    if isinstance(valor, datetime):
        return valor.date().isoformat()
    if isinstance(valor, date):
        return valor.isoformat()
    s = re.sub(r"\s+", " ", str(valor)).strip()
    if m := re.fullmatch(r"(\d{4})(\d{2})(\d{2})(?:\d{6}.*)?", s):
        a, me, d = (int(g) for g in m.groups())
    elif m := _NUM.fullmatch(s):
        x, y, z = (int(g) for g in m.groups())
        if len(m[1]) == 4 or (orden == "ymd" and len(m[3]) == 2):
            a, me, d = x, y, z
        elif len(m[1]) == 3 or len(m[3]) == 3:
            raise ParseError("fecha con formato no reconocido")
        else:
            a, me, d = (z, x, y) if orden == "mdy" else (z, y, x)
    elif m := _CON_MES.fullmatch(s):
        d, me, a = int(m[1]), _mes(m[2]), int(m[3])
    elif m := _MES_DELANTE.fullmatch(s):
        me, d, a = _mes(m[1]), int(m[2]), int(m[3])
    else:
        raise ParseError("fecha con formato no reconocido")
    a += 2000 if a < 100 else 0
    try:
        f = date(a, me, d)
    except ValueError:
        raise ParseError("fecha no válida") from None
    if not 1970 <= a <= date.today().year + 1:
        raise ParseError("fecha fuera de lo razonable")
    return f.isoformat()


def es_fecha(valor: object) -> bool:
    for orden in ORDENES:
        try:
            lee_fecha(valor, orden)
            return True
        except ParseError:
            pass
    return False


def orden_de_fechas(valores: list) -> tuple[str, bool]:
    """(orden, seguro). Vale el orden con el que se leen todas; si valen varios y dan fechas distintas, el que las deja
    seguidas y sin futuro. Si ni así, día/mes/año y `seguro` a False: que lo diga la persona."""
    limite = (date.today() + timedelta(days=7)).isoformat()
    leidas: dict[str, tuple[float, list[str]]] = {}
    for orden in ORDENES:
        try:
            fechas = [lee_fecha(v, orden) for v in valores]
        except ParseError:
            continue
        pares = list(zip(fechas, fechas[1:], strict=False))
        saltos = min(sum(a > b for a, b in pares), sum(a < b for a, b in pares))
        # año delante con dos cifras no lo usa casi nadie: solo si lo demás encaja peor
        leidas[orden] = (saltos + 1000 * any(f > limite for f in fechas) + 0.5 * (orden == "ymd"), fechas)
    if not leidas:
        return "dmy", False
    mejor = min(leidas, key=lambda o: leidas[o][0])
    rivales = [o for o in leidas if leidas[o][1] != leidas[mejor][1] and leidas[o][0] == leidas[mejor][0]]
    return ("dmy" if rivales and "dmy" in leidas else mejor), not rivales


# ---------- importes ----------

_NEGATIVO = re.compile(r"(?i)(?<=\d)(?:DR|DB|D|S)\.?$")  # debe, debit, Soll
_POSITIVO = re.compile(r"(?i)(?<=\d)(?:CR|C|H)\.?$")  # haber, credit, Haben


def _limpio(valor: object) -> tuple[str, int]:
    """(solo cifras y separadores, signo)."""
    s = str(valor).replace("\u2212", "-").replace("\u2013", "-")
    s = re.sub(r"(?i)€|\beur(?:os?)?\b|(?<=\d)eur\b", "", s)
    s = re.sub(r"\s+", "", s.replace("\u00a0", " ").replace("\u202f", " ").strip())
    signo = 1
    if m := _NEGATIVO.search(s):
        s, signo = s[:m.start()], -1
    elif m := _POSITIVO.search(s):
        s = s[:m.start()]
    if re.fullmatch(r"\(.+\)", s):
        s, signo = s[1:-1], -signo
    if s[:1] in "+-" or s[-1:] in "+-":
        if "-" in (s[:1], s[-1:]):
            signo = -signo
        s = s.strip("+-")
    return re.sub(r"['’]", "", s), signo


def lee_importe(valor: object, decimal: str) -> float:
    if isinstance(valor, bool):
        raise ParseError("importe no válido")
    if isinstance(valor, (int, float)):
        if valor != valor or abs(valor) > 1e12:
            raise ParseError("importe no válido")
        return round(float(valor), 2)
    s, signo = _limpio(valor)
    if not s:
        raise ParseError("importe vacío")
    miles = "." if decimal == "," else ","
    # los miles, de tres en tres: «12,50» leído con punto decimal es un error, no 1250
    if not re.fullmatch(rf"(?:\d+|\d{{1,3}}(?:{re.escape(miles)}\d{{3}})+)?(?:{re.escape(decimal)}\d*)?", s) or not re.search(r"\d", s):
        raise ParseError("no entiendo el importe")
    return round(signo * float(s.replace(miles, "").replace(decimal, ".")), 2)


def es_importe(valor: object) -> bool:
    if isinstance(valor, bool) or es_fecha(valor):
        return False
    for d in ",.":
        try:
            lee_importe(valor, d)
            return True
        except ParseError:
            pass
    return False


def decimal_de(valores: list) -> tuple[str, bool]:
    """(separador decimal, seguro). Mira la columna entera: basta un importe claro para saber cómo se leen los dudosos."""
    votos = {",": 0, ".": 0}
    dudoso = False
    for v in valores:
        if not isinstance(v, str):
            continue
        s = _limpio(v)[0]
        seps = re.findall(r"[.,]", s)
        if not seps:
            continue
        otro = "." if seps[-1] == "," else ","
        if len(set(seps)) == 2 or (len(seps) == 1 and len(s) - s.rfind(seps[-1]) - 1 != 3):
            votos[seps[-1]] += 1
        elif len(seps) > 1:  # 1.234.567: solo pueden ser miles
            votos[otro] += 1
        elif s.startswith("0"):  # 0,125
            votos[seps[-1]] += 1
        else:
            dudoso = True
    if votos[","] == votos["."]:
        return ",", not dudoso and not votos[","]
    return max(votos, key=votos.get), True
