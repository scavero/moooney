"""El primer arranque: una pantalla para empezar, en el idioma del navegador, y quien ya usa moooney no nota nada."""

import re
import time
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from moooney import idioma
from moooney.db import repo
from moooney.envfile import parse_env
from moooney.web.app import create_app
from tests.conftest import make_santander_xlsx

REPO_CONFIG = Path(__file__).resolve().parent.parent / "config"
INGLES = {"Accept-Language": "en-GB,en;q=0.9,es;q=0.8"}


@pytest.fixture
def config(tmp_path, monkeypatch):
    for nombre in (idioma.VARIABLE, "MOOONEY_USER", "MOOONEY_PASSWORD", "MOOONEY_AUTH_HEADER"):
        monkeypatch.setenv(nombre, "")  # para que al acabar vuelva a como estaba, aunque la web lo cambie
        monkeypatch.delenv(nombre)
    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    cfg = tmp_path / "config"
    cfg.mkdir()
    for f in REPO_CONFIG.glob("*.yaml"):
        (cfg / f.name).write_bytes(f.read_bytes())
    ajustes = yaml.safe_load((cfg / "settings.yaml").read_text(encoding="utf-8"))
    d = tmp_path / "data"
    ajustes["paths"] = {"excel_dir": str(d / "excel"), "clean_dir": str(d / "clean"), "db_path": str(d / "moooney.db"),
                        "reports_dir": str(d / "reports"), "backups_dir": str(d / "backups")}
    (cfg / "settings.yaml").write_text(yaml.safe_dump(ajustes), encoding="utf-8")
    return cfg / "settings.yaml"


def _sube(c, tmp_path, **k):
    make_santander_xlsx(tmp_path / "enero.xlsx")
    r = c.post("/pipeline/upload", files={"files": ("enero.xlsx", (tmp_path / "enero.xlsx").read_bytes())}, **k)
    job = re.search(r'id="job-([^"]+)"', r.text)[1]
    for _i in range(200):
        r = c.get(f"/pipeline/jobs/{job}", **k)
        if 'data-job-status="running"' not in r.text:
            return r.text
        time.sleep(0.05)
    raise AssertionError("no termina")


def test_vacia_pide_el_primer_extracto_y_la_demo_es_un_enlace(config, tmp_path):
    with TestClient(create_app(config), base_url="http://127.0.0.1") as c:
        t = c.get("/").text
        assert "Empieza con un extracto" in t and 'id="upload-form"' in t and str(tmp_path / "data") in t
        assert "Datos de demostración" not in t and "MOOONEY_PASSWORD" not in t and ">English<" in t
        assert "Datos de demostración" in c.get("/?month=2026-09").text  # un enlace de la propia demo
        assert "Datos de demostración" in c.get("/?demo=1").text
        assert "terminado" in _sube(c, tmp_path)
        t = c.get("/").text
        assert "Empieza con un extracto" not in t and "Datos de demostración" not in t and "2025" in t


def test_al_revisar_el_primer_extracto_se_ve_lo_que_pone_el_banco_y_nada_de_la_demo(config):
    csv = b"Date,Description,Amount,Balance,Currency\n2026-11-02,PAYROLL ACME INC,3200.00,4200.00,USD\n2026-11-04,WHOLE FOODS,-84.20,4115.80,USD\n"
    with TestClient(create_app(config), base_url="http://127.0.0.1") as c:
        r = c.post("/pipeline/upload", files={"files": ("us.csv", csv)}, headers={"HX-Request": "true"})
        t = c.get(re.search(r"/pipeline/banco/[0-9a-f]{64}", r.text + str(r.headers))[0]).text
        assert "PAYROLL ACME INC" in t and "NOMINA" not in t  # por dentro es «NOMINA …»; aquí se compara con el banco
        assert "Datos de demostración" not in t and "comercios por revisar" not in t


@pytest.mark.parametrize(("pide", "sale"), [
    ("en-GB,en;q=0.9,es;q=0.8", "en"), ("es-ES,es;q=0.9,en;q=0.8", "es"), ("gl,es;q=0.5,en;q=0.7", "en"), ("de-DE,de;q=0.9", None),
    ("en;q=0,es", "es"), ("", None), ("*", None), ("en;q=zeta", None)])
def test_idioma_del_navegador(pide, sale):
    assert idioma.del_navegador(pide) == sale


def test_un_lector_ingles_ve_ingles_y_se_queda(config, tmp_path):
    with TestClient(create_app(config), base_url="http://127.0.0.1", headers=INGLES) as c:
        t = c.get("/").text
        assert '<html lang="en"' in t and "Start with a bank statement" in t
        assert not (tmp_path / "data" / ".env").is_file() or idioma.VARIABLE not in parse_env((tmp_path / "data" / ".env").read_text())  # mirar no guarda
        assert "finished" in _sube(c, tmp_path) or "done" in _sube(c, tmp_path)
        assert parse_env((tmp_path / "data" / ".env").read_text())[idioma.VARIABLE] == "en"
        assert '<html lang="en"' in c.get("/", headers={"Accept-Language": "es"}).text  # ya elegido


def test_elegir_otro_idioma_manda_sobre_el_del_navegador(config):
    with TestClient(create_app(config), base_url="http://127.0.0.1", headers=INGLES) as c:
        c.post("/settings/idioma", data={"codigo": "es"})
        assert '<html lang="es"' in c.get("/").text


def test_si_los_datos_los_mete_la_vigilancia_el_idioma_se_queda(config, tmp_path):
    with TestClient(create_app(config), base_url="http://127.0.0.1", headers=INGLES) as c:
        c.get("/")
        _movimiento(tmp_path)
        assert '<html lang="en"' in c.get("/").text
        assert parse_env((tmp_path / "data" / ".env").read_text())[idioma.VARIABLE] == "en"


def _movimiento(tmp_path):
    conn = repo.connect(tmp_path / "data" / "moooney.db")
    with conn:
        conn.execute("INSERT INTO merchants (key, category, source, updated_at) VALUES ('TIENDA', 'Compras', 'user', '2026-01-01')")
        conn.execute("INSERT INTO transactions (fingerprint, account, date, concept, concept_clean, amount, flow_type, created_at)"
                     " VALUES ('x', 'c', '2026-01-02', 'TIENDA', 'TIENDA', -5, 'expense', '2026-01-03')")
    conn.close()


def test_quien_ya_la_usa_no_nota_nada(config, tmp_path):
    _movimiento(tmp_path)
    with TestClient(create_app(config), base_url="http://127.0.0.1", headers=INGLES) as c:
        assert '<html lang="es"' in c.get("/").text
        conn = repo.connect(tmp_path / "data" / "moooney.db")
        with conn:
            conn.execute("DELETE FROM transactions")  # ha empezado de cero: conserva sus comercios
        conn.close()
        time.sleep(2.1)
        t = c.get("/").text
        assert '<html lang="es"' in t and "Empieza con un extracto" in t
        assert idioma.VARIABLE not in parse_env((tmp_path / "data" / ".env").read_text())


def test_avisa_si_esta_abierta_a_la_red_sin_clave(config, monkeypatch):
    with TestClient(create_app(config), base_url="http://192.168.7.7:8765") as c:
        assert "MOOONEY_PASSWORD" in c.get("/").text
    app = create_app(config)
    app.state.moooney.en_red = True  # `web --host 0.0.0.0`
    with TestClient(app, base_url="http://localhost") as c:
        assert "MOOONEY_PASSWORD" in c.get("/").text
    monkeypatch.setenv("MOOONEY_USER", "ana")
    monkeypatch.setenv("MOOONEY_PASSWORD", "una-clave-inventada")
    with TestClient(create_app(config), base_url="http://192.168.7.7:8765") as c:
        c.post("/login", data={"user": "ana", "password": "una-clave-inventada"})
        t = c.get("/").text
        assert "Empieza con un extracto" in t and "MOOONEY_PASSWORD" not in t
