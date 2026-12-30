"""Las monedas que lleva moooney y cuál es la de ahora.

Cada base lleva una sola (`meta.moneda`; sin ella, el euro): así ninguna suma puede mezclar dos. La fija el primer extracto y solo
cambia si la base se queda sin movimientos; con varias abiertas (espacios.py), ni así (`meta.moneda_fija`). `usa` la pone para lo que se está haciendo: la petición web, el trabajo o el comando.
"""

import re
import sqlite3
from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from moooney import idioma


@dataclass(frozen=True)
class Moneda:
    codigo: str
    simbolo: str
    nombre: str  # en plural
    escala: int = 1  # cuántas hacen, más o menos, un euro: 1, 10, 100… No es un cambio, solo sirve para `umbral`
    decimales: int = 2


# shortcut: faltan las de tres decimales (KWD, BHD, OMR, JOD, TND, LYD, IQD), porque los importes se guardan al céntimo; añadirlas pide
# guardar y comparar milésimas
_TABLA = """
EUR|€|euros
USD|$|dólares estadounidenses
GBP|£|libras esterlinas
CHF|CHF|francos suizos
CAD|$|dólares canadienses
AUD|$|dólares australianos
NZD|$|dólares neozelandeses
SGD|$|dólares de Singapur
HKD|$|dólares de Hong Kong|10
TWD|NT$|dólares taiwaneses|10
MXN|$|pesos mexicanos|10
ARS|$|pesos argentinos|1000
CLP|$|pesos chilenos|1000|0
COP|$|pesos colombianos|1000
UYU|$|pesos uruguayos|10
DOP|RD$|pesos dominicanos|10
PEN|S/|soles
BOB|Bs|bolivianos|10
PYG|₲|guaraníes|1000|0
CRC|₡|colones|100
GTQ|Q|quetzales|10
HNL|L|lempiras|10
BRL|R$|reales|10
SEK|kr|coronas suecas|10
NOK|kr|coronas noruegas|10
DKK|kr|coronas danesas|10
ISK|kr|coronas islandesas|100|0
PLN|zł|eslotis|10
CZK|Kč|coronas checas|10
HUF|Ft|florines húngaros|100
RON|lei|lei rumanos
BGN|лв|levas
RSD|din|dinares serbios|100
BAM|KM|marcos convertibles
MKD|ден|denares|10
MDL|lei|lei moldavos|10
TRY|₺|liras turcas|10
UAH|₴|grivnas|10
RUB|₽|rublos|100
BYN|Br|rublos bielorrusos
GEL|₾|laris
KZT|₸|tenges|100
JPY|¥|yenes|100|0
CNY|¥|yuanes|10
KRW|₩|wones|1000|0
INR|₹|rupias indias|100
PKR|₨|rupias pakistaníes|100
LKR|₨|rupias de Sri Lanka|100
BDT|৳|takas|100
IDR|Rp|rupias indonesias|10000
MYR|RM|ringgits
PHP|₱|pesos filipinos|10
THB|฿|bats|10
VND|₫|dongs|10000|0
ILS|₪|séqueles
AED|AED|dírhams de los EAU
SAR|SAR|riales saudíes
QAR|QAR|riales cataríes
MAD|MAD|dírhams marroquíes|10
DZD|DZD|dinares argelinos|100
EGP|E£|libras egipcias|10
ZAR|R|rands|10
NGN|₦|nairas|1000
KES|KSh|chelines kenianos|100
GHS|GH₵|cedis|10
XOF|CFA|francos CFA|100|0
XAF|FCFA|francos CFA|100|0
"""
MONEDAS = {c[0]: Moneda(*c[:3], *map(int, c[3:])) for c in (f.split("|") for f in _TABLA.split("\n") if f)}
EUR = MONEDAS["EUR"]

# Símbolos que usan varios países: por sí solos no dicen cuál es
AMBIGUOS = {s: frozenset(m.codigo for m in MONEDAS.values() if m.simbolo == s) for s in ("$", "kr", "¥", "₨")}

_actual: ContextVar[Moneda] = ContextVar("moneda", default=EUR)
_fija: ContextVar[bool] = ContextVar("moneda_fija", default=False)
actual = _actual.get


def usa(codigo: str | None) -> None:
    _actual.set(MONEDAS.get(codigo or "", EUR))


def nombre(m: Moneda) -> str:
    """En plural y en el idioma de la página: «francos suizos»."""
    if (codigo := idioma.actual()) == idioma.CASTELLANO:
        return m.nombre
    from babel.numbers import get_currency_name

    return get_currency_name(m.codigo, count=2, locale=codigo)


def con_unidad(patron: str) -> re.Pattern:
    """El patrón con UNIDAD cambiado por cómo se escribe la moneda de ahora detrás de una cifra («€», «euros», «EUR»). Solo esa y el euro:
    con todas a la vez, «2 reales», «3 L» o «50 KM» pasarían por dinero."""
    return _con_unidad(patron, actual())


@lru_cache
def _con_unidad(patron: str, m: Moneda) -> re.Pattern:
    palabras = [p for x in dict.fromkeys((m, EUR)) for p in (x.nombre, x.nombre.split()[0], x.codigo)]
    simbolos = "|".join(re.escape(x.simbolo) for x in dict.fromkeys((m, EUR)))
    return re.compile(patron.replace("UNIDAD", rf"(?:(?:{simbolos})(?!\w)|(?:{'|'.join(palabras)})\b)"))


def guardada(conn: sqlite3.Connection) -> str:
    """La de una base. Sin movimientos (nueva, vaciada o con todo deshecho) no tiene ninguna: vale el euro hasta el próximo extracto."""
    if fija := fijada(conn):
        return fija
    fila = conn.execute("SELECT value FROM meta WHERE key = 'moneda' AND (EXISTS (SELECT 1 FROM transactions)"
                        " OR EXISTS (SELECT 1 FROM transactions_removed))").fetchone()
    return fila[0] if fila else "EUR"


def fijada(conn: sqlite3.Connection) -> str | None:
    fila = conn.execute("SELECT value FROM meta WHERE key = 'moneda_fija'").fetchone()
    return fila[0] if fila and fila[0] in MONEDAS else None


def fija(conn: sqlite3.Connection, codigo: str) -> None:
    conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('moneda_fija', ?)", (codigo,))


def _mira(db_path: Path, pregunta):
    """Lo que conteste `pregunta(conn)`, sin crear la base ni tocarla. None si aún no existe."""
    try:
        conn = sqlite3.connect(f"{Path(db_path).resolve().as_uri()}?mode=ro", uri=True)
        try:
            return pregunta(conn)
        finally:
            conn.close()
    except sqlite3.Error:
        return None


def fijada_en(db_path: Path) -> str | None:
    return _mira(db_path, fijada)


def de_la_base(db_path: Path) -> str:
    return _mira(db_path, guardada) or "EUR"


def al_abrir(conn: sqlite3.Connection) -> None:
    """Al abrir una base se escribe en su moneda, salvo en una petición web: ahí manda la de la página, aunque de paso se mire otra base."""
    if not _fija.get():
        usa(guardada(conn))


def usa_la_de(db_path: Path) -> None:
    """La moneda de una petición web, de principio a fin: la de la base que enseña."""
    _fija.set(True)
    usa(de_la_base(db_path))


def umbral(euros: float) -> float:
    """«Al menos 30 €» en la moneda de ahora, por orden de magnitud: 30 yenes no son nada y 30 pesos tampoco."""
    return euros * actual().escala


def en_su_moneda(texto: str) -> str:
    """Un texto fijo escrito en euros (instrucciones de un modelo, sugerencias), con la moneda de ahora."""
    m = actual()
    if not m.decimales:
        texto = texto.replace("con coma decimal (1.234,56 €)", "sin decimales (1.234 €)")
    return texto if m is EUR else re.sub(r"\beuros\b", m.nombre, texto.replace("€", m.simbolo).replace(" EUR", f" {m.codigo}"))
