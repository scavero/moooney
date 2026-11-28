"""Normalización determinista de conceptos a claves de comercio.

clean_concept convierte el concepto libre del banco en una clave estable:
la misma tienda, con distinto terminal o ciudad, debe dar la misma clave.
Los nombres de personas se eliminan: en Bizum, transferencias, pagos y abonos a o de
particulares, y en cualquier recibo o ingreso cuya clave parezca un nombre. La clave se queda en
"BIZUM ENVIADO" o "TRANSFERENCIA A PARTICULAR XXXX", donde XXXX es un código de cuatro letras
derivado del nombre: cada destinatario tiene su clave (el casero, tu otra cuenta) sin que el
nombre aparezca en ella. El código es un HMAC con una sal local (`MOOONEY_PARTY_SALT`, en
`data/.env`): sin ella, quien vea la clave no puede probar nombres candidatos.
"""

import hashlib
import hmac
import os
import re
import unicodedata

# Sube cuando cambia la forma de las claves: las bases ya cargadas se recalculan solas (keys.py).
KEYS_VERSION = 2
SALT_ENV = "MOOONEY_PARTY_SALT"

# Prefijos de operación que no identifican al comercio. Se prueban en orden
# (los más largos primero) y se eliminan repetidamente.
_OPERATION_PREFIXES = [
    "TRANSACCION CONTACTLESS EN",
    "TRANSACCION CONTACTLESS",
    "PAGO MOVIL EN",
    "PAGO POR MOVIL EN",
    "PAGO MOVIL",
    "COMPRA POR INTERNET EN",
    "COMPRA INTERNET EN",
    "COMPRA EN LINEA DE",
    "COMPRA EN ESTABLECIMIENTO DE",
    "COMPRA EN",
    "COMPRA DE",
    "COMPRA",
    "PAGO EN",
    "PAGO DE",
    "PAGO",
    "RECIBO DE",
    "RECIBO",
    "ADEUDO DE",
    "ADEUDO",
    "RECARGO DE",
    "RECARGO",
    # Procesadores de pago que anteponen su marca al comercio
    "SUMUP",
    "ZETTLE",
    "ZTL",
]

# Palabras que introducen datos del recibo (no del comercio): se corta ahí.
_CUT_MARKERS = re.compile(
    r"\b(CONCEPTO|TARJETA|TARJ|COMISION|CIF|POLIZA|RAMO|REF|RECIBO)\b"
)

# Marcadores fiscales que sobreviven al borrado de nombres en transferencias.
_AEAT = re.compile(r"\b(AEAT|DEVOLUCIONES? TRIBUTARIAS|HACIENDA)\b")

FALLBACK_KEY = "SIN CLAVE"

# Tipo de operación según el prefijo del concepto. Se pierde al construir la clave,
# pero es una pista fuerte para el modelo: un recibo domiciliado rara vez es ocio.
_OP_TYPES: list[tuple[str, tuple[str, ...]]] = [
    ("bizum", ("BIZUM", "COMPRA BIZUM", "PAGO BIZUM")),
    ("recibo domiciliado", ("RECIBO", "ADEUDO")),
    ("compra con tarjeta", ("COMPRA", "PAGO MOVIL", "PAGO POR MOVIL", "PAGO EN", "PAGO DE", "PAGO ",
                            "TRANSACCION CONTACTLESS", "SUMUP", "ZETTLE", "ZTL")),
    ("transferencia", ("TRANSFERENCIA", "TRASPASO")),
    ("retirada de efectivo", ("RETIRADA", "REINTEGRO")),
    ("ingreso en cajero", ("INGRESO EN CAJERO",)),
    ("liquidacion de tarjeta", ("LIQUIDACION",)),
    ("nomina", ("NOMINA",)),
    ("comision bancaria", ("COMISION",)),
]


def operation_type(concept: str) -> str | None:
    """'RECIBO DE AGUAS DE LA VILLA' → 'recibo domiciliado'; None si no se reconoce."""
    texto = re.sub(r"\s+", " ", _upper_sin_acentos(concept or "")).strip()
    for marker in ("DEVOLUCION DE ", "DEVOLUCION "):
        if texto.startswith(marker):
            texto = texto[len(marker):]
            break
    for label, prefixes in _OP_TYPES:
        if texto.startswith(prefixes):
            return label
    return None


def _upper_sin_acentos(texto: str) -> str:
    nfkd = unicodedata.normalize("NFKD", texto.upper())
    return "".join(c for c in nfkd if not unicodedata.combining(c))


def _strip_prefixes(texto: str) -> str:
    changed = True
    while changed:
        changed = False
        for prefix in _OPERATION_PREFIXES:
            if texto == prefix or texto.startswith(prefix + " "):
                texto = texto[len(prefix) :].strip()
                changed = True
                break
    return texto


def _tokeniza(texto: str) -> str:
    """Solo letras, sin tokens con dígitos (PANS, IDs, terminales, años)."""
    texto = re.sub(r"[^A-Z0-9 ]+", " ", texto)
    tokens = [t for t in texto.split() if not any(c.isdigit() for c in t)]
    return " ".join(tokens)


def _primera_clave_de(resto: str) -> str:
    """Primer segmento (antes de ciudad o de marcadores del recibo)."""
    head = resto.split(",")[0]
    match = _CUT_MARKERS.search(head)
    if match and match.start() > 0:
        # el marcador separa comercio y datos del recibo; si va al principio
        # ("COMISION MANTENIMIENTO"), es el propio concepto y se conserva
        head = head[: match.start()]
    return head


# Destinatario (enviadas) u ordenante (recibidas) de una transferencia del Santander:
# lo que va entre «A FAVOR DE» / «DE» y la primera coma o la palabra CONCEPTO.
_PARTY = re.compile(r"^TRANSFERENCIA(?: INMEDIATA| PERIODICA)? (?:A FAVOR DE|DE) (.+?)(?=,| CONCEPTO\b|$)")


# Nombres de pila frecuentes: si la clave empieza por uno, probablemente es una
# persona: no entra en la clave (ni en los modelos) ni se consulta fuera.
_FIRST_NAMES = {
    "ADRIAN", "ALBA", "ALBERTO", "ALEJANDRO", "ALFONSO", "ALICIA", "ALVARO", "ANA", "ANDREA",
    "ANDRES", "ANGEL", "ANGELA", "ANTONIO", "ANXO", "BEATRIZ", "BELEN", "BRAIS", "CARLA",
    "CARLOS", "CARMEN", "CELIA", "CESAR", "CLARA", "CRISTINA", "DANIEL", "DAVID", "DIEGO",
    "ELENA", "EMILIO", "ENRIQUE", "EVA", "FERNANDO", "FRANCISCO", "GABRIEL", "GERARDO",
    "GONZALO", "GUILLERMO", "HECTOR", "HUGO", "IAGO", "IGNACIO", "INES", "IRENE", "ISABEL",
    "IVAN", "JAIME", "JAVIER", "JESUS", "JOAQUIN", "JORGE", "JOSE", "JUAN", "JULIA", "JULIO",
    "LAURA", "LORENA", "LUCIA", "LUIS", "MANUEL", "MANUELA", "MARCOS", "MARIA", "MARTA",
    "MARTIN", "MIGUEL", "MONICA", "NATALIA", "NEREA", "NOELIA", "NOA", "NURIA", "OSCAR",
    "PABLO", "PATRICIA", "PAULA", "PEDRO", "PILAR", "RAFAEL", "RAMON", "RAQUEL", "RAUL",
    "ROBERTO", "ROCIO", "ROSA", "RUBEN", "SANDRA", "SARA", "SERGIO", "SILVIA", "SOFIA",
    "SUSANA", "TERESA", "UXIA", "VICTOR", "VICENTE", "XABIER", "XOAN", "XOSE", "YOLANDA",
}

def looks_like_person(tokens: list[str]) -> bool:
    """Empieza por un nombre de pila y tiene pinta de nombre y apellidos."""
    return len(tokens) >= 2 and tokens[0] in _FIRST_NAMES



def keys_version() -> str:
    """Versión de las claves: la de la normalización más la huella de la sal (no la sal)."""
    salt = os.environ.get(SALT_ENV, "")
    return f"{KEYS_VERSION}:" + (hashlib.sha256(salt.encode()).hexdigest()[:8] if salt else "-")


def _code_for(texto: str) -> str:
    """' XXXX': código estable de un nombre, o '' si no queda nada. HMAC con la sal local."""
    nombre = _tokeniza(texto)
    if not nombre:
        return ""
    salt = os.environ.get(SALT_ENV, "")
    digest = (hmac.new(salt.encode(), nombre.encode("utf-8"), "sha256").digest() if salt
              else hashlib.sha256(nombre.encode("utf-8")).digest())
    n = int.from_bytes(digest[:4], "big")
    letras = ""
    for _ in range(4):
        n, r = divmod(n, 26)
        letras += chr(65 + r)
    return " " + letras


def _party_code(texto: str) -> str:
    """Código de la otra parte de una transferencia del Santander, o '' si no se reconoce."""
    m = _PARTY.match(texto)
    return _code_for(m.group(1)) if m else ""


# Pagos y abonos a o de una persona que no son transferencia ni Bizum («PAGO A …», «ORDEN DE PAGO A
# FAVOR DE …», «ABONO DE …», el «Ingreso …» del BBVA): el nombre se cambia por su código.
_PERSON_OUT = re.compile(r"^(?:ORDEN DE PAGO(?: A FAVOR DE| A)?|PAGO(?: A FAVOR DE| A)) (.+)")
_PERSON_IN = re.compile(r"^(?:ABONO|INGRESO) DE (.+)")
_PERSON_BBVA = re.compile(r"^INGRESO (.+)")  # sin «DE»: solo si el resto parece un nombre
# Si el resto lleva alguna de estas palabras es una entidad, no una persona: se deja como está.
_ENTITY = re.compile(
    r"\b(SL|SLU|SA|SAU|SC|CB|SCOOP|COOP|INTERESES|INTERES|SEGURO|SEGUROS|BANCO|CAJA|AYUNTAMIENTO|CONCELLO|"
    r"XUNTA|AGENCIA|TESORERIA|SEGURIDAD SOCIAL|HACIENDA|AEAT|ASOCIACION|FUNDACION|CUENTA|PLAZOS|CAJERO)\b")


def _person_key(texto: str) -> str | None:
    for regex, base in ((_PERSON_OUT, "PAGO A PARTICULAR"), (_PERSON_IN, "ABONO DE PARTICULAR")):
        m = regex.match(texto)
        if m and not _ENTITY.search(m.group(1)):
            return base + _code_for(m.group(1).split(",")[0])
    m = _PERSON_BBVA.match(texto)
    if m and looks_like_person(_tokeniza(m.group(1)).split()):
        return "ABONO DE PARTICULAR" + _code_for(m.group(1).split(",")[0])
    return None


def _family_key(texto: str, original: str) -> str | None:
    """Claves fijas para familias estructurales del banco."""
    if texto.startswith("TRANSFERENCIA"):
        # Hacienda conserva su clave única (la regla de AEAT casa con ella)
        sufijo = " AEAT" if _AEAT.search(original) else _party_code(texto)
        if "HUCHA" in texto:
            return "TRASPASO HUCHA"
        if "A FAVOR DE" in texto or texto.startswith("TRANSFERENCIA ENVIADA"):
            return f"TRANSFERENCIA A PARTICULAR{sufijo}"
        return f"TRANSFERENCIA DE PARTICULAR{sufijo}"
    if texto.startswith("TRASPASO"):
        return "TRASPASO HUCHA" if "HUCHA" in texto else "TRASPASO INTERNO"
    if texto.startswith("BIZUM"):
        resto = texto[len("BIZUM") :].strip()
        # "COMPRA/PAGO BIZUM <comercio>" es un pago a un comercio, no a una persona.
        if original.startswith(("COMPRA BIZUM", "PAGO BIZUM")) and resto:
            comercio = _tokeniza(_primera_clave_de(resto))
            if comercio:
                return f"BIZUM ENVIADO {comercio}"
        if resto.startswith(("A FAVOR DE", "ENVIADO", "A ")):
            return "BIZUM ENVIADO"
        if resto.startswith("DE ") or resto.startswith("RECIBIDO"):
            return "BIZUM RECIBIDO"
        return "BIZUM ENVIADO"
    if texto.startswith("LIQUIDACION") and "TARJETAS DE CREDITO" in texto:
        return "LIQUIDACION DE TARJETAS DE CREDITO"
    if texto.startswith("RETIRADA DE EFECTIVO") or texto.startswith("REINTEGRO"):
        return "RETIRADA DE EFECTIVO EN CAJERO"
    if texto.startswith("INGRESO EN CAJERO"):
        return "INGRESO EN CAJERO"
    return None


def clean_concept(concept: str) -> str:
    """Devuelve la clave de comercio estable para un concepto del banco."""
    original = re.sub(r"\s+", " ", _upper_sin_acentos(concept or "")).strip()
    if not original:
        return FALLBACK_KEY

    texto = original
    devolucion = False
    for marker in ("DEVOLUCION DE", "DEVOLUCION"):
        if texto.startswith(marker):
            devolucion = True
            texto = texto[len(marker) :].strip()
            break

    if re.search(r"\bNOMINA\b", original) and not devolucion:
        return "NOMINA"

    persona = _person_key(texto)
    if persona:
        return _con_devolucion(persona, devolucion)

    op = operation_type(original)
    texto = _strip_prefixes(texto)
    if not texto:
        return _con_devolucion("SIN CLAVE", devolucion)

    clave = _family_key(texto, original)
    if clave is None:
        clave = _tokeniza(_primera_clave_de(texto)) or FALLBACK_KEY
        # un recibo o ingreso a nombre de una persona (el casero, una clase particular): fuera el nombre.
        # Las compras con tarjeta son comercios; si parecen persona, solo se evita buscarlas fuera.
        if op != "compra con tarjeta" and looks_like_person(clave.split()):
            clave = "PARTICULAR" + _code_for(clave)
    return _con_devolucion(clave, devolucion)


def _con_devolucion(clave: str, devolucion: bool) -> str:
    return f"DEVOLUCION {clave}" if devolucion else clave
