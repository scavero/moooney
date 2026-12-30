"""De un fichero cualquiera a filas de celdas: Excel, CSV, tabla HTML con extensión .xls y QIF.

Aquí solo se separan las celdas. Qué es cada columna lo dice un perfil (perfil.py). OFX y CAMT.053 no pasan por
aquí: ya dicen qué es cada dato (formatos.py).
"""

import csv
import re
from html.parser import HTMLParser
from statistics import mode

from moooney.config import ParserSettings
from moooney.ingest.parse_santander import OLE_MAGIC, ParseError, _read_rows

ZIP_MAGIC = b"PK\x03\x04"
EXCEL_MAGIC = (OLE_MAGIC, ZIP_MAGIC)


def texto(content: bytes) -> str:
    """El texto de un fichero: UTF-8, UTF-16 con marca o, si no, el de Windows occidental, que es lo que usan los bancos."""
    if content.startswith((b"\xff\xfe", b"\xfe\xff")):
        codificaciones = ["utf-16"]
    else:
        codificaciones = ["utf-8-sig", "cp1252", "latin-1"]
    for c in codificaciones:
        try:
            t = content.decode(c)
        except UnicodeDecodeError:
            continue
        if "\0" not in t:
            return t
    raise ParseError("el fichero no es de texto o está dañado")


def _csv(t: str) -> list[tuple]:
    """El separador es el que parte más filas en el mismo número de columnas (y, a igualdad, en más columnas)."""
    mejor: tuple[int, int] = (0, 0)
    filas: list[list[str]] = []
    for sep in ";,\t|":
        try:
            leidas = list(csv.reader(t.splitlines(keepends=True), delimiter=sep))
        except csv.Error:
            continue
        anchos = [len(f) for f in leidas if len(f) > 1]
        if anchos and (nota := (anchos.count(ancho := mode(anchos)), ancho)) > mejor:
            mejor, filas = nota, leidas
    if not filas:
        raise ParseError("no encuentro columnas en el fichero")
    return [tuple(f) for f in filas]


class _TablaHTML(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.filas: list[list[str]] = []
        self.en_celda = False

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.filas.append([])
        elif tag in ("td", "th") and self.filas:
            self.filas[-1].append("")
            self.en_celda = True

    def handle_endtag(self, tag):
        if tag in ("td", "th", "tr"):
            self.en_celda = False

    def handle_data(self, data):
        if self.en_celda:
            self.filas[-1][-1] += data


def _html(t: str) -> list[tuple]:
    p = _TablaHTML()
    p.feed(t)
    return [tuple(re.sub(r"\s+", " ", c).strip() for c in f) for f in p.filas]


QIF_CABECERA = ("Date", "Amount", "Payee", "Memo")


def _qif(t: str) -> list[tuple]:
    filas: list[tuple] = [QIF_CABECERA]
    mov: dict[str, str] = {}
    vale = False
    for linea in t.splitlines():
        linea = linea.strip()
        if linea.startswith("!"):
            vale = linea.lower().startswith(("!type:bank", "!type:ccard", "!type:cash", "!type:oth"))
            mov = {}
        elif linea == "^":
            if vale and mov:
                filas.append((mov.get("D", "").replace("'", "/").replace(" ", ""), mov.get("T") or mov.get("U", ""),
                              mov.get("P", ""), mov.get("M", "")))
            mov = {}
        elif linea:
            mov.setdefault(linea[0], linea[1:].strip())  # la primera: las S, E y $ de detrás son el reparto
    if len(filas) == 1:
        raise ParseError("el QIF no trae movimientos de una cuenta ni de una tarjeta")
    return filas


def lee_tabla(content: bytes) -> tuple[str, list[tuple]]:
    """(nombre de la hoja o del formato, filas)."""
    if content.startswith(EXCEL_MAGIC):
        return _read_rows(content, ParserSettings(columns={c: [] for c in ("date", "value_date", "concept", "amount", "balance")}))
    t = texto(content)
    inicio = t.lstrip()[:2000].lower()
    if inicio.startswith("!type:") or inicio.startswith("!account") or inicio.startswith("!option"):
        return "QIF", _qif(t)
    if inicio.startswith("<"):
        if "<table" not in t.lower():
            raise ParseError("no reconozco este formato")
        return "HTML", _html(t)
    return "CSV", _csv(t)
