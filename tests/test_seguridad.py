"""Seguridad web. Demo sintética."""

import html
import io
import os
import re
import time
from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient
from openpyxl import Workbook

from moooney import cli, envfile
from moooney.demo import build_demo
from moooney.enrich.providers import DuckDuckGoProvider, ProviderError, RateLimiter
from moooney.enrich.settings import EnrichmentSettings
from moooney.export import _texto
from moooney.ingest import parse_santander
from moooney.ingest.formatos import lee_formato
from moooney.ingest.load import _write_clean_csv
from moooney.ingest.tablas import lee_tabla
from moooney.llm.anonymize import AnonymizeError, assert_safe_text
from moooney.llm.client import BASE_URL_ENV, MODEL_ENV
from moooney.web import auth
from moooney.web.app import HERE, create_app, md_html
from tests.test_phase5 import REPO_CONFIG


@pytest.fixture
def app_con_clave(tmp_path, monkeypatch):
    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    monkeypatch.setenv("MOOONEY_USER", "ana")
    monkeypatch.setenv("MOOONEY_PASSWORD", "clave-de-prueba")
    return create_app(build_demo(tmp_path / "demo", source_config=REPO_CONFIG, months=3))


def test_login_se_bloquea_tras_cinco_fallos(app_con_clave, monkeypatch):
    monkeypatch.setenv("MOOONEY_TRUSTED_PROXIES", "10.0.0.1")
    with TestClient(app_con_clave, follow_redirects=False, client=("10.0.0.1", 5)) as c:
        for _ in range(5):
            assert c.post("/login", data={"user": "ana", "password": "mal"}).status_code == 401
        r = c.post("/login", data={"user": "ana", "password": "clave-de-prueba"})
        assert r.status_code == 429 and "Demasiados intentos" in r.text  # ni la buena entra durante el bloqueo
        # otra IP (tras el proxy) no está bloqueada
        r = c.post("/login", data={"user": "ana", "password": "clave-de-prueba"},
                   headers={"X-Forwarded-For": "10.0.0.9"})
        assert r.status_code == 303


def test_post_desde_otro_sitio_se_rechaza(app_con_clave):
    with TestClient(app_con_clave, follow_redirects=False) as c:
        r = c.post("/login", data={"user": "ana", "password": "clave-de-prueba"},
                   headers={"Origin": "https://malo.example"})
        assert r.status_code == 403
        r = c.post("/login", data={"user": "ana", "password": "clave-de-prueba"},
                   headers={"Origin": "http://testserver"})
        assert r.status_code == 303
        assert c.post("/logout", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
        h = c.get("/health").headers
        assert h["X-Frame-Options"] == "DENY" and h["X-Content-Type-Options"] == "nosniff"


def test_cuenta_aparte_para_un_agente(tmp_path, monkeypatch):
    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    monkeypatch.setenv("MOOONEY_AGENT_USER", "agente")
    monkeypatch.setenv("MOOONEY_AGENT_PASSWORD", "clave-del-agente")
    monkeypatch.delenv("MOOONEY_USER", raising=False)
    assert auth.accounts() == []  # sola no abre nada
    monkeypatch.setenv("MOOONEY_USER", "ana")
    monkeypatch.setenv("MOOONEY_PASSWORD", "clave-de-prueba")
    settings = build_demo(tmp_path / "demo", source_config=REPO_CONFIG, months=3)
    with TestClient(create_app(settings), follow_redirects=False) as c:
        assert c.post("/login", data={"user": "agente", "password": "clave-de-prueba"}).status_code == 401
        assert c.post("/login", data={"user": "ana", "password": "clave-del-agente"}).status_code == 401
        assert c.get("/transactions").status_code == 303
        assert c.post("/login", data={"user": "agente", "password": "clave-del-agente"}).status_code == 303
        assert c.get("/transactions").status_code == 200
        cookie = c.cookies[auth.COOKIE]
    monkeypatch.delenv("MOOONEY_AGENT_USER")
    monkeypatch.delenv("MOOONEY_AGENT_PASSWORD")  # al retirarla, su sesión deja de valer
    with TestClient(create_app(settings), follow_redirects=False, cookies={auth.COOKIE: cookie}) as c:
        assert c.get("/transactions").status_code == 303


def test_la_sesion_depende_del_secreto_del_servidor(monkeypatch):
    creds = ("ana", "clave")
    monkeypatch.setenv("MOOONEY_SESSION_SECRET", "uno")
    t = auth.make_token(creds)
    assert auth.valid_token(creds, t)
    monkeypatch.setenv("MOOONEY_SESSION_SECRET", "otro")
    assert not auth.valid_token(creds, t)


def test_env_no_admite_saltos_de_linea(tmp_path):
    with pytest.raises(ValueError):
        envfile.save_env_value(tmp_path / ".env", "LITELLM_API_KEY", "sk\nMOOONEY_USER=intruso")
    assert not (tmp_path / ".env").exists()


def test_el_html_del_modelo_no_se_ejecuta():
    out = md_html("**bien** <script>alert(1)</script> & <img src=x onerror=y>")
    assert "<script>" not in out and "<img" not in out and "<strong>bien</strong>" in out


def test_el_modelo_no_puede_colar_enlaces_ni_imagenes():
    for malo in ("[pulsa](javascript:alert(1))", "![x](https://malo.example/?s=1.563)", "[a](https://malo.example)", "[r][r]\n\n[r]: javascript:alert(1)",
                 "[r]\n\n[r]: javascript:alert(1)", "![r]\n\n[r]: https://malo.example", "![x][r]\n\n[r]: https://malo.example", "<javascript:alert(1)>",
                 "<https://malo.example>", "| a |\n|---|\n| ![x](https://malo.example) |"):
        out = md_html(malo, ("tables",))
        assert "href" not in out and "src" not in out and "<img" not in out, malo


def test_chrome_no_ofrece_traducir(app_con_clave):
    """Al aceptar la oferta, el texto de la página puede salir hacia Google; `translate="no"` solo no la quita."""
    marca = '<meta name="google" content="notranslate">'
    with TestClient(app_con_clave) as c:
        assert marca in c.get("/login").text
        c.post("/login", data={"user": "ana", "password": "clave-de-prueba"})
        assert marca in c.get("/settings").text


def test_inventar_direcciones_no_salta_el_limite_de_intentos(app_con_clave):
    with TestClient(app_con_clave, follow_redirects=False) as c:  # el proxy añade la suya (10.0.0.9) detrás de las que mande quien llama
        codigos = [c.post("/login", data={"user": "ana", "password": "mal"},
                          headers={"X-Forwarded-For": f"203.0.113.{i}, 10.0.0.9"}).status_code for i in range(6)]
    assert codigos == [401] * 5 + [429]


def test_csv_sin_formulas():
    assert [_texto(v) for v in ("=HYPERLINK(1)", "+1", "-2", "@x", "MERCADONA", None)] == [
        "'=HYPERLINK(1)", "'+1", "'-2", "'@x", "MERCADONA", ""]


def test_post_con_origin_null_se_rechaza(app_con_clave):
    with TestClient(app_con_clave, follow_redirects=False) as c:
        r = c.post("/login", data={"user": "ana", "password": "clave-de-prueba"},
                   headers={"Origin": "null"})
        assert r.status_code == 403


def test_proxy_auth_sin_creds_en_login_no_rompe(tmp_path, monkeypatch):
    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    monkeypatch.delenv("MOOONEY_USER", raising=False)
    monkeypatch.delenv("MOOONEY_PASSWORD", raising=False)
    monkeypatch.setenv("MOOONEY_AUTH_HEADER", "Remote-User")
    monkeypatch.setenv("MOOONEY_TRUSTED_PROXIES", "10.0.0.0/24")
    app = create_app(build_demo(tmp_path / "demo_proxy", source_config=REPO_CONFIG, months=3))
    with TestClient(app, follow_redirects=False) as c:
        c.cookies.set(auth.COOKIE, "9999999999.abc")
        r = c.get("/login")
        assert r.status_code == 401
    assert not auth.valid_token(None, "9999999999.abc")


def test_la_direccion_no_cuela_html_en_la_pagina(app_con_clave):
    malo = "<img src=x onerror=alert(1)>"
    with TestClient(app_con_clave) as c:
        c.post("/login", data={"user": "ana", "password": "clave-de-prueba"})
        r = c.get("/transactions", params=dict.fromkeys(("flow", "category", "key", "q", "account", "month", "deshecho"), malo))
        assert r.status_code == 200 and "&lt;img" in r.text and malo not in r.text
    # `_` no escapa su texto: en una plantilla, solo con frases escritas ahí; las variables, con `rotula`
    for f in Path(HERE / "templates").rglob("*.html"):
        assert not re.search(r"(?<!\w)(?:_|ngettext)\([^'\"]", f.read_text(encoding="utf-8")), f.name


def test_la_direccion_no_cuela_codigo_en_la_cola_de_comercios(app_con_clave):
    with TestClient(app_con_clave) as c:
        c.post("/login", data={"user": "ana", "password": "clave-de-prueba"})
        r = c.get("/merchants", params={"mode": "a');alert(1);//", "queue": "b');alert(2);//"})
    al_corregir = [html.unescape(x) for x in re.findall(r'hx-on::after-request="([^"]*)"', r.text)]  # lo que evaluaría htmx
    assert al_corregir and all("');alert" not in x for x in al_corregir)


def test_un_fichero_pequeno_no_deja_la_web_colgada():
    """Con 40 almohadillas, 100 bytes, buscar si era un QIF no terminaba nunca y paraba todas las páginas."""
    antes = time.perf_counter()
    lee_tabla(b"# " * 26 + b"1;2\n3;4\n")
    assert time.perf_counter() - antes < 2
    assert lee_tabla(b"# de prueba\n\n# otra\n!Type:Bank\nD01/10/2026\nT-1.00\nPX\n^\n")[0] == "QIF"


def test_un_excel_pequeno_no_llena_la_memoria(monkeypatch):
    """100 KB con una celda en la última columna de cada fila ocupaban varios GB al leerlos."""
    monkeypatch.setattr(parse_santander, "MAX_CELDAS", 50_000, raising=False)
    libro = Workbook()
    for fila in range(1, 5):
        libro.active.cell(fila, 16_384, 1)
    f = io.BytesIO()
    libro.save(f)
    with pytest.raises(parse_santander.ParseError, match="demasiado grande"):
        lee_tabla(f.getvalue())


def test_otra_web_no_deshace_correcciones(app_con_clave):
    """«Deshacer» es un enlace: bastaba con poner esa dirección en una imagen o un enlace de otra página."""
    with TestClient(app_con_clave) as c:
        c.post("/login", data={"user": "ana", "password": "clave-de-prueba"})
        c.post("/merchants/MERCADONA/category", data={"category": "Compras|online"})

        def deshace(**cabeceras):
            r = c.get("/transactions?key=MERCADONA&undo=1", headers={k.replace("_", "-"): v for k, v in cabeceras.items()})
            return "Corrección deshecha" in r.text
        assert not deshace(Sec_Fetch_Site="cross-site") and not deshace(Referer="https://malo.example/") and not deshace()
        assert deshace(Referer="http://testserver/merchants")


def test_vaciar_el_servidor_no_deja_la_clave_para_el_siguiente(tmp_path, monkeypatch):
    for nombre in ("LITELLM_API_KEY", BASE_URL_ENV, *MODEL_ENV.values()):
        monkeypatch.setenv(nombre, "")
    datos = tmp_path / "demo" / ".env"
    with TestClient(create_app(build_demo(tmp_path / "demo", source_config=REPO_CONFIG, months=3))) as c:
        for url, clave in (("https://uno.example/v1", "clave-de-uno"), ("", ""), ("https://dos.example/v1", "")):
            c.post("/settings/llm", data={"url": url, "key": clave, "redaccion": "m"})
    guardado = envfile.parse_env(datos.read_text(encoding="utf-8"))
    assert guardado["LITELLM_BASE_URL"] == "https://dos.example/v1" and not guardado["LITELLM_API_KEY"]


def test_sin_sesion_no_se_puede_mandar_un_fichero_a_la_entrada(app_con_clave):
    datos = {"user": "ana", "password": "clave-de-prueba"}
    with TestClient(app_con_clave, follow_redirects=False) as c:
        assert c.post("/login", data=datos, files={"x": b"0" * 100_000}).status_code == 413
        assert c.post("/login", content=iter([b"user=ana&password=clave-de-prueba"]),  # a trozos, sin decir cuánto ocupa
                      headers={"Content-Type": "application/x-www-form-urlencoded"}).status_code == 413
        assert c.post("/login", data=datos).status_code == 303


def test_desde_este_equipo_no_se_finge_ser_el_proxy(tmp_path, monkeypatch):
    """Por debajo está uvicorn, que de serie se cree el X-Forwarded-For de quien llama desde 127.0.0.1."""
    for nombre, valor in (("MOOONEY_USER", ""), ("MOOONEY_PASSWORD", ""), ("MOOONEY_AUTH_HEADER", "Remote-User"),
                          ("MOOONEY_TRUSTED_PROXIES", "10.0.0.5"), ("MOOONEY_ALLOWED_HOSTS", "testserver")):
        monkeypatch.setenv(nombre, valor)
    monkeypatch.setenv("MOOONEY_CONFIG", "")  # lo cambia el arranque
    arranque = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **opciones: arranque.update(app=app, **opciones))
    cli.web(host="127.0.0.1", port=8765, open_browser=False, reload=False, demo=False,
            config=build_demo(tmp_path / "demo", source_config=REPO_CONFIG, months=3))
    servidor = uvicorn.Config(**arranque)
    servidor.load()

    def entra(desde):
        cabeceras = {"Remote-User": "ana", "X-Forwarded-For": "10.0.0.5"}
        return TestClient(servidor.loaded_app, client=(desde, 5000)).get("/transactions", headers=cabeceras).status_code
    assert entra("127.0.0.1") == 401 and entra("10.0.0.5") == 200


@pytest.mark.parametrize("codificacion", ["utf-8", "utf-16"])
def test_un_xml_con_entidades_se_rechaza(codificacion):
    xml = f'''<?xml version="1.0" encoding="{codificacion}"?><!DOCTYPE d [<!ENTITY a "TIENDA">]>
        <Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.02">&a;</Document>'''
    with pytest.raises(parse_santander.ParseError, match="definiciones"):
        lee_formato(xml.encode(codificacion))


def test_a_un_modelo_no_va_un_numero_personal_escrito_de_otra_forma():
    for malo in ("612 34 56 78", "612.34.56.78", "3700 000000 00000", "1111\u00a01111\u00a01111\u00a01112", "1111_1111_1111_1112",
                 "12.345.678-Z", "12.345.678z", "12 345 678 Z", "X-1234567-L", "x1234567l"):
        with pytest.raises(AnonymizeError):
            assert_safe_text(f"¿esto es mío: {malo}?", max_chars=100)
    for bueno in ("gasté 1.234.567 y ahorré 2.000 €", "del 2026-10-05 al 2026-11-06", '{"m":"2026-10","t":1234.5}', "2024 2025 2026", "de 612 a 634 €"):
        assert assert_safe_text(bueno, max_chars=100) == bueno


def test_una_cookie_o_un_codigo_raros_no_dan_error(app_con_clave, monkeypatch):
    monkeypatch.setenv("MOOONEY_TOTP_SECRET", auth.new_totp_secret())
    with TestClient(app_con_clave, follow_redirects=False) as c:
        for rara in (b"9\xb2.abc", b"9999999999.\xe9", b"1" * 5000 + b".abc", b"."):
            assert c.get("/transactions", headers={b"Cookie": auth.COOKIE.encode() + b"=" + rara}).status_code == 303
        assert c.post("/login", data={"user": "ana", "password": "clave-de-prueba", "code": "ñ"}).status_code == 401


@pytest.mark.skipif(os.name == "nt", reason="en Windows los permisos son de la carpeta")
def test_las_claves_no_pasan_por_un_fichero_que_lean_otros(tmp_path, monkeypatch):
    modos, escribe = [], Path.write_text

    def mira(ruta, *args, **kwargs):
        n = escribe(ruta, *args, **kwargs)
        modos.append(ruta.stat().st_mode & 0o777)
        return n
    monkeypatch.setattr(Path, "write_text", mira)
    envfile.save_env_value(tmp_path / ".env", "LITELLM_API_KEY", "inventada")
    assert modos == [0o600] and (tmp_path / ".env").stat().st_mode & 0o777 == 0o600


def test_buscar_en_duckduckgo_no_pregunta_a_otros(monkeypatch):
    from ddgs.ddgs import DDGS  # la de verdad: la de `ddgs` es un envoltorio

    monkeypatch.setenv("MOOONEY_OFFLINE", "0")
    preguntados, elige = [], DDGS._get_engines

    def anota(self, categoria, motores):
        preguntados.extend(type(m).name for m in elige(self, categoria, motores))
        return []  # sin red
    monkeypatch.setattr(DDGS, "_get_engines", anota)
    with pytest.raises(ProviderError):
        DuckDuckGoProvider(EnrichmentSettings(), RateLimiter(0)).lookup("TIENDA INVENTADA")
    assert preguntados == ["duckduckgo"]


def test_el_csv_limpio_tampoco_lleva_formulas(tmp_path):
    mov = {"date": "2026-10-01", "value_date": None, "concept": "=HYPERLINK(1)", "amount": -1.0, "balance": None, "account": "****0000"}
    assert ",'=HYPERLINK(1)," in _write_clean_csv([mov], tmp_path, "0" * 64).read_text(encoding="utf-8")
