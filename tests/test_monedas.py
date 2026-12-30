"""Cada base lleva una moneda, la fija el primer extracto y todo se escribe en ella. Datos inventados."""

import contextvars
import re
from pathlib import Path

import pytest

from moooney import monedas
from moooney.categorize.pipeline import KeyJob, apply_decider, build_questions, fill_subcategories
from moooney.categorize.second_opinion import build_batch_prompt
from moooney.categorize.taxonomy import load_taxonomy
from moooney.db import repo
from moooney.dinero import eur
from moooney.export import transactions_ofx
from moooney.ingest import perfil, tablas, valores
from moooney.ingest.load import ingest_file, moneda_para, undo_import
from moooney.ingest.parse_santander import ParseError, inspect_file
from moooney.ingest.reset import reset_data
from moooney.llm.client import LLMError
from moooney.llm.ocultos import Ocultos, visible
from moooney.web.app import eur_cts, html_con_tildes
from tests.conftest import FAKE_ROWS, make_santander_xlsx, make_settings
from tests.test_bancos import _espera, _formulario, web  # noqa: F401
from tests.test_periods import REPO_CONFIG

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
    assert html_con_tildes("<p>-82 zł, -5\u00a0$ y PARKING -2 L</p>") == "<p>−82 zł, −5\u00a0$ y PARKING -2 L</p>"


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
    with pytest.raises(ParseError, match="estas cuentas, en euros"):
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
    assert visible(o.rellena("{{saldo}} dólares estadounidenses.")) == "5\u00a0$."
    monedas.usa("JPY")
    assert monedas.en_su_moneda("van en euros con coma decimal (1.234,56 €).") == "van en yenes sin decimales (1.234 ¥)."


def test_en_euros_solo_los_euros_son_dinero():
    o = Ocultos()
    o.tapa("saldo", eur(5))
    assert visible(o.rellena("Te quedan {{saldo}} reales")) == "Te quedan 5\u00a0€ reales"
    assert o.inventados("Son 2 reales, 50 KM y 3 L de agua", "[]") == []
    assert html_con_tildes("<p>BOTELLA -2 L · COCHE -50 KM</p>") == "<p>BOTELLA -2 L · COCHE -50 KM</p>"


def test_al_modelo_le_llega_la_moneda_de_la_base(base):
    conn, _ = base
    _mete(base, "JPY")
    clave = "INVENTED GROCER"
    conn.execute("UPDATE transactions SET concept_clean = ? WHERE amount < 0", (clave,))
    visto = []

    class Decider:
        def decide(self, estado, preguntas):
            visto.append(estado)
            raise LLMError("basta")

    taxonomia = load_taxonomy(REPO_CONFIG / "categories.yaml")
    job = KeyJob(key=clave, n=1, avg_amount=-1250.0, gap_days=None, op_type=None)
    apply_decider(conn, [job], Decider(), taxonomia, build_questions(taxonomia))
    conn.execute("INSERT INTO merchants (key, category, flow_type, source) VALUES (?, 'Alimentacion', 'expense', 'user')", (clave,))
    fill_subcategories(conn, Decider(), taxonomia)
    assert len(visto) == 2 and all("-1000 JPY" in v for v in visto)
    assert '"importe_medio_jpy": -1000' in build_batch_prompt([job], taxonomia, {})


@pytest.mark.parametrize("vacia", ["undo", "reset"])
def test_una_base_vaciada_se_queda_sin_moneda(base, vacia):
    conn, settings = base
    _mete(base, "JPY")
    assert monedas.guardada(conn) == "JPY"
    undo_import(conn, settings, 1) if vacia == "undo" else reset_data(conn, settings)
    assert monedas.guardada(conn) == "EUR"


def test_en_una_peticion_manda_la_moneda_de_la_pagina(base):
    """La página mira de paso otra base (¿está vacía la real?) y no por eso cambia de moneda."""
    conn, settings = base
    _mete(base, "JPY")

    def peticion():
        monedas.usa_la_de(settings.paths.db_path.parent / "no-existe.db")
        repo.connect(settings.paths.db_path).close()
        return monedas.actual().codigo

    assert contextvars.copy_context().run(peticion) == "EUR"
    monedas.usa(None)
    repo.connect(settings.paths.db_path).close()
    assert monedas.actual().codigo == "JPY"  # fuera de la web, la de la base que se abre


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
    assert "Abrir cuentas en euros" in r.text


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


def _lee(texto: str, moneda: str = ""):
    filas = tablas.lee_tabla(texto.encode())[1]
    return perfil.aplica(filas, perfil.propone(filas, moneda)[0], "x")


def test_toda_moneda_que_se_escribe_se_sabe_leer():
    # el rand y otras de una letra suelta no: «100 R» se rechaza, no se confunde
    leidas = {m.codigo: valores.moneda_escrita(f"100 {m.simbolo}") for m in monedas.MONEDAS.values()}
    assert not {c: v for c, v in leidas.items() if v not in (None, c, monedas.MONEDAS[c].simbolo)}
    assert leidas["EGP"] == "EGP" and valores.es_importe("E£100.00")


@pytest.mark.parametrize("texto", [
    "Date,Description,Amount\n05/01/2026,INVENTED A,-$100.00 USD\n04/01/2026,INVENTED B,-$50.00 CAD\n",  # el símbolo es el mismo; el código, no
    "Date,Description,Amount (EUR/USD)\n05/01/2026,INVENTED A,-100.00\n04/01/2026,INVENTED B,-50.00\n",
    "Date,Description,Amount,Currency,Fee (EUR)\n05/01/2026,INVENTED A,-100.00,USD,1.00\n04/01/2026,INVENTED B,-50.00,EUR,0.00\n",
    "Date,Description,Currency,Amount\n05/01/2026,INVENTED A,$,-10.00\n04/01/2026,INVENTED B,¥,-1000.00\n",
])
def test_nunca_se_suman_dos_monedas(texto):
    with pytest.raises(ParseError, match="mezcla|importes en"):
        _lee(texto)


@pytest.mark.parametrize(("texto", "moneda", "suma"), [
    ("Date,Description,Currency,Amount\n05/01/2026,INVENTED A,$,-10.00\n04/01/2026,INVENTED B,USD,-5.00\n", "USD", -15),
    # lo rechazado por el banco no cuenta, tampoco para la moneda
    ("Date,Description,State,Currency,Amount\n05/01/2026,INVENTED A,COMPLETED,EUR,-10.00\n04/01/2026,INVENTED B,DECLINED,BTC,-1.00\n"
     "03/01/2026,INVENTED C,DECLINED,USD,-7.00\n", "EUR", -10),
    ("Fecha;Concepto;Importe (€);Comision pen.;Saldo\n05/01/2026;INVENTED A;-10,00;0,50;89,50\n04/01/2026;INVENTED B;100,00;0,00;100,00\n", "EUR", 89.5),
    # «Divisa» con lo que costó la compra en su moneda
    ("Fecha;Concepto;Importe;Divisa;Saldo\n05/01/2026;INVENTED A;-92,50;100,00 USD;907,50\n04/01/2026;INVENTED B;-5,00;5,00 EUR;1000,00\n", None, -97.5),
])
def test_la_moneda_del_extracto_y_no_otra(texto, moneda, suma):
    r = _lee(texto)
    assert (r.moneda, r.df["amount"].sum()) == (moneda, suma)


def test_un_codigo_junto_al_simbolo_manda(base):
    conn, _ = base
    _mete(base, "USD")
    with pytest.raises(ParseError, match="pesos mexicanos"):
        moneda_para(conn, valores.moneda_escrita("-$500.00 MXN"))


@pytest.mark.parametrize(("divisas", "falla"), [(("USD", "EUR"), "mezcla"), (("KWD", "KWD"), "todavía no lleva")])
def test_el_santander_no_cae_en_euros_si_no_lo_son(base, tmp_path, divisas, falla):
    _, settings = base
    f = make_santander_xlsx(tmp_path / "x.xlsx", [(*r[:5], d) for r, d in zip(FAKE_ROWS, divisas, strict=False)])
    with pytest.raises(ParseError, match=falla):
        inspect_file(f, settings.profiles)


def test_web_la_pregunta_de_la_moneda_aparece_al_cambiar_de_columna(web):  # noqa: F811
    c, s = web
    texto = ("Date,Description,Amount (EUR),Local Amount,Local Currency\n05/01/2026,INVENTED A,-10.00,-12.00,USD\n"
             "04/01/2026,INVENTED B,-20.00,-18.00,GBP\n")
    destino = c.post("/pipeline/upload", files=[("files", ("a.csv", texto.encode(), "text/csv"))]).headers["HX-Redirect"]
    pagina = c.get(destino).text
    datos = {**_formulario(pagina), "cuenta": "Inventada"}
    assert "moneda" not in datos  # el título ya lo dice
    # desde el formulario, htmx no la pediría hasta tener escrito el nombre de la cuenta
    assert "hx-post" not in re.search(r'<form[^>]*id="banco"[^>]*>', pagina)[0]
    datos |= {"col_importe": "3", "col_moneda": "4"}
    vista = c.post(destino + "/vista", data=datos).text
    assert 'hx-swap-oob="true"' in vista and 'value="GBP"' in vista and 'value="EUR"' not in vista
    assert "Falta decir qué moneda es" in c.post(destino, data=datos).text  # sin contestar no entra
    assert c.post(destino, data={**datos, "moneda": "GBP"}).status_code == 303
    _espera(c)
    with repo.connect(s.paths.db_path) as conn:
        assert conn.execute("SELECT SUM(amount) FROM transactions").fetchone()[0] == -18 and monedas.guardada(conn) == "GBP"


def test_web_un_banco_conocido_que_ahora_pone_un_simbolo_dudoso_se_pregunta(web):  # noqa: F811
    c, s = web
    cab = "Date,Description,Amount,Balance\n"
    destino = c.post("/pipeline/upload", files=[("files", ("a.csv", f"{cab}05/01/2026,INVENTED A,-10.00 EUR,90.00 EUR\n04/01/2026,INVENTED B,5.00 EUR,100.00 EUR\n".encode(),
                                                                   "text/csv"))]).headers["HX-Redirect"]
    c.post(destino, data={**_formulario(c.get(destino).text), "cuenta": "Inventada"})
    _espera(c)
    with repo.connect(s.paths.db_path) as conn:
        undo_import(conn, s, 1)
    r = c.post("/pipeline/upload", files=[("files", ("b.csv", f"{cab}05/01/2026,INVENTED A,-$10.00,$90.00\n04/01/2026,INVENTED B,$5.00,$100.00\n".encode(), "text/csv"))])
    assert "Mira la moneda" in c.get(r.headers["HX-Redirect"]).text


@pytest.mark.parametrize("svg, readme, palabra", [("cifras.svg", "README.es.md", "monedas"), ("cifras-en.svg", "README.md", "currencies")])
def test_las_cifras_enseñan_las_monedas_que_hay(svg, readme, palabra):
    # si falla: uv run docs/img/cifras.py, y el número en el README
    raiz, n = Path(__file__).parents[1], len(monedas.MONEDAS)
    assert f"{n} {palabra}: {' '.join(monedas.MONEDAS)};" in (raiz / "docs/img" / svg).read_text("utf-8")
    assert f"{n} {palabra}" in (raiz / readme).read_text("utf-8")


def test_los_dos_readme_dicen_lo_mismo():
    """Mismas secciones, puntos, pruebas citadas y órdenes: al cambiar uno hay que cambiar el otro."""
    def forma(nombre):
        t = (Path(__file__).parents[1] / nombre).read_text("utf-8")
        t = t.replace("ARCHITECTURE.md", "ARQUITECTURA.md").replace("DESIGN.md", "DISENO.md")  # cada uno enlaza la suya
        partes = t.split("\n## ")[1:]
        enlaces = [sorted(e.replace("docs/GUIDE.md", "docs/GUIA.md") for e in re.findall(r"\]\(([^)#]+)", p)) for p in partes]  # cada uno, a su guía
        return ([(p.count("\n- "), e) for p, e in zip(partes, enlaces, strict=True)], re.findall(r"```bash\n(.*?)```", t, re.S))

    assert forma("README.md") == forma("README.es.md")


def test_la_guia_y_la_guide_tienen_la_misma_forma():
    """Mismos apartados, listas, tablas, órdenes, variables y enlaces: al cambiar una hay que cambiar la otra."""
    def forma(nombre):
        t = (Path(__file__).parents[1] / "docs" / nombre).read_text("utf-8")
        bloques = re.findall(r"^```(\w*)\n(.*?)^```", t, re.S | re.M)
        sin = re.sub(r"^```.*?^```", "", t, flags=re.S | re.M)
        return {
            "titulos": re.findall(r"^(#+) ", sin, re.M),
            "puntos": [len(re.findall(r"^ *(?:-|\d+\.) ", p, re.M)) for p in re.split(r"^#+ ", sin, flags=re.M)],
            "tablas": [(linea.strip().count(" |")) for linea in sin.splitlines() if linea.strip().startswith("|")],
            "órdenes": [(leng, re.sub(r'name: "[^"]*"|/(ruta|path/to)/|(tu-dominio|your-domain)', "", c)) for leng, c in bloques],
            "variables": sorted(set(re.findall(r"MOOONEY_[A-Z_]+|LITELLM_[A-Z_*]+|--[a-z][a-z-]+|ollama pull [\w.:]+", t))),
            "enlaces": sorted(e for e in re.findall(r"\]\(([^)#]+)", t) if e not in ("GUIA.md", "GUIDE.md", "../README.md", "../README.es.md")),
        }

    es, en = forma("GUIA.md"), forma("GUIDE.md")
    for que in es:
        assert es[que] == en[que], que
