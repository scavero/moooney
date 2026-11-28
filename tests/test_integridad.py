"""Integridad de datos (auditoría 2026-11, bloque A). Todo con datos sintéticos."""

from datetime import datetime, timedelta

import pytest

from moooney.analytics import duplicates
from moooney.config import load_settings
from moooney.db import repo
from moooney.db.backup import list_backups, make_backup
from moooney.db.lock import Busy, pipeline_lock
from moooney.demo import build_demo
from moooney.envfile import save_env_value
from moooney.ingest.load import ingest_directory, remove_overlap_duplicates
from moooney.ingest.parse_santander import ParseError, parse_date_value
from moooney.ingest.watch import pending_files, watch
from tests.conftest import FAKE_ROWS, make_santander_xlsx, make_settings
from tests.test_phase5 import REPO_CONFIG


def _setup(tmp_path):
    settings = make_settings(tmp_path)
    settings.paths.excel_dir.mkdir(parents=True, exist_ok=True)
    return settings, repo.connect(settings.paths.db_path)


def test_importacion_cortada_no_queda_marcada(tmp_path, monkeypatch):
    settings, conn = _setup(tmp_path)
    make_santander_xlsx(settings.paths.excel_dir / "e.xlsx")

    def revienta(*a, **k):
        raise RuntimeError("corte")

    monkeypatch.setattr(repo, "insert_transactions", revienta)
    out = ingest_directory(settings.paths.excel_dir, conn, settings)
    assert out[0].error and "corte" in out[0].error
    assert conn.execute("SELECT COUNT(*) FROM imports").fetchone()[0] == 0
    monkeypatch.undo()
    out = ingest_directory(settings.paths.excel_dir, conn, settings)  # se reintenta entero
    assert out[0].rows_new == len(FAKE_ROWS)


def test_base_en_wal(tmp_path):
    _, conn = _setup(tmp_path)
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_fichero_de_bloqueo_y_excel_danado_no_bloquean(tmp_path):
    settings, conn = _setup(tmp_path)
    (settings.paths.excel_dir / "~$e.xlsx").write_bytes(b"\x00bloqueo")
    (settings.paths.excel_dir / "a-roto.xlsx").write_bytes(b"PK\x03\x04no es un zip completo")
    make_santander_xlsx(settings.paths.excel_dir / "b.xlsx")
    out = {o.filename: o for o in ingest_directory(settings.paths.excel_dir, conn, settings)}
    assert "~$e.xlsx" not in out
    assert out["a-roto.xlsx"].error and out["b.xlsx"].rows_new == len(FAKE_ROWS)


def test_vigilancia_no_aparta_lo_que_llega_a_mitad(tmp_path, monkeypatch):
    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    settings_path = build_demo(tmp_path / "demo", source_config=REPO_CONFIG, months=3)
    settings = load_settings(settings_path)
    make_santander_xlsx(settings.paths.excel_dir / "a.xlsx")
    real = __import__("moooney.ingest.watch", fromlist=["x"]).run_pipeline_once

    def con_llegada(*a, **k):
        real(*a, **k)  # mientras corre, llega otro extracto
        make_santander_xlsx(settings.paths.excel_dir / "b.xlsx", sheet="Otra hoja")

    monkeypatch.setattr("moooney.ingest.watch.run_pipeline_once", con_llegada)
    lines: list[str] = []
    watch(settings, settings_path.parent, lines.append, once=True)
    assert not any("se ignora" in x for x in lines)
    assert [p.name for p in pending_files(settings)] == ["b.xlsx"]  # la vuelta siguiente lo importa


def test_vigilancia_espera_si_la_web_trabaja(tmp_path, monkeypatch):
    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    settings_path = build_demo(tmp_path / "demo", source_config=REPO_CONFIG, months=3)
    settings = load_settings(settings_path)
    make_santander_xlsx(settings.paths.excel_dir / "a.xlsx")
    lines: list[str] = []
    with pipeline_lock(settings.paths.db_path):
        assert watch(settings, settings_path.parent, lines.append, once=True) == 0
    assert any("la web está trabajando" in x for x in lines)
    assert [p.name for p in pending_files(settings)] == ["a.xlsx"]  # no se aparta


def test_cerrojo_exclusivo(tmp_path):
    db = tmp_path / "x.db"
    with pipeline_lock(db), pytest.raises(Busy):
        with pipeline_lock(db, wait=0):
            pass
    with pipeline_lock(db, wait=0):  # suelto al salir
        pass


def test_copias_con_motivo_no_se_podan(tmp_path):
    db = tmp_path / "x.db"
    repo.connect(db).close()
    dest, t0 = tmp_path / "copias", datetime(2026, 1, 1)
    make_backup(db, dest, reason="antes-de-borrar", now=t0)
    for i in range(1, 6):
        make_backup(db, dest, keep=3, now=t0 + timedelta(days=i))
    razones = [b.reason for b in list_backups(dest)]
    assert razones.count("") == 3 and "antes-de-borrar" in razones


def test_quitar_solapados_con_alerta(tmp_path):
    _, conn = _setup(tmp_path)
    conn.execute("INSERT INTO imports (sha256, filename, imported_at, rows_total, rows_new) VALUES ('h','f','t',1,1)")
    conn.execute("INSERT INTO transactions (fingerprint, date, concept, amount, account, import_id, created_at)"
                 " VALUES ('fp', '2026-01-01', 'X', -1, 'c', 1, 't')")
    conn.execute("INSERT INTO alerts (type, transaction_id) VALUES ('cargo_inusual', 1)")
    conn.commit()
    assert remove_overlap_duplicates(conn, [1]) == 1
    assert conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0] == 0


def test_el_modelo_no_pisa_lo_que_decidio_el_usuario(tmp_path):
    _, conn = _setup(tmp_path)
    conn.execute("INSERT INTO imports (sha256, filename, imported_at, rows_total, rows_new) VALUES ('h','f','t',2,2)")
    for i in (1, 2):
        conn.execute("INSERT INTO transactions (fingerprint, date, concept, concept_clean, amount, account,"
                     " import_id, created_at) VALUES (?, '2026-01-0' || ?, 'X', 'cafe', -2, 'c', 1, 't')", (f"f{i}", i))
    conn.commit()
    gid = duplicates.candidates(conn)[0].gid
    db = conn.execute("PRAGMA database_list").fetchone()["file"]

    class Decider:  # el usuario descarta el grupo desde la web mientras el modelo piensa
        def decide(self, state, questions):
            web = repo.connect(db)
            duplicates.dismiss(web, gid, now="t")
            web.close()
            return {"tipo": type("A", (), {"choice": "duplicado", "confidence": 0.9})()}

    duplicates.review(conn, Decider(), now="t", max_workers=1)
    assert conn.execute("SELECT verdict, source FROM duplicate_reviews").fetchone()[:] == ("normal", "user")


def test_env_se_escribe_sin_dejar_temporales(tmp_path):
    p = tmp_path / ".env"
    save_env_value(p, "MOOONEY_USER", "ana")
    save_env_value(p, "MOOONEY_USER", "eva")
    assert "MOOONEY_USER=eva" in p.read_text(encoding="utf-8") and not list(tmp_path.glob("*.tmp"))


def test_fecha_iso_imposible_se_rechaza():
    assert parse_date_value("2024-02-29") == "2024-02-29"
    with pytest.raises(ParseError):
        parse_date_value("2025-02-30")
