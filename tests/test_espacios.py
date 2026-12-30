"""Varias monedas a la vez: una base por moneda. Nada de una (página, aviso, copia, caché, trabajo) sale en la otra. Datos inventados."""

import re
import shutil
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import pytest
from typer.testing import CliRunner

from moooney import cli, espacios, monedas
from moooney.categorize import web_rules
from moooney.db import repo
from moooney.db.backup import list_backups, make_backup, restore_backup
from moooney.db.lock import Busy, pipeline_lock
from moooney.ingest.load import ingest_directory
from moooney.ingest.reset import reset_data
from moooney.ingest.upload import save_upload
from moooney.ingest.watch import watch
from tests.test_bancos import _espera, _formulario, web  # noqa: F401
from tests.test_monedas import CSV

RUTAS = ("/", "/transactions", "/transactions?group=cat", "/trends", "/budgets", "/investments", "/report", "/alerts", "/merchants", "/merchants?mode=todas",
         "/settings", "/chat", "/pipeline", "/transactions/duplicates")


def ofx(moneda, cuenta, comercio, gasto, *, meses=5, empresa="", desde=1):
    """Un extracto con un cargo y una nómina iguales cada mes, para que haya recurrentes, medias y avisos."""
    movs = "".join(f"<STMTTRN><TRNTYPE>POS<DTPOSTED>2026{m:02d}05<TRNAMT>-{gasto}<FITID>{m}a<NAME>{comercio}</STMTTRN>"
                   f"<STMTTRN><TRNTYPE>DIRECTDEP<DTPOSTED>2026{m:02d}03<TRNAMT>{gasto * 3}<FITID>{m}b<NAME>{empresa or comercio} PAYROLL</STMTTRN>"
                   for m in range(desde, desde + meses))
    return (f"OFXHEADER:100\n<OFX><STMTRS><CURDEF>{moneda}<BANKACCTFROM><ACCTID>000000{cuenta}</BANKACCTFROM><BANKTRANLIST>{movs}"
            "</BANKTRANLIST></STMTRS></OFX>").encode()


EUROS = ofx("EUR", "1111", "TIENDA EUROPEA", 1111)
DOLARES = ofx("USD", "2222", "AMERICAN SHOP", 7777)
DE_EUROS = re.compile(r"TIENDA EUROPEA|euros\.ofx|(?<![\d.])1\.111|3\.333(?!\d)|·1111|\*1111|€")
DE_DOLARES = re.compile(r"AMERICAN SHOP|dolares\.ofx|7\.777|23\.331|\*2222|\$")


def _sube(c, nombre, content, **k):
    return c.post("/pipeline/upload", files=[("files", (nombre, content, "x"))], **k)


def _abre(c, r):
    return c.post(re.search(r'action="(/moneda/\w+/abrir/\w+)"', r.text)[1], follow_redirects=False)


@pytest.fixture
def dos(web):  # noqa: F811
    """La web con unas cuentas en euros, las de siempre, y otras en dólares. Deja puestas las de dólares."""
    c, s = web
    _sube(c, "euros.ofx", EUROS)
    _espera(c)
    r = _sube(c, "dolares.ofx", DOLARES)
    assert "Abrir cuentas en dólares estadounidenses" in r.text
    r = _abre(c, r)
    assert r.status_code == 303 and r.headers["location"] == "/pipeline"
    _espera(c)
    return c, s, espacios.todos(s)["USD"]


def _cuenta(s, tabla="transactions"):
    with closing(repo.connect(s.paths.db_path)) as conn:
        return conn.execute(f"SELECT COUNT(*) FROM {tabla}").fetchone()[0]


def _lee(texto):
    return re.sub(r"(?s)<script.*?</script>|<style.*?</style>|<head>.*?</head>", "", texto)


def _ve(c, ruta, moneda=None):
    r = c.get(ruta, headers={"X-Moneda": moneda} if moneda else {})
    assert r.status_code == 200, (ruta, r.status_code)
    return r.text


# ---------- quien tiene una sola no nota nada ----------

def test_con_una_moneda_no_hay_selector_ni_carpeta(web):  # noqa: F811
    c, s = web
    _sube(c, "euros.ofx", EUROS)
    _espera(c)
    for ruta in RUTAS:
        t = _ve(c, ruta)
        assert 'class="monedas"' not in t and "Solo lo de tus cuentas" not in t and "?moneda=" not in t, ruta
    assert not (s.paths.db_path.parent / "monedas").exists()
    assert "moneda_fija" not in _meta(s)
    assert c.get("/transactions/export.csv").headers["content-disposition"] == 'attachment; filename="moooney-movimientos.csv"'
    _sube(c, "mas.ofx", ofx("EUR", "1111", "OTRA TIENDA", 5, desde=6, meses=1))
    _espera(c)
    assert _cuenta(s) == 12


def _meta(s):
    with closing(repo.connect(s.paths.db_path)) as conn:
        return dict(conn.execute("SELECT key, value FROM meta").fetchall())


def test_rechazar_abrirla_no_deja_nada(web):  # noqa: F811
    c, s = web
    _sube(c, "euros.ofx", EUROS)
    _espera(c)
    r = _sube(c, "dolares.ofx", DOLARES)
    assert "No se mezclan ni se convierten" in r.text and _cuenta(s) == 10
    assert not (s.paths.db_path.parent / "monedas").exists() and [f.name for f in s.paths.excel_dir.glob("*.ofx")] == ["euros.ofx"]


# ---------- aislamiento ----------

def test_ninguna_pagina_ensena_nada_de_la_otra(dos):
    c, s, usd = dos
    assert _cuenta(s) == 10 and _cuenta(usd) == 10
    for _vez in range(2):  # la segunda, con lo recordado en memoria
        for ruta in RUTAS:
            euros, dolares = _lee(_ve(c, ruta, "principal")), _lee(_ve(c, ruta, "USD"))
            assert 'data-simbolo="€"' in euros and 'data-simbolo="$"' in dolares
            assert not DE_DOLARES.search(euros), (ruta, DE_DOLARES.search(euros)[0], euros[DE_DOLARES.search(euros).start() - 80:][:160])
            assert not DE_EUROS.search(dolares), (ruta, DE_EUROS.search(dolares)[0], dolares[DE_EUROS.search(dolares).start() - 80:][:160])
            assert 'class="monedas"' in euros and 'class="monedas"' in dolares
    assert "1.111" in _ve(c, "/transactions", "principal") and "7.777" in _ve(c, "/transactions", "USD")


def test_exportar_calendario_y_api_son_de_una(dos, monkeypatch):
    c, s, usd = dos
    r = c.get("/transactions/export.csv?moneda=EUR")
    assert "TIENDA EUROPEA" in r.text and "AMERICAN" not in r.text and "movimientos-EUR.csv" in r.headers["content-disposition"]
    assert "<CURDEF>USD" in c.get("/transactions/export.ofx", headers={"X-Moneda": "USD"}).text
    assert "/recurring.ics?moneda=USD" in _ve(c, "/alerts", "USD")
    c.cookies.clear()  # un calendario o un panel no llevan cookie
    ics = c.get("/recurring.ics?moneda=USD").text
    assert "AMERICAN SHOP" in ics and "EUROPEA" not in ics and "(USD)" in ics and "€" not in ics
    assert "EUROPEA" in c.get("/recurring.ics").text
    monkeypatch.setenv("MOOONEY_API_TOKEN", "token-inventado")
    h = {"Authorization": "Bearer token-inventado"}
    assert c.get("/api/summary", headers=h).json() | {"gastos": 1111.0, "moneda": "EUR"} == c.get("/api/summary?moneda=EUR", headers=h).json()
    assert c.get("/api/summary?moneda=USD", headers=h).json()["gastos"] == 7777.0
    assert c.get("/api/summary?moneda=GBP", headers=h).status_code == 404  # nunca las de otra sin decirlo


def test_dos_pestanas_cada_una_en_la_suya(dos):
    """La cookie es de la última que se miró; lo que se hace desde una página va a las cuentas que enseña."""
    c, s, usd = dos
    c.get("/moneda/USD")
    assert 'data-moneda="USD"' in c.get("/").text
    en_euros = {"X-Moneda": "principal"}
    assert c.post("/budgets/Compras", data={"amount": "50"}, headers=en_euros).status_code == 200
    c.post("/goals", data={"name": "Viaje inventado", "target": "900"}, headers=en_euros)
    assert _cuenta(s, "goals") == 1 and _cuenta(usd, "goals") == 0
    assert "Todavía no hay presupuestos" in _ve(c, "/budgets", "USD") and "Todavía no hay presupuestos" not in _ve(c, "/budgets", "principal")
    # el mismo comercio en las dos, corregido en las dos: «Deshacer» repone lo que decía cada una
    for base, antes in ((s, "Transporte"), (usd, "Ocio")):
        with closing(repo.connect(base.paths.db_path)) as conn, conn:
            conn.execute("INSERT INTO merchants (key, category, flow_type, source, confidence) VALUES ('MISMA TIENDA', ?, 'expense', 'clef', 0.9)", (antes,))
    for m in ("principal", "USD"):
        assert c.post("/merchants/MISMA TIENDA/category", data={"category": "Alimentacion"}, headers={"X-Moneda": m}).status_code == 200
    for m in ("principal", "USD"):
        c.post("/merchants/MISMA TIENDA/category/undo", headers={"X-Moneda": m})
    for base, antes in ((s, "Transporte"), (usd, "Ocio")):
        with closing(repo.connect(base.paths.db_path)) as conn:
            assert conn.execute("SELECT category FROM merchants WHERE key = 'MISMA TIENDA'").fetchone()[0] == antes
    assert c.get("/", headers={"X-Moneda": "GBP"}).status_code == 404


def test_cambiar_de_moneda_es_una_pagina_entera(dos):
    c, *_ = dos
    r = c.get("/moneda/principal?next=/trends", headers={"HX-Request": "true", "X-Moneda": "USD"})
    assert r.headers["hx-redirect"] == "/trends" and "moooney_moneda=principal" in r.headers["set-cookie"]
    assert 'data-moneda="principal"' in c.get("/trends").text
    assert c.get("/moneda/GBP").status_code == 404
    assert c.get("/moneda/USD?next=https://malo.example", follow_redirects=False).headers["location"] == "/"
    c.cookies.set("moooney_moneda", "../../x")  # una cookie rara no elige nada
    assert c.get("/").status_code == 200


def test_borrar_todo_solo_borra_las_de_la_pagina(dos):
    c, s, usd = dos
    r = c.post("/pipeline/jobs/reset", headers={"X-Moneda": "USD", "HX-Prompt": "BORRAR"})
    assert r.status_code == 200
    _espera(c)
    assert _cuenta(usd) == 0 and _cuenta(s) == 10 and (s.paths.excel_dir / "euros.ofx").exists()
    assert [b.reason for b in list_backups(usd.paths.backups_dir)] == ["antes-de-borrar"] and not list_backups(s.paths.backups_dir)
    # vacías, siguen siendo las de dólares: no se enseña la demo ni entran unos euros
    for ruta in RUTAS:
        t = _ve(c, ruta, "USD")
        assert "demo-bar" not in t and not DE_EUROS.search(_lee(t)), ruta
    assert 'class="monedas"' not in _ve(c, "/", "principal")  # sin movimientos ni a la vista, no se ofrecen
    _sube(c, "mas.ofx", ofx("EUR", "1111", "TIENDA EUROPEA", 1111, desde=6, meses=1), headers={"X-Moneda": "USD"})
    _espera(c)
    assert _cuenta(usd) == 0 and _cuenta(s) == 12


def test_con_las_de_siempre_vacias_se_ven_las_otras(dos):
    c, s, usd = dos
    c.post("/pipeline/jobs/reset", headers={"X-Moneda": "principal", "HX-Prompt": "BORRAR"})
    _espera(c)
    c.cookies.clear()
    t = c.get("/").text
    assert 'data-moneda="USD"' in t and "demo-bar" not in t
    # y las de siempre siguen siendo de euros
    r = _sube(c, "libras.ofx", ofx("GBP", "3333", "BRITISH SHOP", 9), headers={"X-Moneda": "principal"})
    assert "Abrir cuentas en libras" in r.text


# ---------- los extractos van a su sitio ----------

def test_un_extracto_va_a_las_cuentas_de_su_moneda(dos):
    c, s, usd = dos
    r = _sube(c, "junio.ofx", ofx("USD", "2222", "AMERICAN SHOP", 7777, desde=6, meses=1), headers={"X-Moneda": "principal"})
    assert "va con tus cuentas en esa moneda" in r.text
    _espera(c)
    assert (_cuenta(s), _cuenta(usd)) == (10, 12)
    # dos a la vez, de monedas distintas
    r = c.post("/pipeline/upload", headers={"X-Moneda": "USD"}, files=[
        ("files", ("e.ofx", ofx("EUR", "1111", "TIENDA EUROPEA", 1111, desde=7, meses=1), "x")),
        ("files", ("d.ofx", ofx("USD", "2222", "AMERICAN SHOP", 7777, desde=7, meses=1), "x"))])
    _espera(c)
    assert (_cuenta(s), _cuenta(usd)) == (12, 14)
    for base, moneda in ((s, "EUR"), (usd, "USD")):
        assert espacios.codigo(base) == moneda


def test_un_trabajo_no_ensena_su_registro_en_la_otra(dos):
    c, s, usd = dos
    r = c.post("/pipeline/jobs/ingest", headers={"X-Moneda": "USD"})
    trabajo = re.search(r'id="job-(\w+)"', r.text)[1]
    _espera(c)
    assert "dolares.ofx" in _ve(c, f"/pipeline/jobs/{trabajo}", "USD")
    t = _ve(c, f"/pipeline/jobs/{trabajo}", "principal")
    assert "dolares.ofx" not in t and 'href="/moneda/USD"' in t
    assert trabajo not in _ve(c, "/pipeline", "principal") and trabajo in _ve(c, "/pipeline", "USD")


def test_muchas_peticiones_a_la_vez_y_ninguna_se_cruza(dos):
    c, *_ = dos

    def pide(i):
        m, suyo, ajeno = ("principal", "€", DE_DOLARES) if i % 2 else ("USD", "$", DE_EUROS)
        t = _lee(_ve(c, ("/", "/transactions", "/alerts")[i % 3], m))
        return f'data-simbolo="{suyo}"' in t and not ajeno.search(t)

    with ThreadPoolExecutor(8) as hilos:
        assert all(hilos.map(pide, range(48)))


def test_solo_un_trabajo_a_la_vez_entre_todas(dos):
    c, s, usd = dos
    suelta = threading.Event()
    c.app.state.moooney.jobs.start("Importar extractos nuevos", lambda _log: suelta.wait(10), de=["USD"])
    r = c.post("/pipeline/jobs/alerts", headers={"X-Moneda": "principal"})
    assert "Ya hay un trabajo en marcha" in r.text
    suelta.set()
    _espera(c)
    assert usd.cerrojo == s.cerrojo == s.paths.db_path
    with pipeline_lock(s.paths.db_path), pytest.raises(Busy), pipeline_lock(usd.cerrojo, wait=0):
        pass


def test_banco_nuevo_en_otra_moneda(web):  # noqa: F811
    """Con un símbolo que usan varios países elige la persona; de ahí se abren las cuentas y se revisa el extracto en ellas."""
    c, s = web
    _sube(c, "euros.ofx", EUROS)
    _espera(c)
    destino = _sube(c, "a.csv", CSV).headers["HX-Redirect"]
    pagina = c.get(destino).text
    datos = {**_formulario(pagina), "cuenta": "Inventada"}
    assert "Abrir cuentas en dólares estadounidenses" in pagina and "Pesos mexicanos" in pagina
    assert "Abrir cuentas en pesos mexicanos" in c.post(destino + "/vista", data={**datos, "moneda": "MXN"}).text
    assert "Abrir cuentas en pesos mexicanos" in c.post(destino, data={**datos, "moneda": "MXN"}).text and _cuenta(s) == 10
    r = c.post(f"/moneda/MXN/abrir/{destino.rsplit('/', 1)[1]}", data=datos, headers={"HX-Request": "true"})
    destino = r.headers["hx-redirect"]
    pagina = c.get(destino).text
    assert "Los saldos cuadran" in pagina and 'data-moneda="MXN"' in pagina
    assert c.post(destino, data={**_formulario(pagina), "cuenta": "Inventada", "moneda": "MXN"}, follow_redirects=False).status_code == 303
    _espera(c)
    mxn = espacios.todos(s)["MXN"]
    assert _cuenta(mxn) == 3 and _cuenta(s) == 10
    assert not list((s.paths.excel_dir / ".por-revisar").glob("*"))
    r = c.post(f"/moneda/USD/abrir/{'0' * 64}")
    assert r.status_code == 404 and "USD" not in espacios.todos(s)


def test_si_el_fichero_no_dice_la_moneda_se_pregunta(dos):
    """Con una sola se da por buena; con varias, un extracto de una cuenta que no se conoce podría ser de cualquiera."""
    c, s, usd = dos
    sin = DOLARES.replace(b"<CURDEF>USD", b"")
    with closing(repo.connect(s.paths.db_path)) as conn:
        r = save_upload(s.paths.excel_dir, "sin.ofx", sin, s.profiles, conn)
        assert not r.ok and "no dice en qué moneda está" in r.message
        assert save_upload(s.paths.excel_dir, "sin.ofx", sin.replace(b"2222", b"1111").replace(b"7777", b"8"), s.profiles, conn).ok  # su cuenta
    csv = b"Date,Description,Amount,Balance\n05/01/2026,INVENTED GROCER,-12.50,987.50\n03/01/2026,INVENTED CAFE,-5.00,1000.00\n"
    destino = _sube(c, "a.csv", csv, headers={"X-Moneda": "USD"}).headers["HX-Redirect"]
    pagina = c.get(destino).text
    assert "Mira la moneda" in pagina and _formulario(pagina)["moneda"] == "USD"
    assert "Falta decir qué moneda es" in c.post(destino, data={k: v for k, v in {**_formulario(pagina), "cuenta": "X"}.items() if k != "moneda"}).text
    assert "Pasarlo a mis cuentas en euros" in c.post(destino, data={**_formulario(pagina), "cuenta": "X", "moneda": "EUR"}).text


def test_en_la_carpeta_equivocada_pasa_a_la_suya(dos):
    c, s, usd = dos
    (s.paths.excel_dir / "junio.ofx").write_bytes(ofx("USD", "2222", "AMERICAN SHOP", 7777, desde=6, meses=1))
    (s.paths.excel_dir / "libras.ofx").write_bytes(ofx("GBP", "3333", "BRITISH SHOP", 9))
    lineas = []
    watch(s, Path(c.app.state.moooney.paths.config_dir), lineas.append, once=True)
    assert (_cuenta(s), _cuenta(usd)) == (10, 12)
    assert not (s.paths.excel_dir / "junio.ofx").exists() and (usd.paths.excel_dir / "junio.ofx").exists()
    assert (s.paths.excel_dir / "libras.ofx").exists() and any("libras.ofx" in x and "aparte" in x for x in lineas)  # abrirlas lo decide la persona
    with closing(repo.connect(s.paths.db_path)) as conn:
        (s.paths.excel_dir / "x.csv").write_bytes(CSV)
        dudoso = next(o for o in ingest_directory(s.paths.excel_dir, conn, s) if o.filename == "x.csv")
    assert dudoso.error and _cuenta(s) == 10


# ---------- vigilancia, avisos y copias ----------

def test_la_vigilancia_las_lleva_todas_y_lo_dice(dos, monkeypatch, tmp_path):
    c, s, usd = dos
    avisos = []
    monkeypatch.setattr("moooney.automation.notify", lambda t, *a, **k: avisos.append(t) or True)
    monkeypatch.setenv("MOOONEY_OFFSITE_DIR", str(tmp_path / "fuera"))
    monkeypatch.setenv("MOOONEY_BACKUP_KEY", "clave inventada")
    monkeypatch.setattr("moooney.envfile.load_env_files", lambda *_a: {})
    lineas = []
    watch(s, Path(c.app.state.moooney.paths.config_dir), lineas.append, once=True)
    assert len(list_backups(s.paths.backups_dir)) == len(list_backups(usd.paths.backups_dir)) == 1
    assert len(list((tmp_path / "fuera").glob("*.enc"))) == 1 and len(list((tmp_path / "fuera" / "USD").glob("*.enc"))) == 1
    assert {x.split(":")[0] for x in lineas} == {"EUR", "USD"}
    assert {t[-6:] for t in avisos if "sin extracto" in t} == {" (EUR)", " (USD)"}
    for base, comercio in ((s, "TIENDA EUROPEA"), (usd, "AMERICAN SHOP")):
        with closing(repo.connect(list_backups(base.paths.backups_dir)[0].path)) as conn:
            assert {r[0] for r in conn.execute("SELECT DISTINCT concept FROM transactions WHERE amount < 0")} == {f"COMPRA EN {comercio}"}


def test_una_copia_no_se_restaura_sobre_otra_moneda(dos):
    c, s, usd = dos
    copia = make_backup(usd.paths.db_path, usd.paths.backups_dir, reason="manual")
    with pytest.raises(ValueError, match="dólares estadounidenses y estas cuentas, en euros"):
        restore_backup(copia, s.paths.db_path, s.paths.backups_dir)
    assert _cuenta(s) == 10 and not list_backups(s.paths.backups_dir)


def test_una_copia_de_antes_de_abrir_la_segunda_sigue_siendo_de_la_suya(web):  # noqa: F811
    c, s = web
    with closing(repo.connect(s.paths.db_path)):
        pass
    vacia = make_backup(s.paths.db_path, s.paths.backups_dir, reason="manual")
    _sube(c, "euros.ofx", EUROS)
    _espera(c)
    _abre(c, _sube(c, "dolares.ofx", DOLARES))
    _espera(c)
    restore_backup(vacia, s.paths.db_path, s.paths.backups_dir)
    assert _cuenta(s) == 0 and _meta(s)["moneda_fija"] == "EUR" and list(espacios.todos(s)) == ["principal", "USD"]


def test_una_carpeta_a_medias_no_cuenta(dos):
    c, s, usd = dos
    otra = s.paths.db_path.parent / "monedas" / "GBP"
    otra.mkdir()
    shutil.copy(s.paths.db_path, otra / "moooney.db")  # una base de euros en la carpeta de las libras
    repo.connect(s.paths.db_path.parent / "monedas" / "CHF" / "moooney.db").close()  # se cortó antes de apuntar la moneda
    assert list(espacios.todos(s)) == ["principal", "USD"]
    assert espacios.abre(s, "CHF") == "CHF" and "CHF" in espacios.todos(s) and espacios.codigo(espacios.todos(s)["CHF"]) == "CHF"


# ---------- lo común y lo de cada una ----------

def test_las_reglas_son_comunes_y_la_deuda_de_cada_una(dos):
    c, s, usd = dos
    c.post("/merchants/rules", data={"text": "AMERICAN SHOP", "mode": "empieza", "target": "Ocio|cultura"}, headers={"X-Moneda": "principal"})

    def categoria():
        with closing(repo.connect(usd.paths.db_path)) as conn:
            return conn.execute("SELECT DISTINCT category FROM transactions WHERE amount < 0").fetchone()[0]

    assert categoria() == "Ocio"
    c.post("/merchants/rules/delete", data={"pattern": web_rules.read(web_rules.path_for(c.app.state.moooney.paths.rules))[0].pattern}, headers={"X-Moneda": "principal"})
    assert categoria() is None
    c.post("/settings/debt", data={"complete": "1", "limit": "4321"}, headers={"X-Moneda": "USD"})
    assert 'value="4321"' in _ve(c, "/settings", "USD") and 'value="4321"' not in _ve(c, "/settings", "principal")
    assert _meta(usd)["limite_tarjeta"] == "4321" and "limite_tarjeta" not in _meta(s)


# ---------- terminal ----------

def test_terminal(dos):
    c, s, usd = dos
    cfg = str(Path(c.app.state.moooney.paths.config_dir) / "settings.yaml")
    corre = CliRunner().invoke
    r = corre(cli.app, ["--moneda", "usd", "status", "--config", cfg])
    assert r.exit_code == 0 and "USD" in r.output and "EUR" in r.output
    r = corre(cli.app, ["--moneda", "USD", "metrics", "--config", cfg])
    assert "7.777" in r.output and "1.111" not in r.output
    r = corre(cli.app, ["metrics", "--config", cfg])  # la opción no se queda puesta
    assert "1.111" in r.output and "7.777" not in r.output
    r = corre(cli.app, ["--moneda", "GBP", "status", "--config", cfg])
    assert r.exit_code == 1 and "EUR, USD" in r.output
    r = corre(cli.app, ["--moneda", "USD", "budget", "set", "Compras", "77", "--config", cfg])
    assert r.exit_code == 0 and (usd.paths.db_path.parent / "budgets.yaml").is_file()
    r = corre(cli.app, ["--moneda", "USD", "reset", "--yes", "--config", cfg])
    assert r.exit_code == 0 and _cuenta(usd) == 0 and _cuenta(s) == 10
    with closing(repo.connect(usd.paths.db_path)) as conn:
        assert monedas.guardada(conn) == "USD"
        reset_data(conn, usd)


def test_la_memoria_de_cada_base_es_suya(dos):
    c, s, usd = dos
    a, b, a2, b2 = (_lee(_ve(c, "/trends", m)) for m in ("principal", "USD", "principal", "USD"))
    assert a == a2 and b == b2 and a != b
