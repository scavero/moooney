"""Los nombres de comercio, tal como se leen en la app: la clave del banco no cambia."""

import pytest

from moooney import idioma
from moooney.categorize.normalize import clean_concept, repite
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


@pytest.mark.parametrize(("clave", "se_lee"), [
    ("NOMINA", "Salary"),
    ("BIZUM ENVIADO", "Bizum sent"),
    ("BIZUM ENVIADO PIZZERIA LUNA", "Bizum sent Pizzería Luna"),
    ("DEVOLUCION PIZZERIA LUNA", "Pizzería Luna (refund)"),
    ("DEVOLUCION BIZUM ENVIADO", "Bizum sent (refund)"),
    ("LIQUIDACION DE TARJETAS DE CREDITO", "Credit card bill"),
    ("TRANSFERENCIA DE PARTICULAR NOMI GASTOS", "Transfer from a person NOMI expenses"),
    ("PARTICULAR ABCD", "Person ABCD"),
    ("PARTICULAR MODAS SOL", "Particular Modas Sol"),  # un comercio que se llama así
    ("EFECTIVO LUNA", "Efectivo Luna"),
    (None, ""),
])
def test_las_claves_de_la_propia_app_se_traducen_y_los_comercios_no(clave, se_lee, monkeypatch):
    en_castellano = legible(clave)
    monkeypatch.setenv(idioma.VARIABLE, "en")
    assert legible(clave) == se_lee
    monkeypatch.setenv(idioma.VARIABLE, "es")
    assert legible(clave) == en_castellano


def test_en_ingles_no_queda_ninguna_clave_propia_sin_traducir(monkeypatch):
    conceptos = ["NOMINA EMPRESA", "TRASPASO A HUCHA", "TRASPASO", "BIZUM DE LUIS", "BIZUM A FAVOR DE LUIS", "TRANSFERENCIA DE LUIS", "TRANSFERENCIA A FAVOR DE LUIS",
                 "PAGO A LUIS PEREZ", "ABONO DE LUIS PEREZ", "RECIBO LUIS PEREZ", "LIQUIDACION DE LAS TARJETAS DE CREDITO DEL CONTRATO 1", "CARGO TARJETA VISA 1234", "REINTEGRO",
                 "INGRESO EN CAJERO", "COMPRA EN ALDEA -VILLA NUEVA 10:00", "1234", "DEVOLUCION COMPRA EN ZARA", "COMPRA 7,00 AC.EMPRESA,S.A. CONTRATO 1"]
    antes = {c: legible(clean_concept(c)) for c in conceptos}
    monkeypatch.setenv(idioma.VARIABLE, "en")
    assert not {c: antes[c] for c in conceptos if legible(clean_concept(c)) == antes[c]}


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


def test_el_tema_de_un_bizum_se_lee_en_los_dos_idiomas():
    from moooney.categorize.normalize import TEMAS_BIZUM
    from moooney.nombres import _TEMAS

    assert set(_TEMAS) == set(TEMAS_BIZUM)
    assert legible("BIZUM RECIBIDO RESTAURANTES") == "Bizum recibido: restaurantes"
    with idioma.escribe_en("en"):
        assert legible("BIZUM RECIBIDO RESTAURANTES") == "Bizum received: eating out"
        assert legible("BIZUM ENVIADO PIZZERIA LUNA") == "Bizum sent Pizzería Luna"
