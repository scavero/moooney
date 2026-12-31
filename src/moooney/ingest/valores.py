"""Fechas e importes escritos como los escribe cada país.

Una celda suelta no basta para saber si 03/04 es marzo o abril, ni si 1,234 son mil o uno: eso se decide mirando la
columna entera (`orden_de_fechas`, `decimal_de`) y se queda en el perfil del banco. Con eso fijado, leer es estricto: lo
que no encaja es un error, nunca una aproximación.
"""

import re
import unicodedata
from datetime import date, datetime, timedelta

from moooney.idioma import N_, _
from moooney.ingest.parse_santander import ParseError
from moooney.monedas import AMBIGUOS, MONEDAS

ORDENES = {"dmy": N_("día/mes/año"), "mdy": N_("mes/día/año"), "ymd": N_("año/mes/día")}

# Tres letras bastan para los meses en español, inglés, francés, alemán, portugués, italiano y neerlandés, polaco, turco y los nórdicos,
# salvo en francés (juin, juillet), que se miran con cuatro.
_MESES = {m: n for n, ms in enumerate((
    "ene jan gen sty oca", "feb fev lut sub", "mar mrz maa", "abr apr avr kwi nis", "may mai mag mei maj", "jun juin giu cze haz",
    "jul juil lug lip tem", "ago aug aou sie agu", "sep set wrz eyl", "oct okt ott out paz eki", "nov lis kas", "dic dec dez des gru ara"),
    start=1) for m in ms.split()}
_DIAS = {"martes", "mardi", "martedi", "maandag"}  # «Martes 24» no es el 24 de marzo
_NUM = re.compile(r"(\d{1,4})[./\- ](\d{1,2})[./\- ](\d{2,4})\.?(?:[ T,].*)?")
_CON_MES = re.compile(r"(\d{1,2})(?:st|nd|rd|th|\.)?[ ./\-]*(?:de )?([^\W\d]{3,})\.?[ ./\-,]*(?:de )?(\d{2,4})(?:[ T,].*)?")
_MES_DELANTE = re.compile(r"([^\W\d]{3,})\.? (\d{1,2}),? (\d{4})(?:[ T,].*)?")


def _mes(nombre: str) -> int:
    n = "".join(c for c in unicodedata.normalize("NFD", nombre.lower()) if not unicodedata.combining(c))
    if n not in _DIAS and (m := _MESES.get(n[:4]) or _MESES.get(n[:3])):
        return m
    raise ParseError(_("fecha con formato no reconocido"))


def lee_fecha(valor: object, orden: str) -> str:
    """ISO AAAA-MM-DD. `orden` solo decide lo que la propia fecha no aclara."""
    if isinstance(valor, datetime):
        return valor.date().isoformat()
    if isinstance(valor, date):
        return valor.isoformat()
    s = re.sub(r"\s+", " ", str(valor)).strip()
    if m := re.fullmatch(r"(\d{4})(\d{2})(\d{2})(?:\d{6}(?:\.\d+)?(?:\[.*\])?)?", s):
        a, me, d = (int(g) for g in m.groups())
    elif m := _NUM.fullmatch(s):
        x, y, z = (int(g) for g in m.groups())
        if len(m[1]) == 4 or (orden == "ymd" and len(m[3]) == 2):
            a, me, d = x, y, z
        elif len(m[1]) == 3 or len(m[3]) == 3:
            raise ParseError(_("fecha con formato no reconocido"))
        else:
            a, me, d = (z, x, y) if orden == "mdy" else (z, y, x)
    elif m := _CON_MES.fullmatch(s):
        d, me, a = int(m[1]), _mes(m[2]), int(m[3])
    elif m := _MES_DELANTE.fullmatch(s):
        me, d, a = _mes(m[1]), int(m[2]), int(m[3])
    else:
        raise ParseError(_("fecha con formato no reconocido"))
    a += 2000 if a < 100 else 0
    try:
        f = date(a, me, d)
    except ValueError:
        raise ParseError(_("fecha no válida")) from None
    if not 1970 <= a <= date.today().year + 1:
        raise ParseError(_("fecha fuera de lo razonable"))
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

# La moneda, escrita junto al importe o en el título de la columna.
_SIMBOLOS = {"€": "EUR", "EURO": "EUR", "EUROS": "EUR", "£": "GBP", "₽": "RUB", "₺": "TRY", "₴": "UAH", "₹": "INR", "₩": "KRW", "₪": "ILS", "₱": "PHP",
             "₦": "NGN", "₫": "VND", "฿": "THB", "₲": "PYG", "ZŁ": "PLN", "KČ": "CZK", "FT": "HUF", "ЛВ": "BGN", "RUR": "RUB", "KR": "kr", "$": "$", "¥": "¥",
             "R$": "BRL", "US$": "USD", "MX$": "MXN", "C$": "CAD", "CA$": "CAD", "A$": "AUD", "AU$": "AUD", "NZ$": "NZD", "HK$": "HKD", "S$": "SGD",
             "NT$": "TWD", "RD$": "DOP", "E£": "EGP"}
CODIGOS = "|".join(MONEDAS)
_ESCRITA = re.compile(rf"(?i)(?<![^\W\d_])(?:({CODIGOS})|(EUROS?|ZŁ|KČ|FT|ЛВ|KR|RUR))(?![^\W\d_])|((?:(?<![^\W\d_])(?:R|US|MX|CA?|AU?|NZ|HK|S|NT|RD))?\$|(?:(?<![^\W\d_])E)?£|[€¥₽₺₴₹₩₪₱₦₫฿₲])")


def moneda_escrita(valor: object, titulo: bool = False) -> str | None:
    """El código de la moneda que lleva escrita, o el símbolo si lo usan varios países («$», «kr», «¥»). Con las dos cosas («-$5 MXN»)
    manda el código; con dos que no casan («EUR/USD»), ParseError. En un título, los códigos van en mayúsculas: «Comisión pen.» no son soles."""
    if not isinstance(valor, str):
        return None
    return una_moneda({m[1].upper() if m[1] else _SIMBOLOS[(m[2] or m[3]).upper()] for m in _ESCRITA.finditer(valor)
                       if not (titulo and m[1]) or m[1].isupper() or m[1].upper() == "EUR"})


def es_moneda(valor: str) -> bool:
    """¿Es una moneda y nada más? Un importe con la suya («100,00 USD») es lo que costó la compra, no la moneda del extracto."""
    return bool(re.fullmatch(r"[A-Z]{3}", valor) or _ESCRITA.fullmatch(valor))


def codigo_de(valor: object) -> str | None:
    """Lo que hay en un campo que solo lleva la moneda. Una que no llevamos es un error: sus importes no valdrían."""
    v = str(valor or "").strip()
    if v and (m := moneda_escrita(v)) is None:
        raise ParseError(_("trae movimientos en {moneda}, una moneda que moooney todavía no lleva", moneda=v[:3].upper()))
    return m if v else None


def una_moneda(escritas: set[str | None], elegida: str = "") -> str | None:
    """La única que lleva el extracto. Lo escrito manda sobre lo elegido; un símbolo de varios países lo aclara un código o la persona,
    y si nadie lo aclara se devuelve el símbolo. Sumar dos monedas como si fueran la misma daría cifras falsas en toda la aplicación."""
    escritas = escritas - {None}
    codigos = escritas & MONEDAS.keys()
    simbolos = escritas - codigos
    posibles = codigos or ({elegida} if elegida else set())
    if len(codigos) > 1 or len(simbolos) > 1 or codigos and any(not codigos <= AMBIGUOS[s] for s in simbolos):
        raise ParseError(_("mezcla importes en {monedas}: descarga un extracto por moneda", monedas=_(" y ").join(sorted(escritas))))
    if simbolos and not (posibles and posibles <= AMBIGUOS[next(iter(simbolos))]):
        return next(iter(simbolos))
    return next(iter(posibles), None)


_NEGATIVO = re.compile(r"(?i)(?<=[\d)])(?:DR|DB|D|S)\.?$")  # debe, debit, Soll
_POSITIVO = re.compile(r"(?i)(?<=\d)(?:CR|C|H)\.?$")  # haber, credit, Haben


def _limpio(valor: object) -> tuple[str, int]:
    """(solo cifras y separadores, signo)."""
    s = str(valor).replace("\u2212", "-").replace("\u2013", "-")
    s = _ESCRITA.sub("", s)
    s = re.sub(r"\s+", "", s.replace("\u00a0", " ").replace("\u202f", " ").strip())
    signo = 1
    if m := _NEGATIVO.search(s):
        s, signo = s[:m.start()], -1
    elif m := _POSITIVO.search(s):
        s = s[:m.start()]
    if re.fullmatch(r"\(.+\)", s):
        s, signo = s[1:-1], -1  # «(10,00) DR» lo dice dos veces: no se anulan
    if s[:1] in "+-" or s[-1:] in "+-":
        if "-" in (s[:1], s[-1:]):
            signo = -1
        s = s.strip("+-")
    return re.sub(r"['’]", "", s), signo


def lee_importe(valor: object, decimal: str) -> float:
    if isinstance(valor, bool):
        raise ParseError(_("importe no válido"))
    if isinstance(valor, (int, float)):
        if valor != valor or abs(valor) > 1e12:
            raise ParseError(_("importe no válido"))
        return round(float(valor), 2)
    s, signo = _limpio(valor)
    if not s:
        raise ParseError(_("importe vacío"))
    miles = "." if decimal == "," else ","
    # los miles, de tres en tres (en la India, 1,05,412.10): «12,50» leído con punto decimal es un error, no 1250
    india = r"|\d{1,2}(?:,\d{2})+,\d{3}" if miles == "," else ""
    if not re.fullmatch(rf"(?:\d+|\d{{1,3}}(?:{re.escape(miles)}\d{{3}})+{india})?(?:{re.escape(decimal)}\d*)?", s) or not re.search(r"\d", s):
        raise ParseError(_("no entiendo el importe"))
    n = float(s.replace(miles, "").replace(decimal, "."))
    if n > 1e12:
        raise ParseError(_("importe no válido"))
    return round(signo * n, 2)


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
    dudoso = ""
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
            dudoso = otro  # «1,500»: lo normal es que sean miles
    if votos[","] == votos["."]:
        return dudoso or ",", not dudoso and not votos[","]
    return max(votos, key=votos.get), True
