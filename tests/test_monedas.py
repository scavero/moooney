"""Cada base lleva una moneda, la fija el primer extracto y todo se escribe en ella. Datos inventados."""

import re

import pytest

from moooney import monedas
from moooney.db import repo
from moooney.dinero import eur
from moooney.export import transactions_ofx
from moooney.ingest import valores
from moooney.ingest.load import ingest_file, undo_import
from moooney.ingest.parse_santander import ParseError
from moooney.llm.ocultos import Ocultos
from moooney.web.app import eur_cts, html_con_tildes
from tests.conftest import FAKE_ROWS, make_santander_xlsx, make_settings
from tests.test_bancos import _espera, _formulario, web  # noqa: F401

OFX = """OFXHEADER:100
<OFX><STMTRS><CURDEF>{moneda}<BANKACCTFROM><ACCTID>000000{cuenta}</BANKACCTFROM><BANKTRANLIST>
<STMTTRN><TRNTYPE>POS<DTPOSTED>20260105<TRNAMT>-1250.00<FITID>1<NAME>INVENTED GROCER</STMTTRN>
<STMTTRN><TRNTYPE>DIRECTDEP<DTPOSTED>20260104<TRNAMT>90000.00<FITID>2<NAME>INVENTED EMPLOYER</STMTTRN>
</BANKTRANLIST></STMTRS></OFX>"""
CSV = b"Date,Description,Amount,Balance\n05/01/2026,INVENTED GROCER,-$12.50,$987.50\n03/01/2026,INVENTED CAFE,-$5.00,$1000.00\n25/01/2025,OLD,$5.00,$1005.00\n"


@pytest.fixture(autouse=True)
def _en_euros():
    yield
    monedas.usa(None)


@pytest.fixture
def base(tmp_path):
    settings = make_settings(tmp_path)
    conn = repo.connect(settings.paths.db_path)
    yield conn, settings
    conn.close()


def _mete(base, moneda, cuenta="1111", nombre="a"):
    conn, settings = base
    settings.paths.excel_dir.mkdir(exist_ok=True)
    f = settings.paths.excel_dir / f"{nombre}.ofx"
    f.write_text(OFX.format(moneda=moneda, cuenta=cuenta))
    return ingest_file(f, conn, settings)


def test_cada_moneda_se_escribe_con_su_simbolo_y_sus_decimales():
    assert eur(1234.5) == "1.235\u00a0€" and eur(1234.5, 2) == "1.234,50\u00a0€"
    monedas.usa("JPY")
    assert eur(1234, 2) == "1.234\u00a0¥" and eur_cts(-1234) == "−1.234\u00a0¥"
    assert eur(5, 2, "EUR") == "5,00\u00a0€"
    monedas.usa("PLN")
    assert eur_cts(1234.5) == '1.234<small class="cts">,50</small>\u00a0zł'
    assert html_con_tildes("<p>-82 zł, -5 $ y PARKING -2</p>") == "<p>−82 zł, −5 $ y PARKING -2</p>"


def test_un_extracto_lleva_una_sola_moneda():
    una = valores.una_moneda
    assert una({"USD", None}) == "USD" and una({"$", "MXN"}) == "MXN" and una({"$"}) == "$" and una({None}) is None
    assert una({"$"}, "ARS") == "ARS" and una({"$"}, "EUR") == "$" and una({"USD"}, "EUR") == "USD" and una(set(), "PLN") == "PLN"
    for mezcla in ({"EUR", "USD"}, {"$", "EUR"}, {"$", "kr"}):
        with pytest.raises(ParseError, match="mezcla"):
            una(mezcla)


def test_la_fija_el_primer_extracto_y_no_se_mezcla_con_otra(base):
    conn, settings = base
    assert _mete(base, "JPY").rows_new == 2
    assert monedas.guardada(conn) == "JPY" and monedas.actual().codigo == "JPY"
    with pytest.raises(ParseError, match=r"francos suizos \(CHF\).*yenes"):
        _mete(base, "CHF", "2222", "b")
    assert conn.execute("SELECT COUNT(*), COUNT(DISTINCT import_id) FROM transactions").fetchone()[:] == (2, 1)
    assert "<CURDEF>JPY</CURDEF>" in transactions_ofx(conn)[0]
    # sin movimientos vuelve a estar libre
    (settings.paths.excel_dir / "b.ofx").unlink()
    undo_import(conn, settings, conn.execute("SELECT id FROM imports").fetchone()[0])
    _mete(base, "CHF", "2222", "b")
    assert monedas.guardada(conn) == "CHF"


def test_una_base_de_antes_es_de_euros(base):
    conn, _ = base
    _mete(base, "EUR")
    conn.execute("DELETE FROM meta WHERE key = 'moneda'")
    conn.commit()
    with pytest.raises(ParseError, match="tus cuentas, en euros"):
        _mete(base, "USD", "2222", "b")


def test_la_cuenta_en_divisa_del_santander(base, tmp_path):
    conn, settings = base
    f = make_santander_xlsx(tmp_path / "usd.xlsx", [(*r[:5], "USD") for r in FAKE_ROWS])
    ingest_file(f, conn, settings)
    assert monedas.guardada(conn) == "USD"


def test_lo_pequeno_es_pequeno_en_cualquier_moneda():
    assert monedas.umbral(30) == 30
    monedas.usa("JPY")
    assert monedas.umbral(30) == 3000


def test_el_modelo_escribe_en_la_moneda_de_ahora():
    monedas.usa("USD")
    assert monedas.en_su_moneda("van en euros (1.234,56 €)") == "van en dólares estadounidenses (1.234,56 $)"
    o = Ocultos()
    o.tapa("saldo", eur(5))
    assert o.rellena("{{saldo}} $ y {{saldo}} dólares") == "⟦saldo=5\u00a0$⟧ y ⟦saldo=5\u00a0$⟧"
    assert o.inventados("gastas 77 $", "[]") == ["77 $"]


def test_web_en_otra_moneda(web):  # noqa: F811
    c, s = web
    c.post("/pipeline/upload", files=[("files", ("jp.ofx", OFX.format(moneda="JPY", cuenta="1111"), "x"))])
    _espera(c)
    for ruta in ("/", "/transactions", "/trends", "/goals", "/budgets", "/recurring", "/investments", "/report", "/alerts", "/merchants", "/settings", "/chat", "/pipeline"):
        r = c.get(ruta, follow_redirects=True)
        assert r.status_code == 200 and 'data-simbolo="¥" data-decimales="0"' in r.text, ruta
        assert not re.search(r"\d\s?€|\(€\)", re.sub(r"(?s)<script.*?</script>", "", r.text)), ruta
    assert "90.000\u00a0¥" in c.get("/transactions").text
    r = c.post("/pipeline/upload", files=[("files", ("eur.ofx", OFX.format(moneda="EUR", cuenta="2222"), "x"))])
    assert "moooney lleva una sola moneda" in r.text


def test_web_un_simbolo_de_varios_paises_lo_aclara_la_persona(web):  # noqa: F811
    c, s = web
    destino = c.post("/pipeline/upload", files=[("files", ("a.csv", CSV, "text/csv"))]).headers["HX-Redirect"]
    pagina = c.get(destino).text
    datos = {**_formulario(pagina), "cuenta": "Inventada"}
    assert "Mira la moneda" in pagina and datos["moneda"] == "USD" and "12,50\u00a0$" in pagina
    assert "Pesos mexicanos" in pagina and "Euros (EUR)" not in pagina  # solo las que usan ese símbolo
    assert "eso no son euros" in c.post(destino + "/vista", data={**datos, "moneda": "EUR"}).text
    assert c.post(destino, data={**datos, "moneda": "MXN"}).status_code == 303
    _espera(c)
    with repo.connect(s.paths.db_path) as conn:
        assert monedas.guardada(conn) == "MXN"


VARIAS = (b"Date,Name,Currency,Amount,Balance\n05/01/2026,INVENTED GROCER,EUR,-12.50,87.50\n04/01/2026,INVENTED SHOP,USD,-7.00,43.00\n"
          b"03/01/2026,INVENTED CAFE,EUR,-5.00,100.00\n25/01/2025,OLD,EUR,5.00,105.00\n24/01/2025,OLD,USD,50.00,50.00\n")


def test_web_de_un_extracto_con_varias_monedas_entra_la_elegida(web):  # noqa: F811
    c, s = web
    destino = c.post("/pipeline/upload", files=[("files", ("a.csv", VARIAS, "text/csv"))]).headers["HX-Redirect"]
    pagina = c.get(destino).text
    datos = {**_formulario(pagina), "cuenta": "Inventada"}
    assert datos["moneda"] == "EUR" and "Los saldos cuadran" in pagina and "2 movimientos en otra moneda que no se cargan" in pagina
    assert "50,00\u00a0$" in c.post(destino + "/vista", data={**datos, "moneda": "USD"}).text
    c.post(destino, data={**datos, "moneda": "USD"})
    _espera(c)
    with repo.connect(s.paths.db_path) as conn:
        assert [r[0] for r in conn.execute("SELECT amount FROM transactions ORDER BY date")] == [50, -7] and monedas.guardada(conn) == "USD"


def test_la_columna_moneda_es_la_de_la_compra_si_el_titulo_del_importe_dice_otra():
    from moooney.ingest.perfil import aplica, propone
    from moooney.ingest.tablas import lee_tabla

    filas = lee_tabla(b"Date,Description,Amount (UAH),Currency\n13/01/2026,SHOP,-431.09,EUR\n12/01/2026,CAFE,-10.00,UAH\n")[1]
    r = aplica(filas, propone(filas)[0], "x")
    assert r.moneda == "UAH" and len(r.df) == 2
