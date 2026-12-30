"""Las monedas que lleva moooney y cuál es la de ahora.

Cada base lleva una sola (`meta.moneda`; sin ella, el euro): así ninguna suma puede mezclar dos. La fija el primer extracto y solo
cambia si la base se queda sin movimientos. `usa` la pone para lo que se está haciendo: la petición web, el trabajo o el comando.
"""

import re
import sqlite3
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path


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

# «1.234 €», «5 euros»: la unidad detrás de una cifra, en lo que escribe un modelo
UNIDAD = (rf"(?:(?:{'|'.join(re.escape(s) for s in sorted({m.simbolo for m in MONEDAS.values()}, key=len, reverse=True))})(?!\w)"
          rf"|(?:{'|'.join(sorted({m.nombre.split()[0] for m in MONEDAS.values()} | MONEDAS.keys()))})\b)")

_actual: ContextVar[Moneda] = ContextVar("moneda", default=EUR)
actual = _actual.get


def usa(codigo: str | None) -> None:
    _actual.set(MONEDAS.get(codigo or "", EUR))


def guardada(conn: sqlite3.Connection) -> str:
    fila = conn.execute("SELECT value FROM meta WHERE key = 'moneda'").fetchone()
    return fila[0] if fila else "EUR"


def usa_la_de(db_path: Path) -> None:
    """La de una base sin abrirla del todo: va delante de cada petición."""
    try:
        conn = sqlite3.connect(f"{Path(db_path).resolve().as_uri()}?mode=ro", uri=True)
        try:
            usa(guardada(conn))
        finally:
            conn.close()
    except sqlite3.Error:  # aún no existe: la página creará una vacía
        usa(None)


def umbral(euros: float) -> float:
    """«Al menos 30 €» en la moneda de ahora, por orden de magnitud: 30 yenes no son nada y 30 pesos tampoco."""
    return euros * actual().escala


def en_su_moneda(texto: str) -> str:
    """Un texto fijo escrito en euros (instrucciones de un modelo, sugerencias), con la moneda de ahora."""
    m = actual()
    return texto if m is EUR else re.sub(r"\beuros\b", m.nombre, texto.replace("€", m.simbolo).replace(" EUR", f" {m.codigo}"))
