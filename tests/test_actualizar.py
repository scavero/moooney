"""Subir desde cada versión publicada no cambia ninguna cifra ni pierde nada, y antes de tocar la base queda una copia. Bases inventadas."""

import hashlib
import json
import lzma
import shutil
import sqlite3
import threading
import tomllib
from collections import Counter
from importlib.resources import files
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from moooney.analytics import forecast, metrics, periods
from moooney.categorize.keys import backfill_clean_keys
from moooney.cli import app
from moooney.db import repo
from moooney.db.backup import ANTES_DE_ACTUALIZAR, list_backups, make_backup, restore_backup
from moooney.web import service
from moooney.web.app import create_app
from tests.conftest import REPO_ROOT, make_settings

PUBLICADAS = json.loads(lzma.decompress((Path(__file__).parent / "bases" / "publicadas.json.xz").read_bytes()))
CAMBIA_SOLO = {"meta"}  # donde la versión nueva apunta lo suyo
# desde la 2.8 cada Bizum va por su nota: la regla de antes se olvida y se vuelven a decidir al categorizar (test_bizum.py)
SE_DECIDEN_OTRA_VEZ = {"merchants": {"BIZUM ENVIADO", "BIZUM RECIBIDO"}, "recurring": {"BIZUM RECIBIDO"}}


def _base(tmp_path, version="2.7.0") -> Path:
    db = tmp_path / "moooney.db"
    conn = sqlite3.connect(db)
    conn.executescript("\n".join(PUBLICADAS[version]["sql"]))
    conn.close()
    return db


def _config(tmp_path):
    s = make_settings(tmp_path)
    shutil.copytree(REPO_ROOT / "config", tmp_path / "config")
    ruta = tmp_path / "config" / "settings.yaml"
    ruta.write_text(yaml.safe_dump(s.model_dump(mode="json")), encoding="utf-8")
    return ruta, s


def _filas(db: Path) -> dict[str, Counter]:
    conn = sqlite3.connect(db)
    try:
        return {t: Counter(conn.execute(f'SELECT * FROM "{t}"').fetchall())
                for (t,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}
    finally:
        conn.close()


def _cifras(conn) -> dict:
    hoy = periods.as_of_date(conn)
    return {m: [round(v, 2) for v in (s.income, s.expenses, s.net, sum(
                forecast.account_balance(conn, a["account"], periods.month_bounds(m)[1]) for a in repo.accounts(conn)))]
            for (m,) in conn.execute("SELECT DISTINCT substr(date, 1, 7) FROM transactions ORDER BY 1")
            for s in [metrics.monthly_summary(conn, m, as_of=hoy)]}


@pytest.mark.parametrize("version", PUBLICADAS)
def test_subir_desde_cada_version(tmp_path, version):
    db = _base(tmp_path, version)
    antes = _filas(db)
    conn = repo.connect(db)
    try:
        assert repo.version(conn) == repo.ESQUEMA
        assert _cifras(conn) == PUBLICADAS[version]["cifras"]
        ahora = _filas(db)
        assert {t for t in antes if antes[t] != ahora[t]} <= CAMBIA_SOLO and not antes["meta"] - ahora["meta"]
        # y tras lo que hace al cargar el siguiente extracto y al pintar el Resumen
        backfill_clean_keys(conn)
        service.refresh_recurring(conn)
        assert _cifras(conn) == PUBLICADAS[version]["cifras"]
        ahora = _filas(db)
        otra_vez = SE_DECIDEN_OTRA_VEZ if tuple(map(int, version.split("."))) < (2, 8) else {}
        assert {t: ahora[t].total() + len(otra_vez.get(t, ())) for t in antes if t != "meta"} == {
            t: f.total() for t, f in antes.items() if t != "meta"}
        claves = {t: {k for (k,) in conn.execute(f"SELECT key FROM {t}")} for t in otra_vez}
        assert not any(claves[t] & fuera for t, fuera in otra_vez.items())
        assert conn.execute("SELECT source FROM merchants WHERE key = 'PIZZERIA LUNA'").fetchone()[0] == "user"
    finally:
        conn.close()
    copia, = [c for c in list_backups(tmp_path / "backups") if c.reason == ANTES_DE_ACTUALIZAR]
    assert _filas(copia.path) == antes
    repo.connect(db).close()
    assert len(list_backups(tmp_path / "backups")) == 1  # ya está al día: no se repite


def test_version_sin_suborden():
    proyecto = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    resultado = CliRunner().invoke(app, ["--version"])
    assert resultado.exit_code == 0
    assert resultado.stdout.strip() == proyecto["project"]["version"]


def test_estan_todas_las_versiones_publicadas():
    cambios = (REPO_ROOT / "CHANGELOG.md").read_text("utf-8")
    assert all(f"## {v} ·" in cambios for v in PUBLICADAS)


def test_un_cambio_del_esquema_sube_su_version():
    """Si falla: suma uno a `repo.ESQUEMA` (así se hace la copia antes) y pon aquí la huella nueva."""
    esquema = files("moooney.db").joinpath("schema.sql").read_text("utf-8")
    sql = " ".join(x.split("--")[0].strip() for x in esquema.splitlines())
    assert (repo.ESQUEMA, hashlib.sha256(" ".join(sql.split()).encode()).hexdigest()[:12]) == (1, "66569c9c9b15")


def test_dos_a_la_vez_una_sola_copia_y_de_antes(tmp_path):
    db = _base(tmp_path, "2.0.0")
    antes = _filas(db)
    hilos = [threading.Thread(target=lambda: repo.connect(db).close()) for _ in range(4)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join()
    copia, = list_backups(tmp_path / "backups")
    assert _filas(copia.path) == antes


def test_sin_poder_copiar_no_se_toca(tmp_path):
    db = _base(tmp_path)
    antes = _filas(db)
    (tmp_path / "backups").write_text("no es una carpeta")
    with pytest.raises(repo.BaseInservible, match="No se ha tocado nada"):
        repo.connect(db)
    assert _filas(db) == antes


def test_los_nombres_de_comercio_tambien_dejan_copia(tmp_path):
    conn = repo.connect(_base(tmp_path))
    conn.execute("UPDATE transactions SET concept_clean = 'NOMBRE DE ANTES' WHERE concept_clean = 'MERCADONA'")
    conn.commit()
    backfill_clean_keys(conn)
    conn.close()
    ultima, primera = list_backups(tmp_path / "backups")  # aunque sean del mismo segundo, ninguna pisa a la otra
    clave = "SELECT COUNT(*) FROM transactions WHERE concept_clean = 'NOMBRE DE ANTES'"
    assert sqlite3.connect(ultima.path).execute(clave).fetchone()[0] and not sqlite3.connect(primera.path).execute(clave).fetchone()[0]


def test_una_base_mas_nueva_no_se_abre(tmp_path):
    cfg, s = _config(tmp_path)
    db = s.paths.db_path
    repo.connect(db).close()
    vieja = make_backup(db, s.paths.backups_dir)
    conn = sqlite3.connect(db)
    conn.execute(f"PRAGMA user_version = {repo.ESQUEMA + 1}")
    conn.close()
    antes = db.read_bytes()
    with pytest.raises(repo.BaseInservible, match="más nueva"):
        create_app(cfg)
    r = CliRunner().invoke(app, ["status", "--config", str(cfg)])
    assert r.exit_code == 1 and "Actualiza moooney" in " ".join(r.output.split()) and "Traceback" not in r.output
    assert db.read_bytes() == antes
    with pytest.raises(ValueError, match="más nueva"):
        restore_backup(make_backup(db, tmp_path / "otras"), db, s.paths.backups_dir)
    restore_backup(vieja, db, s.paths.backups_dir)
    assert TestClient(create_app(cfg)).get("/health").status_code == 200


def test_restaurar_una_copia_antigua_la_pone_al_dia_sin_reiniciar(tmp_path):
    db = tmp_path / "moooney.db"
    repo.connect(db).close()
    (tmp_path / "vieja").mkdir()
    restore_backup(_base(tmp_path / "vieja", "2.0.0"), db, tmp_path / "backups")
    with repo.connect(db) as conn:
        assert repo.version(conn) == repo.ESQUEMA and _cifras(conn) == PUBLICADAS["2.0.0"]["cifras"]
        assert conn.execute("SELECT COUNT(*) FROM bank_profiles").fetchone()[0] == 0


def test_importar_dice_donde_esta_la_copia(tmp_path):
    cfg, s = _config(tmp_path)
    _base(tmp_path)
    texto = TestClient(create_app(cfg)).get("/pipeline").text
    assert str(list_backups(s.paths.backups_dir)[0].path) in texto
