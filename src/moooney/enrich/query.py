"""Construcción de la consulta externa a partir de una clave de comercio.

La consulta es lo único que sale a Internet: solo la
clave limpia (sin dígitos ni palabras de la operación). Nunca importes, fechas,
frecuencias ni saldos. No se añade ninguna región al texto: el comercio puede
estar en Sevilla, en Alemania o ser una tienda online; situar la búsqueda es
cosa de cada proveedor (Nominatim acota por país con ``countrycodes``).
"""

import re

from moooney.categorize.normalize import looks_like_person
from moooney.llm.anonymize import assert_safe_state
from moooney.llm.tapados import nombre_tapado

# Palabras de la operación bancaria o del procesador de pago que no identifican al comercio.
_GENERIC_TOKENS = {
    "COMPRA", "PAGO", "TARJETA", "ADEUDO", "RECIBO", "MOVIL", "INTERNET", "EN", "DE", "DEL",
    "LA", "EL", "LOS", "LAS", "A", "Y", "POR", "CON", "SL", "SLU", "SA", "SAU", "SCOOP",
    "ESPANA", "ESPAÑA", "ES", "EUR", "WWW", "COM", "HTTP", "HTTPS",
    "TRANSACCION", "CONTACTLESS", "CONTACTLES", "TPV", "SUMUP", "ZETTLE", "STRIPE", "PAY",
}

# Dígitos sueltos o pegados a letras, y todo lo que no sea letra/espacio.
_NON_LETTERS = re.compile(r"[^A-ZÑ ]+")
_MULTISPACE = re.compile(r"\s+")

MIN_TOKENS = 2
# Un último token de 1-2 letras suele ser el principio de una ciudad truncada por
# el banco ("TIENDA X SEVI" → SEVI(lla), "TIENDA X MA" → MA(drid)): se descarta.
MAX_TRAILING_FRAGMENT = 2


def is_skipped(key: str, skip_patterns: list[str]) -> bool:
    """La clave casa con alguno de los patrones vetados (no se consulta)."""
    return any(re.search(p, key) for p in skip_patterns)


def build_query(key: str, *, skip_patterns: list[str] | None = None) -> str | None:
    """Consulta de búsqueda para una clave, o None si no merece/puede consultarse."""
    if "PARTICULAR" in key.split() or (skip_patterns and is_skipped(key, skip_patterns)):  # el código de una persona
        return None
    texto = _NON_LETTERS.sub(" ", key.upper())
    tokens = [t for t in _MULTISPACE.split(texto) if t]
    tokens = [t for t in tokens if len(t) > 1 and t not in _GENERIC_TOKENS]
    if looks_like_person(tokens):
        return None
    if len(tokens) > MIN_TOKENS and len(tokens[-1]) <= MAX_TRAILING_FRAGMENT:
        tokens = tokens[:-1]
    if len(tokens) < MIN_TOKENS:
        return None
    # Misma barrera que un state de Clef: si algo huele a dato crudo, no sale.
    return assert_safe_state(" ".join(tokens))


# Palabras de la operación con un fondo, no de su nombre.
_FUND_TOKENS = {
    "SUSCRIPCION", "SUSCRIPCIONES", "APORTACION", "APORTACIONES", "PERIODICA", "REEMBOLSO", "TRASPASO", "COMPRA",
    "VENTA", "VALORES", "CARTERA", "FONDO", "FONDOS", "INVERSION", "PLAN", "PLANES", "PENSIONES", "PP", "FI",
    "TRANSFERENCIA", "INMEDIATA", "FAVOR", "RECIBO", "ADEUDO", "PARTICULAR", "DEVOLUCION", "DE", "DEL", "EN", "A",
}


def build_fund_query(key: str) -> str | None:
    """Nombre del fondo para buscarlo fuera, o None si el concepto no lo dice o parece una persona."""
    tokens = [t for t in _NON_LETTERS.sub(" ", key.upper()).split() if len(t) > 1 and t not in _FUND_TOKENS]
    if len(tokens) > MIN_TOKENS and len(tokens[-1]) <= MAX_TRAILING_FRAGMENT:
        tokens = tokens[:-1]
    if len(tokens) < MIN_TOKENS or "PARTICULAR" in key.split() or looks_like_person(tokens) or nombre_tapado(" ".join(tokens), None):
        return None
    return assert_safe_state(" ".join(tokens))


_DIGIT_RUNS = re.compile(r"\d{4,}")
_PHONE_LIKE = re.compile(r"(?:\+?\d[\d .-]{6,}\d)")


def sanitize_summary(text: str, max_chars: int) -> str:
    """Resumen externo apto para volver a Clef: sin teléfonos, sin referencias
    largas, sin saltos de línea y acotado en longitud."""
    text = _PHONE_LIKE.sub(" ", text)
    text = _DIGIT_RUNS.sub(" ", text)
    text = _MULTISPACE.sub(" ", text).strip()
    return text[:max_chars]
