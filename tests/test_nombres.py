"""Los nombres de comercio, tal como se leen en la app: la clave del banco no cambia."""

import pytest

from moooney.categorize.normalize import repite
from moooney.nombres import legible, legible_al_principio


@pytest.mark.parametrize(("clave", "se_lee"), [
    ("PIZZERIA LUNA", "Pizzería Luna"),
    ("BIZUM ENVIADO", "Bizum enviado"),
    ("LIBRERIA PAPEL Y TINTA", "Librería Papel y Tinta"),
    ("LIQUIDACION DE TARJETAS DE CREDITO", "Liquidación de tarjetas de crédito"),
    ("IBERIA", "Iberia"),
    ("TIENDA RARA XYZ", "Tienda Rara XYZ"),       # un código sin vocales no es una palabra
    ("PARTICULAR ABCD", "Particular ABCD"),       # el código que sustituye a una persona no se toca
    ("PAGOS LUNA S A R L ET CIE S C A", "Pagos Luna S.A.R.L. et Cie S.C.A."),
    ("TALLERES SOL S L", "Talleres Sol S.L."),
    ("Fondo que ya venía escrito", "Fondo que ya venía escrito"),
    ("", ""), (None, ""),
])
def test_legible(clave, se_lee):
    assert legible(clave) == se_lee


def test_en_un_aviso_solo_cambia_el_nombre():
    assert legible_al_principio("PIZZERIA LUNA: 31,00 € el 8 oct, dos veces") == "Pizzería Luna: 31,00 € el 8 oct, dos veces"
    assert legible_al_principio("Has gastado de más en Ocio") == "Has gastado de más en Ocio"


@pytest.mark.parametrize(("concepto", "clave", "sobra"), [
    ("PAGO MOVIL EN MERCADONA", "MERCADONA", True),
    ("TRASPASO A HUCHA VACACIONES", "TRASPASO HUCHA", False),
    ("BIZUM ENVIADO: CENA", "BIZUM ENVIADO", False),  # la nota y la persona no están en la clave
    ("BIZUM RECIBIDO DE LUIS", "BIZUM RECIBIDO", False),
    ("RETIRADA DE EFECTIVO EN CAJERO CALLE MAYOR", "RETIRADA DE EFECTIVO EN CAJERO", False),
    ("RECIBO COMUNIDAD PROPIETARIOS, CONCEPTO DERRAMA ASCENSOR", "COMUNIDAD PROPIETARIOS", False),
    ("RECIBO COMUNIDAD PROPIETARIOS, CONCEPTO 000123, REF 45", "COMUNIDAD PROPIETARIOS", False),
    ("PAGO MOVIL EN MERCADONA", None, False),  # recién importado, sin clasificar
])
def test_el_concepto_solo_se_repite_si_anade_algo(concepto, clave, sobra):
    assert repite(concepto, clave) is sobra
