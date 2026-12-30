"""Los nombres de comercio tal como se leen.

La clave (`concept_clean`) va en mayúsculas y sin tildes porque así escribe el banco y así se compara. Aquí se pone como la escribiría
una persona, solo para enseñarla: «PIZZERIA LUNA» → «Pizzería Luna», «BIZUM ENVIADO» → «Bizum enviado». Las que no son de un comercio
sino de la propia app (`categorize/normalize.py`) se traducen; el nombre de un comercio, nunca."""

import re
from functools import lru_cache

from moooney.categorize.normalize import con_tema
from moooney.categorize.taxonomy import TILDES
from moooney.idioma import CASTELLANO, N_, _, actual

_MENUDAS = set("a al ao da das de del do dos e el en et la las los o os para por y".split())
# lo que escribe el banco, no el nombre de nadie: va en minúscula salvo al principio
_DEL_BANCO = set("""abono alquiler autopista cajero clave comision credito cuenta debito devolucion efectivo enviado factura gastos hucha ingreso
    interno liquidacion mantenimiento mensual particular piso recibido recibo seguro suscripcion tarjeta tarjetas telepeaje transferencia""".split())
_SIGLAS = set("AEAT ATM AXA BBVA DGT ETF ING ITV IVA OCU SA SAU SLU SAS TGSS UNED USA VPN".split())
_TILDES = {**TILDES, "Via": "Vía", "Rio": "Río", "Cafe": "Café", "Movil": "Móvil", "movil": "móvil", "debito": "débito", "Energia": "Energía",
           "Clinica": "Clínica", "Optica": "Óptica", "Vacaciones": "vacaciones", "Musica": "Música", "Autobus": "Autobús", "Jamon": "Jamón",
           "Matricula": "Matrícula", "Vehiculos": "Vehículos", "Meson": "Mesón", "Atlantico": "Atlántico", "Electronica": "Electrónica", "Estacion": "Estación"}
# «-ción», «-sión» y «-ería» llevan tilde siempre, menos en estas
_SIN_TILDE = {"iberia", "feria", "valeria", "materia", "arteria", "siberia", "nigeria", "liberia", "histeria", "bateria"}
# la forma de la sociedad, que el banco escribe sin sus puntos
_SOCIEDAD = re.compile(r"\b(?:S A R L|S C A|S R L|S A U|S L U|S A|S L|B V)\b")
_PALABRA = re.compile(r"[A-ZÁÉÍÓÚÜÑÇ']+")


def _palabra(w: str, primera: bool, codigo: bool) -> str:
    baja = w.lower()
    menuda = not primera and not codigo and (baja in _MENUDAS or baja in _DEL_BANCO)
    if codigo or w in _SIGLAS or (not menuda and len(w) <= 3 and w != "MC" and not re.search(r"[AEIOUÁÉÍÓÚÜ]", w)):
        return w
    if menuda:
        w = baja
    else:
        w = baja[:1].upper() + baja[1:]
    if baja not in _SIN_TILDE:
        w = re.sub(r"([cs])ion$", r"\1ión", re.sub(r"(?<=[a-zñ])eria$", "ería", w))
    return _TILDES.get(w, w)


# Las claves que escribe `clean_concept`, para otros idiomas (en castellano basta con ponerles las tildes).
_PROPIAS = {
    "NOMINA": N_("Nómina"), "TRASPASO HUCHA": N_("Traspaso a la hucha"), "TRASPASO INTERNO": N_("Traspaso interno"),
    "LIQUIDACION DE TARJETAS DE CREDITO": N_("Liquidación de tarjetas de crédito"), "LIQUIDACION DE TELEPEAJE": N_("Liquidación de telepeaje"),
    "RETIRADA DE EFECTIVO EN CAJERO": N_("Retirada de efectivo en cajero"), "INGRESO EN CAJERO": N_("Ingreso en cajero"),
    "PEAJE DE AUTOPISTA": N_("Peaje de autopista"), "SIN CLAVE": N_("Sin clave")}
_CON_ALGO_DETRAS = {
    "BIZUM ENVIADO": N_("Bizum enviado"), "BIZUM RECIBIDO": N_("Bizum recibido"), "TRANSFERENCIA A PARTICULAR": N_("Transferencia a particular"),
    "TRANSFERENCIA DE PARTICULAR": N_("Transferencia de particular"), "PAGO A PARTICULAR": N_("Pago a particular"),
    "ABONO DE PARTICULAR": N_("Abono de particular"), "PARTICULAR": N_("Particular")}
_DE_UN_COMERCIO = {"DEVOLUCION": N_("Devolución de {comercio}"), "ACCIONES": N_("Acciones de {comercio}")}
# de qué va un Bizum según su nota (TEMAS_BIZUM, en normalize.py)
_TEMAS = {
    "VIAJE": N_("viaje"), "REGALO": N_("regalo"), "RESTAURANTES": N_("restaurantes"), "SUPERMERCADO": N_("supermercado"), "GASOLINA": N_("gasolina"),
    "TRANSPORTE": N_("transporte"), "DEPORTE": N_("deporte"), "OCIO": N_("ocio"), "SUSCRIPCION": N_("suscripción"), "HOGAR": N_("hogar"), "SALUD": N_("salud"),
    "COMPRAS": N_("compras"), "ALQUILER": N_("alquiler"), "CLASES": N_("clases"), "VENTA": N_("venta"), "TRABAJO": N_("trabajo")}
_MOTIVOS = {"GASTOS": N_("gastos adelantados"), "FACTURA": N_("factura")}


def _traducida(clave: str) -> str | None:
    """Una clave de la propia app en el idioma puesto, o None si es el nombre de un comercio."""
    if texto := _PROPIAS.get(clave) or _CON_ALGO_DETRAS.get(clave):
        return _(texto)
    base, _sep, resto = clave.partition(" ")
    if resto and base in _DE_UN_COMERCIO:
        return _(_DE_UN_COMERCIO[base], comercio=legible(resto))
    for base, texto in _CON_ALGO_DETRAS.items():
        if clave.startswith(base + " ") and (base != "PARTICULAR" or len(clave) == len("PARTICULAR ABCD")):
            resto = clave.removeprefix(base + " ")
            # detrás de un Bizum va un comercio; detrás de una persona, su código y el motivo
            return f"{_(texto)} " + (_en_castellano(resto) if base.startswith("BIZUM") else " ".join(_(_MOTIVOS[t]) if t in _MOTIVOS else t for t in resto.split()))
    return None


def legible(clave: str | None) -> str:
    """Una clave tal como se lee, en el idioma de la página."""
    if clave and "BIZUM" in clave and con_tema(clave):  # «Bizum recibido: restaurantes»
        base, _sep, tema = clave.rpartition(" ")
        return f"{legible(base)}: {_(_TEMAS[tema])}"
    return (_traducida(clave) if clave and actual() != CASTELLANO else None) or _en_castellano(clave)


@lru_cache(maxsize=4096)
def _en_castellano(clave: str | None) -> str:
    """Lo que ya trae minúsculas se deja como está: no viene del banco. El código de cuatro letras de un particular, tampoco se toca."""
    if not clave or clave != clave.upper():
        return clave or ""
    tokens, out = _SOCIEDAD.sub(lambda m: m[0].replace(" ", ".") + ".", clave).split(" "), []
    for i, t in enumerate(tokens):
        codigo = i > 0 and tokens[i - 1] == "PARTICULAR" and len(t) == 4
        # las menudas («de», «y») solo lo son sueltas: en «E.LECLERC» la E es parte del nombre
        out.append(_PALABRA.sub(lambda m, t=t, i=i, c=codigo: _palabra(m[0], i == 0 or m[0] != t, c), t))
    return " ".join(out)


def legible_al_principio(texto: str) -> str:
    """Un aviso guardado empieza por la clave: «PIZZERIA LUNA: 31,00 €…»."""
    clave, dos_puntos, resto = texto.partition(":")
    return legible(clave) + dos_puntos + resto
