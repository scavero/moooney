"""El país de cada base: de dónde sale, su IPC y sus reglas de comercios. Movimientos inventados; los índices de precios, los publicados."""

from datetime import date

import pytest
import yaml

from moooney import monedas, pais
from moooney.categorize.normalize import clean_concept
from moooney.categorize.rules import PAISES, load_rules, match_rules
from moooney.categorize.taxonomy import load_taxonomy
from moooney.db import repo
from moooney.ingest.load import ingest_file
from moooney.web import service
from tests.conftest import make_santander_xlsx, make_settings
from tests.test_periods import REPO_CONFIG

HOY = date(2026, 12, 20)
SUPER, REST, FUEL, BUS = ("Alimentacion", "supermercado"), ("Alimentacion", "restaurantes"), ("Transporte", "combustible"), ("Transporte", "transporte publico")
PEAJE, PARKING, TEL, LUZ = ("Transporte", "peajes"), ("Transporte", "parking"), ("Vivienda", "telefonia e internet"), ("Vivienda", "suministros")
FARMACIA, STREAMING, ONLINE, HOGAR = ("Salud", "farmacia"), ("Suscripciones", "streaming"), ("Compras", "online"), ("Compras", "hogar y bricolaje")
TECNO, ROPA = ("Compras", "tecnologia"), ("Compras", "ropa y calzado")

# Lo que vale en cualquiera de ellos
COMUN = {"NETFLIX.COM": STREAMING, "Spotify P0AB12": STREAMING, "AMZN Mktp 2A3BC4": ONLINE, "UBER *TRIP HELP.UBER.COM": BUS, "UBER *EATS": REST,
         "IKEA 412": HOGAR, "MCDONALD'S 1234": REST, "LIDL 0234": SUPER, "RYANAIR 224000": BUS, "AIRBNB * HM1234": ("Ocio", "viajes"), "SHELL 12345": FUEL}
POR_PAIS = {
    "GB": {"TESCO STORES 3297": SUPER, "TESCO PFS 4012": FUEL, "TESCO MOBILE": TEL, "SAINSBURY'S S/MKTS": SUPER, "TFL TRAVEL CH": BUS, "BRITISH GAS": LUZ,
           "THAMES WATER": LUZ, "GIFFGAFF": TEL, "BOOTS UK LTD": FARMACIA, "B&Q 1234": HOGAR, "GREGGS PLC": REST, "WESTMINSTER COUNCIL TAX": ("Impuestos y tasas", "tasas locales")},
    "IE": {"DUNNES STORES CORK": SUPER, "SUPERVALU GALWAY": SUPER, "ELECTRIC IRELAND": LUZ, "BORD GAIS ENERGY": LUZ, "IRISH RAIL": BUS, "EFLOW.IE": PEAJE,
           "APPLEGREEN M1": FUEL, "PENNEYS": ROPA, "WOODIES": HOGAR, "VHI HEALTHCARE": ("Seguros", "salud"), "EIR MOBILE": TEL},
    "FR": {"CARREFOUR CITY": SUPER, "CARREFOUR STATION": FUEL, "E.LECLERC NANTES": SUPER, "MONOPRIX 1234": SUPER, "SNCF INTERNET": BUS, "EDF CLIENTS PARTICULIERS": LUZ,
           "FREE MOBILE": TEL, "ORANGE SA": TEL, "PHARMACIE DU CARREFOUR": FARMACIA, "APRR AUTOROUTE": PEAJE, "CASTORAMA": HOGAR, "FNAC": ONLINE},
    "DE": {"REWE SAGT DANKE 1234": SUPER, "EDEKA MUELLER": SUPER, "ALDI SUED": SUPER, "ALDI TALK": TEL, "ARAL AG": FUEL, "DB VERTRIEB GMBH": BUS, "TELEKOM DEUTSCHLAND GMBH": TEL,
           "VATTENFALL": LUZ, "LÖWEN APOTHEKE": FARMACIA, "HORNBACH": HOGAR, "LIEFERANDO.DE": REST, "PARKHAUS MITTE": PARKING},
    "IT": {"ESSELUNGA": SUPER, "CONAD CITY": SUPER, "TRENITALIA": BUS, "TELEPASS SPA": PEAJE, "ENEL ENERGIA": LUZ, "WINDTRE": TEL, "FASTWEB SPA": TEL, "AGIP 1234": FUEL,
           "FARMACIA CENTRALE": FARMACIA, "UNIEURO": TECNO, "AUTOGRILL": REST},
    "PT": {"PINGO DOCE LISBOA": SUPER, "CONTINENTE BOM DIA": SUPER, "GALP ENERGIA": FUEL, "GALP POWER": LUZ, "EDP COMERCIAL": LUZ, "VIA VERDE": PEAJE, "CP COMBOIOS": BUS,
           "MEO SA": TEL, "FARMACIA CENTRAL": FARMACIA, "WORTEN": TECNO, "EMEL": PARKING},
    "US": {"TRADER JOE'S #123": SUPER, "WHOLEFDS MKT": SUPER, "COSTCO WHSE #0123": SUPER, "COSTCO GAS #0123": FUEL, "CHEVRON 0098": FUEL, "LYFT *RIDE": BUS, "VERIZON WIRELESS": TEL,
           "CVS/PHARMACY #01": FARMACIA, "THE HOME DEPOT #12": HOGAR, "CHIPOTLE 1234": REST, "HULU 877": STREAMING, "GEICO *AUTO": ("Seguros", "otros"), "BEST BUY 0012": TECNO},
}
# Nombres que podrían ser varias cosas: mejor sin categoría que con una equivocada
AMBIGUOS = ["ICELAND TOURS", "ORANGE GROVE CAFE", "FREE CONSULTING", "NEXT LEVEL LTD", "THREE FRIENDS", "BOOTS AND BELTS", "TARGET T", "JOHN LEWIS", "GENERAL LECLERC PARIS",
            "TABAC DU CARREFOUR", "BAR DO CONTINENTE", "INTER CONTINENTE", "OTTO MEIER", "SATURN RINGS", "BAUHAUS MUSEUM", "PENNY LANE BOOKS", "APOTHEKER UND ARZTE", "TIM ROSSI",
            "ATM SERVICES", "CARTAO FIDELIDADE", "MB WAY", "PRIO", "HMRC", "TESCO BANK", "CARREFOUR BANQUE", "UBER ONE", "SEA SHELL HOTEL", "DISNEYLAND", "ZARA SMITH",
            "SUBWAY", "SKY LOUNGE", "CASINO ROYAL", "PARTICULAR ABCD", "INVENTED GROCER"]


def _reglas(codigo):
    return load_rules(REPO_CONFIG / "rules.yaml", load_taxonomy(REPO_CONFIG / "categories.yaml"), codigo)


def _cae(concepto, codigo):
    m = match_rules(clean_concept(f"COMPRA EN {concepto}"), _reglas(codigo))
    return m and (m.category, m.subcategory)


# ---------- reglas ----------


@pytest.mark.parametrize("codigo", POR_PAIS)
def test_un_extracto_de_cada_pais_se_categoriza_con_sus_reglas(tmp_path, codigo):
    """De punta a punta: del fichero del banco a la categoría."""
    settings = make_settings(tmp_path)
    settings.paths.excel_dir.mkdir()
    casos = {**COMUN, **POR_PAIS[codigo], **dict.fromkeys(AMBIGUOS)}
    f = settings.paths.excel_dir / "a.ofx"
    f.write_text(f"OFXHEADER:100\n<OFX><STMTRS><CURDEF>{pais.PAISES[codigo]}<BANKACCTFROM><ACCTID>0001111</BANKACCTFROM><BANKTRANLIST>\n" + "".join(
        f"<STMTTRN><TRNTYPE>POS<DTPOSTED>20260105<TRNAMT>-{i}.00<FITID>{i}<NAME>{c.replace('&', '&amp;')}</STMTTRN>\n" for i, c in enumerate(casos, 1))
        + "<STMTTRN><TRNTYPE>ATM<DTPOSTED>20260105<TRNAMT>-900.00<FITID>900<NAME>HIGH STREET</STMTTRN>\n</BANKTRANLIST></STMTRS></OFX>", encoding="utf-8")
    conn = repo.connect(settings.paths.db_path)
    ingest_file(f, conn, settings)
    with conn:
        pais.pon(conn, codigo)
    service.job_categorize(settings, service.Paths(REPO_CONFIG), lambda _l: None, no_llm=True)
    sale = {r["amount"]: (r["category"], r["subcategory"]) if r["category"] else None
            for r in conn.execute("SELECT amount, category, subcategory FROM transactions")}
    mal = {c: (sale[-i], quiere) for i, (c, quiere) in enumerate(casos.items(), 1) if sale[-i] != quiere}
    assert not mal and sale[-900] == ("Efectivo", "retiradas")
    conn.close()
    monedas.usa(None)


def test_ningun_paquete_categoriza_mal_lo_de_otro():
    otros = {**{c: v for casos in POR_PAIS.values() for c, v in casos.items()}, "MERCADONA": SUPER, "RENFE VIAJEROS": BUS, "IBERDROLA CLIENTES": LUZ, "CEPSA": FUEL}
    mal = {(codigo, c): sale for codigo in [*POR_PAIS, None] for c, quiere in otros.items() if (sale := _cae(c, codigo)) not in (None, quiere)}
    assert not mal


def test_espana_sigue_con_su_fichero_y_nada_mas():
    suyas = [r["pattern"] for r in yaml.safe_load((REPO_CONFIG / "rules.yaml").read_text(encoding="utf-8"))["rules"]]
    assert [r.pattern for r in load_rules(REPO_CONFIG / "rules.yaml", pais="ES")][-len(suyas):] == suyas
    assert _cae("MERCADONA", "ES") == SUPER and _cae("MERCADONA", "GB") is None and _cae("TESCO STORES", "ES") is None


def test_las_reglas_propias_mandan_en_cualquier_pais(tmp_path):
    (tmp_path / "rules.yaml").write_text("rules: []", encoding="utf-8")
    (tmp_path / "rules.local.yaml").write_text("rules:\n  - {pattern: '^TESCO', category: Compras, subcategory: online, flow_type: expense}\n", encoding="utf-8")
    assert match_rules("TESCO STORES", load_rules(tmp_path / "rules.yaml", pais="GB")).category == "Compras"


def test_cada_paquete_es_de_un_pais_de_la_lista():
    assert {f.stem.upper() for f in PAISES.glob("*.yaml")} - {"COMUN"} == set(POR_PAIS) <= set(pais.PAISES)
    assert set(pais.PAISES.values()) <= set(monedas.MONEDAS)


# ---------- de dónde sale el país ----------


def test_el_pais_solo_se_da_por_sabido_si_no_hay_duda(tmp_path):
    assert pais.deduce("santander", "EUR") == pais.deduce("norma43", "EUR") == "ES"
    assert pais.deduce("ofx", "SEK") == "SE" and pais.deduce("otro banco", "GBP") == "GB"
    assert pais.deduce("ofx", "EUR") == pais.deduce("ofx", "USD") == pais.deduce("ofx", "MXN") == ""
    settings = make_settings(tmp_path)
    settings.paths.excel_dir.mkdir()
    conn = repo.connect(settings.paths.db_path)
    assert pais.guardado(conn) is None and pais.sin_ipc(conn) == "falta"
    ingest_file(make_santander_xlsx(settings.paths.excel_dir / "a.xlsx"), conn, settings)
    assert pais.guardado(conn) == "ES" and not pais.sin_ipc(conn)
    with conn:  # una base de antes del ajuste no lleva la fila, y abrirla no la pone
        conn.execute("DELETE FROM meta WHERE key = 'pais'")
    conn.close()
    repo._SCHEMA_OK.clear()
    conn = repo.connect(settings.paths.db_path)
    assert not conn.execute("SELECT 1 FROM meta WHERE key = 'pais'").fetchone() and pais.guardado(conn) == "ES"
    with conn:
        pais.pon(conn, "SE")
    assert pais.sin_ipc(conn) == "moneda"
    with conn:
        pais.pon(conn, pais.OTRO)
    assert pais.sin_ipc(conn) == "otro"
    conn.close()

