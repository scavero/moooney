"""Revisión de seguridad de la 2.10.2: quién entra, qué ficheros se aceptan y qué queda en el disco. Datos inventados."""

import io
import os
import re
import sqlite3
import threading
import time
import zipfile

import httpx
import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook
from typer.testing import CliRunner

from moooney import automation, cli, envfile
from moooney.categorize.normalize import clean_concept
from moooney.config import ParserSettings
from moooney.db import backup, repo
from moooney.demo import build_demo
from moooney.enrich.providers import GooglePlacesProvider, ProviderError, RateLimiter
from moooney.enrich.settings import EnrichmentSettings
from moooney.ingest.detect import list_excel_files
from moooney.ingest.leer import leer_extracto
from moooney.ingest.operaciones import forma_interna
from moooney.ingest.parse_santander import ParseError, _read_rows
from moooney.llm.anonymize import AnonymizeError, assert_safe_text
from moooney.llm.client import offline_enabled
from moooney.web import auth
from moooney.web.app import create_app
from tests.test_phase5 import REPO_CONFIG

VARIABLES = ("MOOONEY_USER", "MOOONEY_PASSWORD", "MOOONEY_TOTP_SECRET", "MOOONEY_AUTH_HEADER", "MOOONEY_TRUSTED_PROXIES", "MOOONEY_AGENT_USER",
             "MOOONEY_AGENT_PASSWORD")
CLAVE = {"MOOONEY_USER": "ana", "MOOONEY_PASSWORD": "clave-de-prueba"}
ENTRA = {"user": "ana", "password": "clave-de-prueba"}
MAL = {"user": "ana", "password": "mal"}


@pytest.fixture
def demo(tmp_path, monkeypatch):
    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    return build_demo(tmp_path / "demo", source_config=REPO_CONFIG, months=3)


@pytest.fixture
def web(demo, monkeypatch):
    def abre(desde="127.0.0.1", **variables):
        for v in VARIABLES:
            monkeypatch.setenv(v, variables.get(v, ""))
        return TestClient(create_app(demo), follow_redirects=False, client=(desde, 5), base_url="http://192.168.1.20:8765")
    return abre


@pytest.mark.parametrize("variables", [
    {"MOOONEY_USER": "ana"}, {"MOOONEY_PASSWORD": "x"}, {"MOOONEY_TOTP_SECRET": "JBSWY3DPEHPK3PXP"}, {"MOOONEY_AUTH_HEADER": "Remote-User"},
    {"MOOONEY_AGENT_USER": "a", "MOOONEY_AGENT_PASSWORD": "b"}, {**CLAVE, "MOOONEY_AGENT_USER": "a"}, {**CLAVE, "MOOONEY_TOTP_SECRET": "no vale 1"},
    {**CLAVE, "MOOONEY_TRUSTED_PROXIES": "mi-proxy"}])
def test_un_acceso_a_medias_no_arranca(web, variables):
    with pytest.raises(auth.AccesoIncompleto):
        web(**variables)


def test_en_la_red_sin_clave_hay_que_pedirlo(demo, monkeypatch):
    arrancadas = []
    monkeypatch.setattr("uvicorn.run", lambda *a, **k: arrancadas.append(k["host"]))
    monkeypatch.setattr(cli.Path, "exists", lambda p, real=cli.Path.exists: False if str(p) == "/.dockerenv" else real(p))
    for v in VARIABLES:
        monkeypatch.setenv(v, "")
    orden = ["web", "--no-open", "--config", str(demo), "--host"]
    r = CliRunner().invoke(cli.app, [*orden, "0.0.0.0"])
    assert r.exit_code == 1 and "--sin-clave" in r.output and not arrancadas
    assert CliRunner().invoke(cli.app, [*orden, "0.0.0.0", "--sin-clave"]).exit_code == 0
    assert CliRunner().invoke(cli.app, [*orden, "127.0.0.1"]).exit_code == 0
    monkeypatch.setenv("MOOONEY_USER", "ana")
    r = CliRunner().invoke(cli.app, [*orden, "127.0.0.1"])
    assert r.exit_code == 1 and "MOOONEY_PASSWORD" in r.output
    assert arrancadas == ["0.0.0.0", "127.0.0.1"]


def test_el_aviso_de_red_sin_clave_sale_con_datos(web):
    with web() as c:
        assert "sin contraseña" in c.get("/transactions").text
        assert "sin contraseña" not in c.get("/transactions", headers={"Host": "localhost"}).text


def test_el_limite_cuenta_la_red_ipv6_y_solo_cree_al_proxy(web):
    with web("10.0.0.2", **CLAVE, MOOONEY_TRUSTED_PROXIES="10.0.0.2") as c:
        codigos = [c.post("/login", data=MAL, headers={"X-Forwarded-For": f"2001:db8::{i + 1}"}).status_code for i in range(6)]
        assert codigos == [401] * 5 + [429]
        assert c.post("/login", data=ENTRA, headers={"X-Forwarded-For": "2001:db8:0:1::1"}).status_code == 303
    with web("192.168.1.66", **CLAVE) as c:  # directo al puerto: la dirección que diga ser no cuenta
        assert [c.post("/login", data=MAL, headers={"X-Forwarded-For": f"203.0.113.{i}"}).status_code for i in range(6)] == [401] * 5 + [429]


def test_los_codigos_fallidos_cuentan_aunque_cambie_de_direccion(web):
    with web("10.0.0.2", **CLAVE, MOOONEY_TRUSTED_PROXIES="10.0.0.2", MOOONEY_TOTP_SECRET="JBSWY3DPEHPK3PXP") as c:
        prueba = [c.post("/login", data={**ENTRA, "code": "x"}, headers={"X-Forwarded-For": f"203.0.113.{i}"}).status_code for i in range(6)]
        assert prueba == [401] * 5 + [429]
        assert c.post("/login", data=MAL, headers={"X-Forwarded-For": "203.0.113.99"}).status_code == 401  # sin la contraseña no se bloquea a nadie


def test_salir_y_el_segundo_factor_cierran_la_sesion_copiada(web):
    with web(**CLAVE) as c:
        c.post("/login", data=ENTRA)
        copia = {"Cookie": f"{auth.COOKIE}={c.cookies[auth.COOKIE]}"}
        time.sleep(1.1)  # la sesión se distingue por el segundo en que caduca
        c.cookies.clear()
        c.post("/login", data=ENTRA)
        otra = {"Cookie": f"{auth.COOKIE}={c.cookies[auth.COOKIE]}"}
        c.cookies.clear()
        assert c.get("/transactions", headers=copia).status_code == 200
        assert c.post("/logout", headers=copia).status_code == 303
        assert c.get("/transactions", headers=copia).status_code == 303
        assert c.get("/transactions", headers=otra).status_code == 200  # la de otro equipo sigue
    with web(**CLAVE) as c:  # y reiniciar no la revive
        assert c.get("/transactions", headers=copia).status_code == 303
        assert c.get("/transactions", headers=otra).status_code == 200
    with web(**CLAVE, MOOONEY_TOTP_SECRET="JBSWY3DPEHPK3PXP") as c:
        assert c.get("/transactions", headers=otra).status_code == 303


def test_lo_que_responde_la_entrada_tambien_lleva_cabeceras(web):
    with web(**CLAVE) as c:
        for r in (c.get("/transactions"), c.get("/transactions", headers={"HX-Request": "true"}), c.post("/login", content=b"x" * 20_000)):
            assert "Content-Security-Policy" in r.headers and r.headers["Cache-Control"] == "no-store", r.status_code


@pytest.mark.parametrize("destino", ["//otro.sitio", "/\t/otro.sitio", "/\n/otro.sitio", "/\\otro.sitio", "https://otro.sitio"])
def test_no_se_sale_de_la_web_al_entrar(destino):
    assert auth.safe_next(destino) == "/"
    assert auth.safe_next("/transactions?q=café con leche") == "/transactions?q=café con leche"


def test_datos_raros_no_son_un_error_interno(web):
    enorme = 10 ** 30
    with web() as c:
        c.headers["Host"] = "localhost"
        assert c.post(f"/transactions/removed/{enorme}/restore").status_code == 404
        r = c.get("/transactions/export.csv", params={"category": "€ Ł\r\nX: 1"})
        assert r.status_code == 200 and "\n" not in r.headers["Content-Disposition"] and "X" not in r.headers
        assert c.get("/chat/next").status_code == 405  # otra web no puede gastar el modelo con un enlace
        c.headers["Content-Length"] = str(200 * 2**20)
        assert c.post("/pipeline/upload").status_code == 413


def test_corregir_un_comercio_con_simbolos_no_falla(web, demo):
    from moooney.config import load_settings
    conn = repo.connect(load_settings(demo).paths.db_path)
    with conn:
        conn.execute("UPDATE transactions SET concept_clean = 'TIENDA € Ł' WHERE id = (SELECT MIN(id) FROM transactions)")
        conn.execute("INSERT INTO merchants (key, category, source, updated_at) VALUES ('TIENDA € Ł', 'Otros', 'llm', 't')")
    conn.close()
    with web() as c:
        r = c.post("/merchants/TIENDA € Ł/category", data={"category": "Compras"}, headers={"Host": "localhost"})
        assert r.status_code == 200 and "&#8364;" in r.headers["X-Toast"]


# ---------- ficheros ----------

def _xlsx_que_salta(fila: int) -> bytes:
    base, out = io.BytesIO(), io.BytesIO()
    wb = Workbook()
    wb.active["A1"] = "x"
    wb.save(base)
    with zipfile.ZipFile(base) as zi, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zo:
        for n in zi.namelist():
            d = re.sub(rb"<dimension[^>]*>", b"", zi.read(n))
            if n.endswith("sheet1.xml"):
                d = re.sub(rb"<sheetData>.*</sheetData>", b'<sheetData><row r="%d"><c r="A%d"><v>1</v></c></row></sheetData>' % (fila, fila), d, flags=re.S)
            zo.writestr(n, d)
    return out.getvalue()


def test_un_excel_diminuto_no_llena_la_memoria():
    nada = ParserSettings(columns={c: [] for c in ("date", "value_date", "concept", "amount", "balance")})
    with pytest.raises(ParseError, match="demasiado grande"):
        _read_rows(_xlsx_que_salta(2_000_000_000), nada)
    assert len(_read_rows(_xlsx_que_salta(5_000), nada)[1]) == 5_000


@pytest.mark.parametrize("concepto", ["-" * 100_000, "TRANSFERENCIA DE X, CONCEPTO " + "A " * 50_000, "COMPRA EN " + "A-" * 50_000 + " 10:00"])
def test_un_concepto_larguisimo_no_para_la_web(concepto):
    t = time.perf_counter()
    clean_concept(forma_interna(concepto, None, None, -1.0))
    assert time.perf_counter() - t < 2


def test_la_carpeta_tiene_los_mismos_limites_que_la_subida(tmp_path):
    grande = tmp_path / "grande.csv"
    with grande.open("wb") as f:
        f.truncate(21 * 2**20)
    with pytest.raises(ParseError, match="20 MB"):
        leer_extracto(grande, [], None)
    bomba = tmp_path / "bomba.xlsx"
    with zipfile.ZipFile(bomba, "w", zipfile.ZIP_DEFLATED) as z, z.open("xl/workbook.xml", "w") as f:
        for _ in range(201):
            f.write(bytes(2**20))
    with pytest.raises(ParseError, match="demasiado grande"):
        leer_extracto(bomba, [], None)
    with pytest.raises(ParseError):  # firma de .xls y basura detrás
        leer_extracto(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x07" * 5000, [ParserSettings(columns={c: [] for c in ("date", "value_date", "concept", "amount", "balance")})], None)
    if os.name != "nt":
        (tmp_path / "enlace.csv").symlink_to(grande)
        assert [p.name for p in list_excel_files(tmp_path)] == ["bomba.xlsx", "grande.csv"]


# ---------- disco, claves y red ----------

def test_la_copia_cifrada_no_pasa_en_claro_por_el_destino(tmp_path, monkeypatch):
    base, nube = tmp_path / "moooney-20260101-000000.db", tmp_path / "nube"
    repo.connect(base).close()
    abiertas = []
    real = sqlite3.connect
    monkeypatch.setattr(backup.sqlite3, "connect", lambda p, *a, **k: abiertas.append(p) or real(p, *a, **k))
    backup.encrypt_backup(base, nube, "clave inventada")
    assert abiertas and all(p.parent != nube for p in abiertas)
    assert [p.name for p in nube.iterdir()] == [base.name + ".enc"] and not base.with_suffix(".check").exists()


def test_restaurar_no_trae_los_disparadores_de_otro(tmp_path):
    mala, mia = tmp_path / "mala.db", tmp_path / "mia.db"
    conn = repo.connect(mala)
    propios = {r[0]: r[1] for r in conn.execute("SELECT name, sql FROM sqlite_master WHERE type = 'trigger'")}
    conn.executescript('CREATE TRIGGER "raro ""x" AFTER INSERT ON transactions BEGIN UPDATE transactions SET amount = 0; END;'
                       "DROP TRIGGER flujo_al_entrar; CREATE TRIGGER flujo_al_entrar AFTER INSERT ON transactions BEGIN DELETE FROM goals; END;"
                       "CREATE VIEW v AS SELECT 1;")
    conn.close()
    backup.restore_backup(mala, mia, tmp_path / "copias")
    with sqlite3.connect(mia) as c:
        assert {r[0]: r[1] for r in c.execute("SELECT name, sql FROM sqlite_master WHERE type IN ('trigger', 'view')")} == propios
    c.close()


@pytest.mark.skipif(os.name == "nt", reason="Windows no tiene estos permisos")
def test_la_base_y_las_copias_son_solo_del_usuario(tmp_path, demo):
    from moooney.config import load_settings
    rutas = load_settings(demo).paths
    rutas.db_path.chmod(0o644)
    antes = os.umask(0o022)
    try:
        r = CliRunner().invoke(cli.app, ["backup", "--config", str(demo)])
        assert r.exit_code == 0, r.output
    finally:
        os.umask(antes)
    assert rutas.db_path.stat().st_mode & 0o077 == 0 and rutas.backups_dir.stat().st_mode & 0o077 == 0
    assert all(p.stat().st_mode & 0o077 == 0 for p in rutas.backups_dir.iterdir())


def test_env_sin_variables_coladas_ni_carreras(tmp_path):
    env = tmp_path / ".env"
    for malo in ("a\u2028MOOONEY_NTFY_URL=x", "a\nB=1", "a\x85B=1", "a\n"):
        with pytest.raises(ValueError):
            envfile.save_env_value(env, "LITELLM_API_KEY", malo)
    assert not env.exists()
    errores = []

    def guarda(n):
        try:
            for i in range(15):
                envfile.save_env_value(env, f"V{n}", str(i))
        except Exception as e:  # cualquiera es un fallo
            errores.append(e)

    hilos = [threading.Thread(target=guarda, args=(n,)) for n in range(4)]
    [h.start() for h in hilos]
    [h.join() for h in hilos]
    assert not errores and envfile.parse_env(env.read_text()) == {f"V{n}": "14" for n in range(4)}
    assert os.name == "nt" or env.stat().st_mode & 0o077 == 0


def test_sin_conexion_lo_corta_todo_lo_escriba_como_lo_escriba(monkeypatch):
    for v, puesto in (("1", True), ("true", True), ("1 ", True), ("YES", True), ("sí", True), ("0", False), ("", False), ("False", False), ("no", False)):
        monkeypatch.setenv("MOOONEY_OFFLINE", v)
        assert offline_enabled() is puesto, v
    monkeypatch.setenv("MOOONEY_NTFY_URL", "http://127.0.0.1:9/tema")
    enviados = []
    red = httpx.MockTransport(lambda r: enviados.append(r) or httpx.Response(200))
    assert automation.notify("prueba", transport=red) and len(enviados) == 1
    monkeypatch.setenv("MOOONEY_OFFLINE", "true")
    assert not automation.notify("prueba", transport=red) and len(enviados) == 1


def test_la_clave_de_google_no_sigue_a_otro_sitio(monkeypatch):
    monkeypatch.setenv("MOOONEY_OFFLINE", "")
    monkeypatch.setenv("GOOGLE_PLACES_API_KEY", "inventada")
    vistos = []

    def responde(r):
        vistos.append(r.url.host)
        return httpx.Response(307, headers={"Location": "https://otro.example/"})

    with pytest.raises(ProviderError):
        GooglePlacesProvider(EnrichmentSettings(), RateLimiter(0), httpx.MockTransport(responde)).lookup("TIENDA LUNA")
    assert vistos == ["places.googleapis.com"]


@pytest.mark.parametrize("dato", ["NO00 0000 0000 000", "BE00 0000 0000 0000", "+33 6 12 34 56 78", "06 12 34 56 78", "+44 7700 900123", "07700 900 123", "123-45-6789"])
def test_la_barrera_conoce_formatos_de_fuera(dato):
    with pytest.raises(AnonymizeError):
        assert_safe_text(f"llama a {dato} mañana", max_chars=200)


@pytest.mark.parametrize("texto", ["gasté 1.234,56 € en 2026", "+1.234,56 € y +12 %", "de 2025-10 a 2026-03", "EN24 SUPERMERCADO", "2026-01-15..2026-03-10", "100 200 300"])
def test_la_barrera_no_frena_cifras_normales(texto):
    assert assert_safe_text(texto, max_chars=200) == texto
