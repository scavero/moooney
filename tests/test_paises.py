"""El país de cada base: de dónde sale, su IPC y sus reglas de comercios. Movimientos inventados; los índices de precios, los publicados."""

from datetime import date

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

from moooney import monedas, pais
from moooney.analytics import investments as inv
from moooney.categorize.normalize import clean_concept
from moooney.categorize.rules import PAISES, load_rules, match_rules
from moooney.categorize.taxonomy import load_taxonomy
from moooney.db import repo
from moooney.demo import build_demo
from moooney.enrich import markets
from moooney.enrich.providers import ProviderError
from moooney.ingest.load import ingest_file
from moooney.web import service
from moooney.web.app import create_app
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


# ---------- IPC ----------

INE = {"Data": [{"Anyo": 2025, "FK_Periodo": 12, "Valor": 100.0}, {"Anyo": 2026, "FK_Periodo": 1, "Valor": 101.0}]}  # la forma; el valor, inventado
EUROSTAT = {"version": "2.0", "class": "dataset", "value": {"0": 100.6, "1": 100.65, "3": 100.58}, "id": ["freq", "unit", "coicop18", "geo", "time"],
            "size": [1, 1, 1, 1, 4], "dimension": {"unit": {"category": {"index": {"I25": 0}}}, "geo": {"category": {"index": {"SE": 0}}},
                                                   "time": {"category": {"index": {"2025-12": 0, "2026-01": 1, "2026-02": 2, "2026-03": 3}}}}}
ONS = {"years": [{"date": "2025", "value": "138.9", "year": "2025", "month": ""}],
       "months": [{"date": "2025 OCT", "value": "139.8", "label": "2025 OCT", "year": "2025", "month": "October"},
                  {"date": "2025 NOV", "value": "139.5", "label": "2025 NOV", "year": "2025", "month": "November"}]}
BLS = {"status": "REQUEST_SUCCEEDED", "message": [], "Results": {"series": [{"seriesID": "CUUR0000SA0", "data": [
    {"year": "2025", "period": "M11", "periodName": "November", "value": "324.122", "footnotes": [{}]},
    {"year": "2025", "period": "M10", "periodName": "October", "value": "-", "footnotes": [{"code": "X", "text": "Data unavailable due to the 2025 lapse in appropriations"}]},
    {"year": "2025", "period": "M09", "periodName": "September", "value": "324.800", "footnotes": [{}]}]}]}}


class Red:
    def __init__(self, **cambia):
        self.pedidos, self.da = [], {"servicios.ine.es": INE, "ec.europa.eu": EUROSTAT, "www.ons.gov.uk": ONS, "api.bls.gov": BLS, **cambia}

    def __call__(self, req):
        self.pedidos.append(req.url)
        if "searchsecurities" in req.url.path:
            return httpx.Response(200, json={"data": {"security": [{"name": f"Fond {m}", "symbol": f"SE0000000001:{m}", "xid": x} for m, x in (("EUR", "1"), ("SEK", "2"))]}})
        if "historical" in req.url.path:
            return httpx.Response(200, json={"html": ""})
        if "bls" in req.url.host and req.url.params["endyear"] < "2025":  # se pide en dos tandas de diez años
            return httpx.Response(200, json={**BLS, "Results": {"series": [{"seriesID": "CUUR0000SA0", "data": []}]}})
        return httpx.Response(200, json=self.da[req.url.host])


@pytest.fixture
def base(tmp_path, monkeypatch):
    monkeypatch.setenv("MOOONEY_OFFLINE", "0")
    conn = repo.connect(tmp_path / "x.db")
    with conn:
        conn.execute("INSERT INTO transactions (fingerprint, date, concept, concept_clean, amount, account, created_at, flow_type, category)"
                     " VALUES ('a', '2026-01-10', 'FONDO A', 'FONDO A', -1000, 'x', 't', 'investment', 'Ahorro e inversion')")
        conn.executemany("INSERT INTO investment_prices (ref, date, price) VALUES ('r', ?, ?)", [("2026-01-01", 10.0), ("2026-12-19", 12.0)])
    inv._guarda(conn, "FONDO A", "confirmada", markets.Candidato("r", "C", "A"))
    yield conn
    conn.close()
    monedas.usa(None)


def _vive(conn, codigo, moneda):
    with conn:
        pais.pon(conn, codigo)
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('moneda', ?)", (moneda,))


def _web(conn, red):
    return markets.Mercados(conn, httpx.MockTransport(red), 0)


def _cpi(conn):
    return [tuple(r) for r in conn.execute("SELECT month, value FROM cpi ORDER BY month")]


@pytest.mark.parametrize(("codigo", "moneda", "sitio", "serie"), [
    ("ES", "EUR", "servicios.ine.es", [("2025-12", 100.0), ("2026-01", 101.0)]),
    ("SE", "SEK", "ec.europa.eu", [("2025-12", 100.6), ("2026-01", 100.65), ("2026-03", 100.58)]),
    ("GB", "GBP", "www.ons.gov.uk", [("2025-10", 139.8), ("2025-11", 139.5)]),
    ("US", "USD", "api.bls.gov", [("2025-09", 324.8), ("2025-11", 324.122)]),
])
def test_cada_pais_con_su_fuente(base, codigo, moneda, sitio, serie):
    _vive(base, codigo, moneda)
    red = Red()
    with _web(base, red) as web:
        assert inv.refresca(base, web, hoy=HOY) == []
    assert _cpi(base) == serie and {u.host for u in red.pedidos} == {sitio}
    llamadas = {(r["provider"], r["query"], r["status"]) for r in base.execute("SELECT provider, query, status FROM web_calls")}
    assert {("ES", "ine", "IPC general", "hit"), ("SE", "eurostat", "SE", "hit"), ("GB", "ons", "IPC", "hit"), ("US", "bls", "IPC", "hit")} & {(codigo, *x) for x in llamadas}
    assert inv.informe(base, "2026-12-19").ultimo_ipc == serie[-1][0]


def test_a_eurostat_solo_le_llega_el_pais(base):
    red = Red()
    with _web(base, red) as web:
        web.ipc("GR", 24)
    assert dict(red.pedidos[0].params) == {"geo": "EL", "coicop18": "TOTAL", "unit": "I25"}  # Eurostat llama EL a Grecia


def test_sin_red_no_se_pide(base, monkeypatch):
    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    _vive(base, "SE", "SEK")
    red = Red()
    with _web(base, red) as web:
        assert inv.refresca(base, web, hoy=HOY) == ["el IPC"] and not red.pedidos


@pytest.mark.parametrize(("codigo", "moneda", "cambia"), [
    ("US", "USD", {"api.bls.gov": {"status": "REQUEST_NOT_PROCESSED", "message": ["daily threshold"], "Results": {}}}),
    ("SE", "SEK", {"ec.europa.eu": {**EUROSTAT, "size": [1, 2, 1, 1, 4]}}),  # dos bases a la vez: no se sabe cuál es cuál
    ("SE", "SEK", {"ec.europa.eu": {**EUROSTAT, "value": {}}}),
])
def test_una_respuesta_mala_no_pisa_lo_guardado(base, codigo, moneda, cambia):
    _vive(base, codigo, moneda)
    with base:
        base.execute("INSERT INTO cpi (month, value) VALUES ('2026-01', 100)")
        base.execute("INSERT INTO meta (key, value) VALUES ('ipc_pais', ?)", (codigo,))
    with _web(base, Red(**cambia)) as web:
        assert inv.refresca(base, web, hoy=HOY) == ["el IPC"]
    assert _cpi(base) == [("2026-01", 100)]


def test_al_cambiar_de_pais_o_de_base_no_se_mezclan_dos_series(base):
    _vive(base, "ES", "EUR")
    with _web(base, Red()) as web:
        inv.refresca(base, web, hoy=HOY)
        _vive(base, "IE", "EUR")
        assert inv.informe(base, "2026-12-19").ultimo_ipc is None  # el del INE ya no vale y el de Irlanda no ha llegado
        inv.refresca(base, web, hoy=HOY)
    assert ("2025-12", 100.6) in _cpi(base) and len(_cpi(base)) == 3
    otra = {**EUROSTAT, "value": {k: v / 2 for k, v in EUROSTAT["value"].items()}}
    antes = inv.informe(base, "2026-12-19")
    with _web(base, Red(**{"ec.europa.eu": otra})) as web:
        inv.refresca(base, web, hoy=HOY)
    ahora = inv.informe(base, "2026-12-19")
    assert _cpi(base)[0][1] == 50.3 and ahora.anio.ipc == pytest.approx(antes.anio.ipc) and ahora.meses[-1].liston == pytest.approx(antes.meses[-1].liston)


def test_si_la_moneda_no_es_la_del_pais_no_se_pide_ni_se_compara(base):
    _vive(base, "SE", "EUR")
    red = Red()
    with base:
        base.execute("INSERT INTO cpi (month, value) VALUES ('2026-01', 100)")
        base.execute("INSERT INTO meta (key, value) VALUES ('ipc_pais', 'SE')")
    with _web(base, red) as web:
        assert inv.refresca(base, web, hoy=HOY) == []
    r = inv.informe(base, "2026-12-19")
    assert not red.pedidos and r.ultimo_ipc is None and r.meses[-1].liston is None and r.fondos[0].valor > 0


def test_los_precios_se_buscan_en_la_moneda_de_las_cuentas(base):
    _vive(base, "SE", "SEK")
    with _web(base, Red()) as web:
        assert [c.ref for c in web.busca_nombre("FOND INVENTADO")] == ["ft:2"]
        assert web.busca_codigo("N1234") == []  # los planes españoles van en euros
    _vive(base, "ES", "EUR")
    with _web(base, Red()) as web:
        assert [c.ref for c in web.busca_nombre("FOND INVENTADO")] == ["ft:1"]


def test_un_mes_sin_publicar_no_se_come_su_inflacion():
    precios = [("2025-09-30", 10.0), ("2025-10-31", 10.0), ("2025-11-30", 10.0), ("2025-12-31", 10.0)]
    entero = [("2025-08", 99.0), ("2025-09", 100.0), ("2025-10", 101.0), ("2025-11", 102.01), ("2025-12", 103.0)]
    r = {n: inv.calcula([("a", "C", "F", precios, [("2025-09-30", 100.0)])], ipc, "2025-12-31") for n, ipc in (("si", entero), ("no", [entero[i] for i in (0, 1, 3, 4)]))}
    assert r["si"].huecos == [] and r["no"].huecos == ["2025-10"]
    assert r["no"].acumulado == pytest.approx(r["si"].acumulado) and [m.ipc for m in r["no"].meses] == pytest.approx([m.ipc for m in r["si"].meses])


# ---------- la web ----------


def test_web_se_elige_el_pais_y_las_frases_dicen_de_donde_sale(tmp_path, monkeypatch):
    monkeypatch.setenv("MOOONEY_OFFLINE", "0")
    cfg = build_demo(tmp_path / "d", source_config=REPO_CONFIG, months=8)
    original = markets.Mercados
    monkeypatch.setattr(markets, "Mercados", lambda conn: original(conn, httpx.MockTransport(Red()), 0))
    conn = repo.connect(tmp_path / "d" / "moooney.db")
    with TestClient(create_app(cfg)) as c:
        assert 'value="ES" selected' in c.get("/settings").text and "el IPC general del INE desde su mes" in c.get("/investments").text
        antes = [tuple(r) for r in conn.execute("SELECT key, category, source FROM merchants ORDER BY key")]
        c.post("/settings/pais", data={"codigo": "ES"})
        assert antes == [tuple(r) for r in conn.execute("SELECT key, category, source FROM merchants ORDER BY key")]
        c.post("/settings/pais", data={"codigo": "IE"})
        h = c.get("/investments").text
        assert "el IPC armonizado de Irlanda, de Eurostat" in h and "Falta el IPC" in h
        c.post("/investments/refresh")
        assert "Falta el IPC" not in c.get("/investments").text
        c.post("/settings/pais", data={"codigo": "SE"})
        h = c.get("/investments").text
        assert "tus cuentas van en euros y el IPC de Suecia, en coronas suecas" in h and "Tú contra el IPC" not in h
        c.post("/settings/pais", data={"codigo": pais.OTRO})
        assert "aún no tiene el IPC de tu país" in c.get("/investments").text
        assert c.post("/settings/pais", data={"codigo": "ZZ"}).status_code == 400
        with conn:
            pais.pon(conn, "")
        assert "¿En qué país vives?" in c.get("/investments").text and "¿En qué país vives?" in c.get("/pipeline").text
    conn.close()


def test_ipc_que_no_existe_es_un_error_y_no_un_dato(base):
    with _web(base, lambda _r: httpx.Response(404)) as web, pytest.raises(ProviderError):
        web.ipc("SE", 12)
