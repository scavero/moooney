"""Dónde busca moooney su configuración y sus datos: clon, Docker o paquete instalado (uvx, pipx)."""

import os
import shutil
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from moooney import config
from moooney.categorize.rules import load_rules
from moooney.cli import app as cli
from moooney.config import DE_SERIE, carpeta_del_usuario, config_dir, load_settings, raiz
from moooney.envfile import env_file_paths
from tests.conftest import REPO_ROOT, make_santander_xlsx


@pytest.fixture
def casa(tmp_path, monkeypatch):
    """Una persona que arranca moooney desde una carpeta cualquiera, con otro proyecto dentro."""
    otra = tmp_path / "otra"
    (otra / "config").mkdir(parents=True)
    (otra / "config" / "settings.yaml").write_text("no: es de moooney\n", encoding="utf-8")
    monkeypatch.chdir(otra)
    monkeypatch.delenv("MOOONEY_HOME", raising=False)
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "datos"))
    return tmp_path / "datos" / "moooney"


def test_desde_el_clon_todo_sigue_en_su_sitio(tmp_path, monkeypatch):
    monkeypatch.delenv("MOOONEY_HOME", raising=False)
    shutil.copytree(REPO_ROOT / "config", tmp_path / "config")
    monkeypatch.chdir(tmp_path)
    antes = sorted(p.name for p in Path("config").iterdir())
    p = load_settings().paths
    assert (str(raiz()), config_dir()) == (".", Path("config"))
    assert (p.excel_dir, p.db_path, p.reports_dir) == (Path("data/excel"), Path("data/moooney.db"), Path("reports"))
    assert env_file_paths(Path("data")) == [Path("data/.env"), Path(".env")]
    assert sorted(p.name for p in Path("config").iterdir()) == antes  # ahí no se copia ni se apunta nada


def test_instalado_va_todo_a_la_carpeta_del_usuario(casa):
    p = load_settings().paths
    assert (p.db_path, p.excel_dir, p.reports_dir) == (casa / "data/moooney.db", casa / "data/excel", casa / "reports")
    assert load_rules() and config_dir() == casa / "config"
    if os.name == "posix":
        assert casa.stat().st_mode & 0o077 == 0
    # el .env de la carpeta desde la que se arranca es de otro proyecto
    assert env_file_paths(p.db_path.parent) == [casa / "data/.env", casa / ".env"]


def test_config_a_mano_no_cambia_de_carpeta(casa):
    """Quien arranca con --config desde otra carpeta conserva sus rutas y su .env de siempre."""
    p = load_settings(REPO_ROOT / "config" / "settings.yaml").paths
    assert p.db_path == Path("data/moooney.db")
    assert env_file_paths(p.db_path.parent) == [Path("data/.env"), Path(".env")]
    assert not casa.exists()


def test_moooney_home_manda(tmp_path, monkeypatch):
    monkeypatch.chdir(REPO_ROOT)
    monkeypatch.setenv("MOOONEY_HOME", str(tmp_path / "mia"))
    assert load_settings().paths.db_path == tmp_path / "mia/data/moooney.db"


@pytest.mark.parametrize("sistema, variable, esperado", [
    ("linux", "XDG_DATA_HOME", "moooney"), ("win32", "LOCALAPPDATA", "moooney"),
    ("linux", None, ".local/share/moooney"), ("win32", None, "AppData/Local/moooney"),
    ("darwin", None, "Library/Application Support/moooney"),
])
def test_carpeta_de_cada_sistema(tmp_path, monkeypatch, sistema, variable, esperado):
    monkeypatch.setattr(sys, "platform", sistema)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    for v in ("XDG_DATA_HOME", "LOCALAPPDATA"):
        monkeypatch.delenv(v, raising=False)
    if variable:
        monkeypatch.setenv(variable, str(tmp_path))
    assert carpeta_del_usuario() == tmp_path / esperado


def test_una_version_nueva_renueva_la_configuracion_sin_pisar_lo_cambiado(casa, tmp_path, monkeypatch):
    c = config_dir()
    (c / "rules.yaml").write_text("rules: []  # la mía\n", encoding="utf-8")
    (c / "budgets.yaml").write_text("limits: {}\n", encoding="utf-8")
    nueva = tmp_path / "nueva"
    shutil.copytree(DE_SERIE, nueva)
    for f in ("rules.yaml", "llm.yaml"):
        (nueva / f).write_text((nueva / f).read_text(encoding="utf-8") + "# versión nueva\n", encoding="utf-8")
    monkeypatch.setattr(config, "DE_SERIE", nueva)
    for _ in range(2):
        config_dir()
        assert (c / "rules.yaml").read_text(encoding="utf-8") == "rules: []  # la mía\n"
        assert (c / "budgets.yaml").read_text(encoding="utf-8") == "limits: {}\n"
        assert (c / "llm.yaml").read_text(encoding="utf-8").endswith("# versión nueva\n")


def test_el_paquete_lleva_toda_la_configuracion():
    """`defecto/` son copias de `config/`, no enlaces: Git para Windows suele dejar un enlace como un texto con la ruta."""
    como = "ponlos al día copiando en src/moooney/defecto/, como ficheros normales, los YAML de serie de config/"
    assert not [p.name for p in DE_SERIE.iterdir() if p.is_symlink()], f"hay enlaces simbólicos: {como}"
    propios = {"budgets.yaml", "rules.local.yaml", "rules.web.yaml", "enrichment.local.yaml"}
    de_config = {p.name: p.read_bytes() for p in (REPO_ROOT / "config").glob("*.yaml") if p.name not in propios}
    assert {p.name: p.read_bytes() for p in DE_SERIE.glob("*.yaml")} == de_config, como


def test_instalado_importa_y_sigue_al_reiniciar(casa, monkeypatch):
    from moooney.web.app import create_app

    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    with TestClient(create_app()) as c:
        assert "Datos de demostración" in c.get("/?demo=1").text
        assert str(casa) in c.get("/settings").text  # Ajustes enseña dónde está
    (casa / "data" / "excel").mkdir(parents=True, exist_ok=True)
    make_santander_xlsx(casa / "data" / "excel" / "a.xlsx")
    for orden in (["ingest"], ["categorize", "--no-llm"]):
        r = CliRunner().invoke(cli, orden)
        assert r.exit_code == 0, r.output
    with TestClient(create_app()) as c:
        assert "Datos de demostración" not in c.get("/").text
    assert not (Path.cwd() / "data").exists()
