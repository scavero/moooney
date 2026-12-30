"""En qué país vive quien usa moooney: de ahí salen el IPC con el que se compara y las reglas de comercios.

Cada base lleva el suyo (`meta.pais`), como la moneda. Las que ya tenían movimientos antes de existir este ajuste no llevan la fila y son de
España. En una nueva lo pone el primer extracto si no deja dudas; si las deja, se pregunta. Se cambia en Ajustes.
"""

import sqlite3

from moooney import idioma, monedas

ESPANA = "ES"
OTRO = "XX"  # ninguno de la lista: sin IPC y solo con las reglas comunes

# {código ISO: moneda en la que se miden sus precios}. Los que publica Eurostat, más Reino Unido y Estados Unidos.
PAISES = {
    **dict.fromkeys("AT BE BG CY DE EE ES FI FR GR HR IE IT LT LU LV MT NL PT SI SK".split(), "EUR"),
    "CH": "CHF", "CZ": "CZK", "DK": "DKK", "GB": "GBP", "HU": "HUF", "IS": "ISK", "NO": "NOK", "PL": "PLN", "RO": "RON", "SE": "SEK", "US": "USD",
}
_BANCOS_DE_ESPANA = {"santander", "bbva", "tarjeta", "norma43"}  # `InspectResult.bank`


def deduce(banco: str, moneda: str) -> str:
    """El país que se sabe con certeza por el extracto, o «». Con euros o dólares, solo lo dice el banco."""
    if moneda == "EUR" and banco in _BANCOS_DE_ESPANA:
        return ESPANA
    suyos = [p for p, m in PAISES.items() if m == moneda and m != "USD"]  # en dólares se cobra también fuera de Estados Unidos
    return suyos[0] if len(suyos) == 1 else ""


def guardado(conn: sqlite3.Connection) -> str | None:
    """El de una base, o None si aún no se sabe."""
    fila = conn.execute("SELECT value FROM meta WHERE key = 'pais'").fetchone()
    return (fila[0] or None) if fila else ESPANA


def pon(conn: sqlite3.Connection, codigo: str) -> None:
    """Sin commit: lo cierra quien llama."""
    conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('pais', ?)", (codigo,))


def sin_ipc(conn: sqlite3.Connection) -> str:
    """Por qué no se puede comparar con la inflación: «falta» el país, «otro» (no hay fuente) o su «moneda» no es la de las cuentas. «» si se puede."""
    codigo = guardado(conn)
    if codigo not in PAISES:
        return "otro" if codigo else "falta"
    return "" if PAISES[codigo] == monedas.guardada(conn) else "moneda"


def nombre(codigo: str) -> str:
    from babel import Locale

    return Locale.parse(idioma.actual()).territories[codigo]


def lista() -> list[tuple[str, str]]:
    """(código, nombre) por orden alfabético en el idioma de la página."""
    from moooney.ingest.parse_santander import normalize_name

    return sorted(((c, nombre(c)) for c in PAISES), key=lambda p: normalize_name(p[1]))
