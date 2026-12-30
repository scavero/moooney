"""La normalización debe colapsar variantes y borrar nombres de personas."""

import re

from moooney.categorize.normalize import clean_concept, titulos
from moooney.enrich.query import build_fund_query, build_query


def test_misma_tienda_distinto_terminal_misma_clave():
    a = "PAGO MOVIL EN SUPERMERCADOS LA ESQUINA, ALCAÑIZ, O ES, TARJ. :*0081 0000 0000 1234"
    b = "PAGO MOVIL EN SUPERMERCADOS LA ESQUINA, ALCAÑIZ, TARJ. :*0081 0000 0000 9876"
    assert clean_concept(a) == clean_concept(b) == "SUPERMERCADOS LA ESQUINA"


def test_compra_por_internet_con_pan_y_comision():
    a = "COMPRA ZAPATOS EL BUEN ANDAR, MADRID, TARJETA 4000000000000002 , COMISION 0,00"
    b = "COMPRA ZAPATOS EL BUEN ANDAR, MADRID, TARJETA 4111111111111111 , COMISION 1,50"
    assert clean_concept(a) == clean_concept(b) == "ZAPATOS EL BUEN ANDAR"


def test_recibo_domiciliado_corta_el_concepto():
    # El marcador RECIBO introduce datos del adeudo (mandato, referencia), no el comercio.
    a = "SUPERMERCADOS LA ESQUINA RECIBO DIRECTO 12/2026 MANDATO 5ZF000"
    b = "SUPERMERCADOS LA ESQUINA RECIBO DOMICILIADO REF 00987"
    assert clean_concept(a) == clean_concept(b) == "SUPERMERCADOS LA ESQUINA"


def test_bizum_sin_nombre_de_persona():
    assert clean_concept("BIZUM A FAVOR DE Ana Ficticia Inventada CONCEPTO: CENA") == "BIZUM ENVIADO RESTAURANTES"
    assert clean_concept("BIZUM DE María Do Val Río CONCEPTO: BIEN") == "BIZUM RECIBIDO"


def test_bizum_a_comercio_conserva_comercio():
    assert clean_concept("COMPRA BIZUM PIZZERIA EL HORNO CONCEPTO: CENA") == (
        "BIZUM ENVIADO PIZZERIA EL HORNO"
    )


def test_transferencia_a_particular_sin_nombre():
    a = "TRANSFERENCIA A FAVOR DE Laura Vidal Gómez CONCEPTO: FIESTA"
    # cada destinatario tiene su clave (cuatro letras), sin que el nombre aparezca en ella
    ka = clean_concept(a)
    assert re.fullmatch(r"TRANSFERENCIA A PARTICULAR [A-Z]{4}", ka) and "LAURA" not in ka and "VIDAL" not in ka
    assert clean_concept("TRANSFERENCIA INMEDIATA A FAVOR DE laura vidal gomez CONCEPTO alquiler 11/2026") == ka
    assert clean_concept("TRANSFERENCIA A FAVOR DE Otra Persona Inventada CONCEPTO: FIESTA") != ka
    assert clean_concept("TRANSFERENCIA ENVIADA algo sin destinatario claro") == "TRANSFERENCIA A PARTICULAR"
    b = "TRANSFERENCIA DE Juan Gómez López, . CONCEPTO DEVOLUCION FIESTA"
    assert re.fullmatch(r"TRANSFERENCIA DE PARTICULAR [A-Z]{4}", clean_concept(b))


def test_transferencia_a_uno_mismo_se_separa_por_destino():
    base = "TRANSFERENCIA A FAVOR DE Yo Mismo Ficticio CONCEPTO: "
    k = clean_concept(base + "GASTOS")
    assert clean_concept(base + "BTC MENSUAL") == clean_concept(base + "compra bitcoin") == k + " BTC"
    assert clean_concept(base + "AHORRO OPENBANK") == k + " OPENBANK"
    assert clean_concept("TRANSFERENCIA A FAVOR DE Openbank Inventado CONCEPTO: GASTOS").count("OPENBANK") == 0
    de = clean_concept("TRANSFERENCIA DE Yo Mismo Ficticio, CONCEPTO VUELTA")  # y al volver: vender BTC no es sacar de la hucha
    assert clean_concept("TRANSFERENCIA INMEDIATA DE Yo Mismo Ficticio, CONCEPTO BTC") == de + " BTC" != de
    for q in (build_fund_query, build_query):  # el código de una persona no se busca fuera
        assert q(k + " OPENBANK") is None and q(k + " BTC") is None


def test_devolucion_de_hacienda_identificable():
    a = "TRANSFERENCIA DE DEVOLUCIONES TRIBUTARIAS, AGENCIA ESTATAL AEAT, CONCEPTO BORRADOR"
    assert clean_concept(a) == "TRANSFERENCIA DE PARTICULAR AEAT"


def test_nomina_aunque_venga_en_transferencia():
    a = "TRANSFERENCIA DE Empresa Ejemplo Sociedad Limitada CONCEPTO ABONO NOMINA 01/2025"
    assert clean_concept(a) == "NOMINA"


def test_traspasos_a_hucha_colapsan():
    a = "TRASPASO: AHORRO HUCHA OBJETIVO: LETRAS PEQUENAS"
    b = "TRANSFERENCIA A FAVOR DE Uno Dos Tres CONCEPTO AHORRO HUCHA OBJETIVO: VIAJE"
    assert clean_concept(a) == clean_concept(b) == "TRASPASO HUCHA"
    assert clean_concept("TRASPASO: CUENTA REMUNERADA 123") == "TRASPASO INTERNO"


def test_liquidacion_tarjeta_y_efectivo():
    a = "LIQUIDACION DE LAS TARJETAS DE CREDITO DEL CONTRATO 0000 2222 333 0004444 1"
    assert clean_concept(a) == "LIQUIDACION DE TARJETAS DE CREDITO"
    b = (
        "RETIRADA DE EFECTIVO EN CAJERO AUTOMATICO 1234 EL 05/01/2025 A LAS 20:15"
        "..PAN:4000000000000002"
    )
    assert clean_concept(b) == "RETIRADA DE EFECTIVO EN CAJERO"


def test_anulacion_es_una_devolucion():
    assert clean_concept("ANULACION PAGO MOVIL EN O FAROL, ALCAÑIZ ES, TARJ. :*1") == "DEVOLUCION O FAROL"
    assert clean_concept("ANULACION DE COMPRA EN TIENDA FICTICIA, TOLEDO") == "DEVOLUCION TIENDA FICTICIA"
    assert clean_concept("DEVOLUCION DEPORTES FICTICIOS, TOLEDO") == "DEVOLUCION DEPORTES FICTICIOS"


def test_devolucion_conserva_prefijo_y_comercio():
    a = "DEVOLUCION PAGO MOVIL EN LIBROS LA LTRA, SAN LORENZO DE ABAJO, TARJ. :*0081 2"
    assert clean_concept(a) == "DEVOLUCION LIBROS LA LTRA"


def test_acciones_y_etf_llevan_el_nombre_del_valor():
    a = "COMPRA 7,00 AC.EMPRESA INVENTADA,S.A. CONTRATO 0049 0000 40 00000001"
    b = "VENTA 1.250,00 ETF.FONDO DEL AIRE EN MERCADOS EXTRANJEROS CONTRATO 0049 0000 40 00000001"
    assert clean_concept(a) == "ACCIONES EMPRESA INVENTADA" and titulos(a) == 7
    assert clean_concept(b) == clean_concept(b.replace("VENTA", "COMPRA")) == "ETF FONDO DEL AIRE" and titulos(b) == -1250
    assert titulos("COMPRA EN TIENDA FICTICIA, TOLEDO") is None


def test_un_nombre_pegado_a_su_codigo_no_se_pierde():
    assert clean_concept("COMPRA EN AEROLINEA9XX8YY") == "AEROLINEA"
    assert clean_concept("TRANSACCION CONTACTLESS EN 12PASTELITOS, CUENCA, TARJ. :*0081") == "PASTELITOS"
    assert clean_concept("COMPRA B7, CUENCA, TARJETA 1234") == clean_concept("PAGO MOVIL EN 99999, CUENCA") == "SIN CLAVE"


def test_los_peajes_van_juntos_sea_cual_sea_el_tramo():
    for c in ("COMPRA EN ALDEA -VILLA NUEVA 10:00", "COMPRA VILLA NUEVA-ALDEA 20:30, CUENCA, TARJETA 1234", "COMPRA EN ... -ALDEA 22:00",
              "COMPRA EN VILLA NUEVA N-ALDEA DO10:30"):
        assert clean_concept(c) == "PEAJE DE AUTOPISTA"
    assert clean_concept("COMPRA EN BAR-CAFE A ALDEA, CUENCA") == "BAR CAFE A ALDEA"


def test_la_liquidacion_del_telepeaje_no_es_la_de_la_tarjeta():
    c = "LIQUIDACION DE LAS TARJETAS DE CREDITO DEL CONTRATO 0049 0000 {} 0001234"
    assert clean_concept(c.format("532")) == "LIQUIDACION DE TELEPEAJE"
    assert clean_concept(c.format("502")) == "LIQUIDACION DE TARJETAS DE CREDITO"


def test_wallet_y_telefonica_son_la_forma_de_pagar():
    assert clean_concept("COMPRA WALLET SANTANDER EN TIENDA FICTICIA, CUENCA") == "TIENDA FICTICIA"
    assert clean_concept("COMPRA TELEFONICA EN TIENDA FICTICIA, CUENCA") == "TIENDA FICTICIA"


def test_vacio_y_ruido():
    assert clean_concept("") == "SIN CLAVE"
    assert clean_concept("   ") == "SIN CLAVE"
    assert clean_concept("COMPRA") == "SIN CLAVE"


def test_acentos_y_mayusculas_no_rompen_la_clave():
    a = "pago móvil en A Casa do Sol, Alcañiz, ES, TARJ. :*0081 1"
    b = "PAGO MOVIL EN A CASA DO MEL, TOLEDO, ES, TARJ. :*0081 2"
    assert clean_concept(a) == "A CASA DO SOL"
    assert clean_concept(b) == "A CASA DO MEL"


def test_prefijos_contactless_y_procesadores_de_pago():
    assert clean_concept("TRANSACCION CONTACTLESS EN TASCA DEL RIO TOLEDO") == "TASCA DEL RIO TOLEDO"
    assert clean_concept("SUMUP LA TABERNA TA") == "LA TABERNA TA"
    assert clean_concept("ZETTLE BAR PEPE") == "BAR PEPE"


def test_marcador_al_principio_no_deja_la_clave_vacia():
    assert clean_concept("COMISION MANTENIMIENTO CUENTA") == "COMISION MANTENIMIENTO CUENTA"
    assert clean_concept("COMISION DE MANTENIMIENTO") == "COMISION DE MANTENIMIENTO"
    # en medio sigue cortando: el comercio es lo de antes
    assert clean_concept("TIENDA FALSA TARJETA 1234") == "TIENDA FALSA"
