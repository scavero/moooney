"""Normalización determinista de conceptos a claves de comercio.

clean_concept convierte el concepto libre del banco en una clave estable:
la misma tienda, con distinto terminal o ciudad, debe dar la misma clave.
Los nombres de personas se eliminan: en Bizum, transferencias, pagos y abonos a o de
particulares, y en cualquier recibo o ingreso cuya clave parezca un nombre. La clave se queda en
"BIZUM ENVIADO" (con su tema si la nota lo deja claro: "BIZUM RECIBIDO RESTAURANTES") o en
"TRANSFERENCIA A PARTICULAR XXXX", donde XXXX es un código de cuatro letras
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
KEYS_VERSION = 10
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
    "COMPRA WALLET SANTANDER EN",
    "COMPRA TELEFONICA EN",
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
    r"\b(CONCEPTO|TARJETA|TARJ|COMISION|CIF|POLIZA|RAMO|REF|(?:N[o°]? )?RECIBO)\b"
)
# La misma empresa sale como «X S.A.», «X, S.A.» y «X SA» según el recibo: la forma jurídica final no entra en la clave.
_FORMA_JURIDICA = re.compile(r"(?<=\w) S ?[AL](?: ?U)?$")

# Marcadores fiscales que sobreviven al borrado de nombres en transferencias.
_AEAT = re.compile(r"\b(AEAT|DEVOLUCIONES? TRIBUTARIAS|HACIENDA)\b")

FALLBACK_KEY = "SIN CLAVE"
PEAJE = "PEAJE DE AUTOPISTA"  # todos los tramos: dos iguales el mismo día suelen ser la ida y la vuelta

# Lo que el banco antepone al concepto original cuando devuelve el dinero: la clave es «DEVOLUCION <comercio>».
# «REEMBOLSO» no está: suele ser el rescate de un fondo. Va aquí y no en ingest/operaciones.py porque cambiar el concepto guardado
# cambia su huella, y al volver a subir un extracto saldría repetido.
_DEVOLUCION = ("DEVOLUCION DE ", "DEVOLUCION ", "ANULACION DE ", "ANULACION ",
               "REFUND FROM ", "REFUND ", "REMBOURSEMENT ", "ERSTATTUNG ", "RIMBORSO ")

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
    for marker in _DEVOLUCION:
        if texto.startswith(marker):
            texto = texto[len(marker):]
            break
    for label, prefixes in _OP_TYPES:
        if texto.startswith(prefixes):
            return label
    return None


MAX_CONCEPTO = 500  # ningún banco escribe tanto; con 100.000 caracteres, las expresiones de aquí tardaban minutos y paraban la web


def _upper_sin_acentos(texto: str) -> str:
    nfkd = unicodedata.normalize("NFKD", texto[:MAX_CONCEPTO].upper())
    return "".join(c for c in nfkd if not unicodedata.combining(c))


# «PAGO CON TARJETA EN X», «COMPRA TARJ. 1234 X»: la tarjeta va delante del comercio, no detrás, y no lo corta (`_CUT_MARKERS`).
_CON_TARJETA = re.compile(r"^(?:COMPRA|PAGO)(?: CON)?(?: LA)? TARJ(?:ETA)?\b(?:[ .:]*[\d*X]*\d[\d*X]*)?[ .:]*(?:EN )?(?=[A-Z\d])")
# El cobro mensual de la tarjeta, sin nada detrás que sea un comercio: «CARGO TARJETA VISA 1234», «CREDIT CARD PAYMENT».
_LIQUIDACION = re.compile(r"^(?:(?=.*\b(?:TARJETAS?|VISA|MASTERCARD)\b)(?:CARGO|LIQUIDACION|RECIBO|ADEUDO|PAGO)(?: MENSUAL)?(?: DE)?(?: LAS?)?(?: (?:TARJETAS?|VISA|MASTERCARD|DE|CREDITO))+[ \d*.X/-]*$"
                          r"|CREDIT ?CARD (?:PAYMENT|BILL|AUTOPAY)\b|KREDITKARTENABRECHNUNG\b)")


def _strip_prefixes(texto: str) -> str:
    texto = _CON_TARJETA.sub("", texto)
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


def _sin_codigo(texto: str) -> str:
    """Para cuando todo lleva dígitos: «AEROLINEA9XX8YY» → «AEROLINEA», el nombre pegado a su localizador."""
    return " ".join(m[1] for t in re.sub(r"[^A-Z0-9 ]+", " ", texto).split() if (m := re.match(r"\d*([A-Z]{5,})", t)))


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

# Destino que se escribe en el concepto al enviarse dinero a uno mismo (o al recibirlo: la venta de BTC): separa lo que va
# a cada sitio aunque la otra parte sea la misma. Lista cerrada: el resto del concepto es texto libre y no entra en la clave.
_DESTINO = re.compile(r"\bCONCEPTO\b.*?\b(BTC|BITCOIN|OPENBANK|MYINVESTOR|INDEXA|TRADE REPUBLIC|REVOLUT|DEGIRO|BINANCE|COINBASE)\b")

# Lo mismo con lo que alguien te devuelve porque lo adelantaste tú (la empresa, los viajes): no es la nómina que también paga.
# Una factura va aparte de los gastos: puede ser un reembolso o lo que cobra un autónomo.
_MOTIVO = re.compile(r"\bCONCEPTO\b.*?\b(?:(GASTOS|DESPLAZAMIENTOS?|DESPLAZAMENTOS?|DESPRAZAMENTOS?|DIETAS?|KILOMETRAJE|REEMBOLSO)|FACTURA|FTRA|FRA)\b")

# De qué va un Bizum según la nota de quien lo manda, para que lo que te devuelven de una cena reste de Restaurantes. Vocabulario cerrado y
# de palabras enteras: en la clave entra el tema (una de estas palabras), nunca la nota ni el nombre. Precisión antes que cantidad: lo que
# puede ser varias cosas («casa», «gas», «coche», «cumple», «Luz» a secas, «alquiler» si te lo pagan a ti) se queda fuera y la clave va sin tema.
# La categoría de cada tema está en bizum.yaml.
_MESES = "ENERO|FEBRERO|MARZO|ABRIL|MAYO|JUNIO|JULIO|AGOSTO|SEPTIEMBRE|OCTUBRE|NOVIEMBRE|DICIEMBRE"
_CONSUMO = [(tema, re.compile(rf"\b(?:{palabras})\b")) for tema, palabras in (
    ("VIAJE", r"VIAJES?|VIAJECITO|VIAXES?|TRIP|HOTEL(?:ES)?|HOSTAL|HOSTEL|ALBERGUE|AIRBNB|BOOKING|ALOJAMIENTO|ALOXAMENTO|CASA RURAL|CAMPING|VUELOS?|"
              r"VOOS?|AVION|FLIGHTS?|FERRY|CRUCERO|ESCAPADA|VACACIONES|VACACIONS|HOLIDAYS?"),
    ("REGALO", r"(?<!TARJETA )REGAL(?:IT)?OS?|REGALAZO|AGASALLOS?|GIFTS?|AMIGO INVISIBLE"),
    ("RESTAURANTES", r"CENAS?|CENITAS?|CENAZA|CEAS?|(?<!COMPRA )(?<!COMPRA DE )COMIDAS?(?! (?:DEL? |PARA )?(?:EL |LA |LOS )?(?:PERR|GAT))|COMIDITAS?|COMDIA|"
                     r"XANTAR(?:ES)?|ALMUERZOS?|MERIENDAS?|MERENDAS?|DESAYUNOS?|ALMORZOS?|BRUNCH|DINNER|LUNCH|BREAKFAST|DRINKS|BEERS?|COFFEE|"
                     r"RESTAURANTES?|BAR|BARES|TAPAS|TAPITAS|TAPEO|PINCHOS|PINTXOS|RACIONES|(?<!PUNTA )CANAS?|CANITAS?|CERVEZAS?|CERBEZAS?|CERVECITAS?|"
                     r"CERVES?|BIRRAS?|BIRRITAS?|COPAS|COPITAS?|VERMUT?S?|VERMUTS|VINITOS?|CAFES?|CAFELITOS?|CAFETITOS?|PIZZAS?|SUSHI|BURGERS?|"
                     r"HAMBURGUESAS?|KEBABS?|MC ?DONALDS?|MCDO|TELEPIZZA|GLOVO|JUST ?EAT|UBER ?EATS|BOCATAS?|BOCADILLOS?|HELADOS?|XEADOS?|CHURROS|"
                     r"PAELLA|BARBACOA|BBQ|CHURRASCO|FURANCHO"),
    ("SUPERMERCADO", r"SUPERMERCADO|SUPERMARKET|GROCERIES|MERCADONA|LIDL|ALDI|EROSKI|CARREFOUR|GADIS|FROIZ|(?:AL|DEL|EL|COMPRA) SUPER|"
                     r"COMPRA (?:DE LA |DE )?(?:SEMANAL|SEMANA|COMIDA)"),
    ("GASOLINA", r"GASOLINA|GASOLINERA|GASOFA|GASOLINITA|GASOIL|GASOLEO|DIESEL|PETROL"),
    ("TRANSPORTE", r"PEAJES?|PEAXES?|TAXIS?|UBER(?! ?EATS)|CABIFY|BOLT|BLA ?BLA ?CAR|PARKING|APARCAMIENTO|APARCAMENTO|AUTOBUS(?:ES)?|BUS|TREN|TRENES|"
                   r"TRAIN|METRO|RENFE|AVE"),
    ("DEPORTE", r"PADEL|FUTBOL|FUTBITO|FUTSAL|TENIS|BALONCESTO|BASKET|GYM|GIMNASIO|XIMNASIO|YOGA|PILATES|ZUMBA|SPINNING|SURF|ESQUI|FORFAIT|NATACION|PISCINA"),
    ("OCIO", r"ENTRADAS|CINE|PELI|CONCIERTOS?|CONCERTOS?|CONCERT|CINEMA|TEATRO|MUSEO|FESTIVAL|FESTI|BOLOS|BOLERA|KARTS?|ESCAPE ?ROOM|PAINTBALL"),
    ("SUSCRIPCION", r"SUSCRIPCION(?:ES)?|SUBSCRICION|SUBSCRIPTION|NETFLIX|SPOTIFY|ESPOTIFY|SPOTIFI|SPOTI|SPOTY|HBO|DISNEY(?! ?(?:PARIS|LAND|WORLD))|DAZN|"
                    r"FILMIN|YOUTUBE|AMAZON PRIME|PRIME VIDEO"),
    ("HOGAR", rf"INTERNET|WIFI|FIBRA|BUTANO|SUMINISTROS|(?:RECIBOS?|FACTURAS?) (?:DEL? )?(?:LA |EL )?(?:LUZ|AGUA|AUGA|GAS)|"
              rf"(?:LUZ|AGUA|AUGA|GAS) (?:Y |E )?(?:LA |EL )?(?:LUZ|AGUA|AUGA|GAS)|^LUZ(?: (?:DE )?(?:{_MESES}|\d+))+$"),
    ("SALUD", r"FARMACIA|MEDICINAS?|MEDICAMENTOS?|MENCINAS?|DENTISTA|FISIO|FISIOTERAPEUTA|MEDICO|PSICOLOG[OA]|PHARMACY"),
    ("COMPRAS", r"AMAZON(?! PRIME)|ALIEXPRESS|SHEIN|IKEA"),
)]
_INGRESO = [(tema, re.compile(regex)) for tema, regex in (
    ("CLASES", r"\bCLASES\b|^(?:(?:PAGO|POR|LA|DE|UNA|TU|BONO|\d+)(?: |$))*CLASE\b|\bCLASE PARTICULAR\b|\bCLASECITAS?\b|\bLECCION(?:ES)?\b|\bLESSONS?\b|"
               r"\bTUTORIAS?\b|\bTUTORING\b|\bMATES\b|\bMATEMATICAS\b"),
    ("VENTA", r"\bWALLAPOP\b|\bWALLA\b|\bVINTED\b|\bMILANUNCIOS\b|^VENTA\b"),
    ("TRABAJO", r"^(?:(?:PAGO|POR|DEL?|EL|LOS|TU)(?: |$))*TRABAJOS?\b|\bHONORARIOS\b|\bSUELDO\b|\bSALARIO\b|\bBABYSITTING\b"),
)]
# Con esto al lado, «clases» o «trabajo» ya no dicen que sea un ingreso (la lotería del trabajo), y un regalo puede ser para ti.
_COMPARTIDO = re.compile(r"\b(?:LOTERIA|DECIMOS?|PORRA|FIESTA|FESTA|BOTE|CUMPLE|EXCURSION|ORLA|MITAD|MEDIAS|PARTE|GASTOS?|DEBO|DEBIA|DEUDA|DEVOLUCION|"
                         r"DEVUELVO|REEMBOLSO|PRESTAMO|PRESTASTE|MATERIAL|LIBROS?|FOTOCOPIAS)\b")
_FELICITA = re.compile(r"\b(?:FELIZ|FELICIDADES|PARABENS|HAPPY|ENHORABUENA|(?:TU|MI) REGAL(?:IT)?O)\b")
_NOTA_BIZUM = re.compile(r"^(?:DEVOLUCION |ANULACION )?(?:DE )?BIZUM\b.*?(?:\bCONCEPTO\b|(?<= ENVIADO)\s?:|(?<= RECIBIDO)\s?:)(.*)")
TEMAS_BIZUM = (*(t for t, _ in _CONSUMO), "ALQUILER", *(t for t, _ in _INGRESO))
_CON_TEMA = re.compile(rf"(?:DEVOLUCION )?BIZUM (?:ENVIADO|RECIBIDO) (?:{'|'.join(TEMAS_BIZUM)})")


def nota_bizum(concept: str) -> str:
    """Lo que escribió quien mandó el Bizum, en mayúsculas y sin signos; '' si no puso nada o no es un Bizum entre personas."""
    m = _NOTA_BIZUM.match(re.sub(r"\s+", " ", _upper_sin_acentos(concept or "")).strip())
    nota = " ".join(re.sub(r"[^A-Z0-9 ]+", " ", m[1]).split()) if m else ""
    return "" if nota == "SIN CONCEPTO" else nota


def con_tema(clave: str) -> bool:
    """La clave es de un Bizum cuya nota dice de qué va."""
    return _CON_TEMA.fullmatch(clave) is not None


def _tema(concept: str, recibido: bool) -> str:
    """' RESTAURANTES': de qué va un Bizum, o '' si la nota no lo deja claro. Dos temas a la vez no lo dejan claro, salvo lo que abarca a lo demás
    (la cena de un viaje es del viaje). En uno recibido, tampoco si puede ser a la vez un ingreso y algo compartido."""
    nota = nota_bizum(concept)
    if not nota:
        return ""
    nota = re.sub(r"([A-Z])\1{2,}", r"\1", nota)  # «CENAAAA»
    consumo = {t for t, r in _CONSUMO if r.search(nota)}
    ingreso = {t for t, r in _INGRESO if r.search(nota)}
    if not recibido:
        ingreso &= {"CLASES"}  # las que pagas tú
        if not consumo and re.search(rf"\bALQUILER(?= (?:DEL? )?(?:PISO|CASA|HABITACION|{_MESES})\b|$)", nota):
            return " ALQUILER"
    if ingreso:
        return f" {min(ingreso)}" if len(ingreso) == 1 and not consumo and not _COMPARTIDO.search(nota) else ""
    for abarca, demas in (("VIAJE", consumo), ("REGALO", consumo), ("GASOLINA", {"TRANSPORTE"}), ("DEPORTE", {"OCIO"})):
        if abarca in consumo:
            consumo = consumo - demas | {abarca}
    if len(consumo) != 1 or (recibido and "REGALO" in consumo and _FELICITA.search(nota)):
        return ""
    return f" {min(consumo)}"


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


# Acciones y ETF en bolsa: «COMPRA 7,00 AC.EMPRESA,S.A. CONTRATO …», «VENTA 2,00 ETF.NOMBRE EN MERCADOS EXTRANJEROS …».
# Compra y venta comparten clave: es la misma inversión.
_BOLSA = re.compile(r"^(COMPRA|VENTA) ([\d.]+,\d+) (AC|ETF)\. ?(.+?)(?=,| EN MERCADOS?\b| CONTRATO\b|$)")


def titulos(concept: str) -> float | None:
    """Cuántas acciones o participaciones se compran (en positivo) o se venden; None si no es una orden de bolsa."""
    m = _BOLSA.match(re.sub(r"\s+", " ", _upper_sin_acentos(concept)).strip())
    return float(m[2].replace(".", "").replace(",", ".")) * (1 if m[1] == "COMPRA" else -1) if m else None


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


# Un tramo de autopista: «COMPRA EN ALDEA -VILLA NUEVA 10:00», «COMPRA ALDEA-VILLA NUEVA 10:00, CUENCA, TARJETA …».
_TRAMO = re.compile(r"^[^,]*-[^,]*\d\d:\d\d(?=,|$)")


def _family_key(texto: str, original: str) -> str | None:
    """Claves fijas para familias estructurales del banco."""
    if original.startswith("COMPRA") and _TRAMO.match(texto):
        return PEAJE
    if texto.startswith("TRANSFERENCIA"):
        # Hacienda conserva su clave única (la regla de AEAT casa con ella)
        sufijo = " AEAT" if _AEAT.search(original) else _party_code(texto)
        if "HUCHA" in texto:
            return "TRASPASO HUCHA"
        m = _DESTINO.search(original)
        destino = f" {m.group(1)}".replace("BITCOIN", "BTC") if m else ""
        sentido = "A" if "A FAVOR DE" in texto or texto.startswith("TRANSFERENCIA ENVIADA") else "DE"
        if sentido == "DE" and not destino and (m := _MOTIVO.search(original)):
            destino = " GASTOS" if m[1] else " FACTURA"
        return f"TRANSFERENCIA {sentido} PARTICULAR{sufijo}{destino}"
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
            return "BIZUM ENVIADO" + _tema(original, False)
        if resto.startswith("DE ") or resto.startswith("RECIBIDO"):
            return "BIZUM RECIBIDO" + _tema(original, True)
        return "BIZUM ENVIADO" + _tema(original, False)
    if texto.startswith("LIQUIDACION") and "TARJETAS DE CREDITO" in texto:
        # el Santander liquida la tarjeta del Vía-T igual que las demás; su contrato es del producto 532
        return "LIQUIDACION DE TELEPEAJE" if re.search(r"CONTRATO \d{4} \d{4} 532 ", texto) else "LIQUIDACION DE TARJETAS DE CREDITO"
    if _LIQUIDACION.match(original):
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
    for marker in _DEVOLUCION:
        if texto.startswith(marker):
            devolucion = True
            texto = texto[len(marker) :].strip()
            break

    if re.search(r"\bNOMINA\b", original) and not devolucion:
        return "NOMINA"

    persona = _person_key(texto)
    if persona:
        return _con_devolucion(persona, devolucion)

    if m := _BOLSA.match(texto):
        return _con_devolucion(f"{'ACCIONES' if m[3] == 'AC' else 'ETF'} {_tokeniza(m[4])}".strip(), devolucion)

    op = operation_type(original)
    texto = _strip_prefixes(texto)
    if not texto:
        return _con_devolucion("SIN CLAVE", devolucion)

    clave = _family_key(texto, original)
    if clave is None:
        cabeza = _primera_clave_de(texto)
        clave = _tokeniza(cabeza) or _sin_codigo(cabeza) or FALLBACK_KEY
        # un recibo o ingreso a nombre de una persona (el casero, una clase particular): fuera el nombre.
        # Las compras con tarjeta son comercios; si parecen persona, solo se evita buscarlas fuera.
        if op != "compra con tarjeta" and looks_like_person(clave.split()):
            clave = "PARTICULAR" + _code_for(clave)
        clave = _FORMA_JURIDICA.sub("", clave)
    return _con_devolucion(clave, devolucion)


def repite(concept: str, clave: str) -> bool:
    """El concepto del banco no dice nada que no diga ya la clave: «PAGO MOVIL EN MERCADONA TOLEDO». De una nómina, un Bizum, una
    transferencia o un cajero sí lo dice (quién, para qué o dónde): su clave es la misma para todos. Y también lo que alguien haya
    escrito detrás de «CONCEPTO» («derrama del ascensor»)."""
    original = re.sub(r"\s+", " ", _upper_sin_acentos(concept or "")).strip()
    texto = _strip_prefixes(original)
    return (bool(clave) and clave != "NOMINA" and _family_key(texto, original) is None and _tokeniza(texto).startswith(clave)
            and not re.search(r"\bCONCEPTO\b.*[A-Z]{3}", texto))


def _con_devolucion(clave: str, devolucion: bool) -> str:
    return f"DEVOLUCION {clave}" if devolucion else clave
