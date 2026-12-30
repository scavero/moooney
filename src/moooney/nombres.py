"""Los nombres de comercio tal como se leen.

La clave (`concept_clean`) va en mayúsculas y sin tildes porque así escribe el banco y así se compara. Aquí se pone como la escribiría
una persona, solo para enseñarla: «PIZZERIA LUNA» → «Pizzería Luna», «BIZUM ENVIADO» → «Bizum enviado»."""

import re
from functools import lru_cache

from moooney.categorize.taxonomy import TILDES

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


@lru_cache(maxsize=4096)
def legible(clave: str | None) -> str:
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
