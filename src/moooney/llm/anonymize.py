"""Última barrera antes de enviar nada a un modelo.

Nunca viajan IBANs, referencias largas ni saldos con precisión sospechosa.
Si el state huele a dato crudo, se aborta la llamada: mejor un error local
que un dato personal en un modelo.
"""

import re
import unicodedata

from moooney.idioma import N_, _


class AnonymizeError(ValueError):
    """El state contiene algo que no debe salir de la máquina."""


# IBAN con o sin espacios o guiones (ES66 0081 5700 23 4567890123 / ES66-0081-...).
# Los hay más cortos (Noruega, Bélgica, Dinamarca), todos de cifras: con letras, 11 casarían con «EN24 SUPERMERCADO».
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?:[ -]?(?:[0-9A-Z][ -]?){14,24}|(?:[ -]?\d){11,13})\b")
# Cualquier secuencia de 8+ dígitos seguidos (PANS, contratos, cuentas, DNI).
_LONG_DIGITS = re.compile(r"\d{8,}")
# Grupos de 4 dígitos repetidos (números de tarjeta separados por espacios, puntos o guiones) y los 4-6-5 de American Express.
_DIGIT_GROUPS = re.compile(r"(?:\d{4}[ ._-]){3,}|\b3[47]\d{2}[ ._-]\d{6}[ ._-]\d{5}\b")
# NIE (X1234567L, X-1234567-L), DNI con puntos (la letra pegada o tras un guion o un espacio: «1.234.567 y» es un importe),
# teléfonos con separadores (600 123 456, 600 12 34 56, +34 600-123-456) y correos.
_NIE = re.compile(r"\b[XYZxyz][ -]?\d{7}[ -]?[A-Za-z]\b")
_DNI = re.compile(r"\b\d{1,2}[ .]\d{3}[ .]\d{3}(?:-?[A-Za-z]| [A-Z])\b")
_PHONE = re.compile(r"(?:\+34[ .-]?)?\b[6-9]\d{2}(?:[ .-]\d{3}[ .-]\d{3}|(?:[ .-]\d{2}){3})\b"
                    r"|\+\d{1,3}(?:[ ()-]{0,2}\d){7,12}\b"  # con prefijo de cualquier país
                    r"|\b0[1-9](?:[ .-]\d{2}){4}\b|\b07\d{3}[ -]\d{3}[ -]?\d{3}\b")  # Francia y móviles del Reino Unido
_SSN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")  # seguridad social de Estados Unidos
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
# Importes con más de dos decimales: saldos o calculos crudos colados.
_MANY_DECIMALS = re.compile(r"\d+\.\d{3,}")

MAX_STATE_CHARS = 3500

_CHECKS = [
    (_IBAN, N_("algo con forma de IBAN")),
    (_LONG_DIGITS, N_("una secuencia de 8+ digitos")),
    (_DIGIT_GROUPS, N_("grupos de digitos tipo tarjeta")),
    (_NIE, N_("algo con forma de NIE")),
    (_DNI, N_("algo con forma de DNI")),
    (_PHONE, N_("algo con forma de telefono")),
    (_SSN, N_("algo con forma de número de la seguridad social")),
    (_EMAIL, N_("algo con forma de correo")),
]


def _check(text: str, what: str, checks) -> None:
    text = unicodedata.normalize("NFKC", text)  # el espacio duro que ponen Excel y la web pasa a ser un espacio
    for regex, desc in checks:
        if regex.search(text):
            raise AnonymizeError(_("{texto} contiene {dato}", texto=what, dato=_(desc)))


def assert_safe_text(text: str, *, max_chars: int) -> str:
    """Mismas barreras que un state, con un tope de longitud propio (informes)."""
    _check(text, _("el texto"), _CHECKS)
    if len(text) > max_chars:
        raise AnonymizeError(_("el texto supera {n} caracteres", n=max_chars))
    return text


def assert_safe_state(state: str) -> str:
    """Valida el texto que va a un modelo. El error describe el problema,
    nunca reproduce el contenido (para no filtrarlo a logs ni pantallas)."""
    _check(state, "el state", [*_CHECKS, (_MANY_DECIMALS, "importes con mas de dos decimales")])
    if len(state) > MAX_STATE_CHARS:
        raise AnonymizeError(f"el state supera {MAX_STATE_CHARS} caracteres")
    return state
