"""La memoria de la web: rápida, pero nunca una cifra vieja."""

import os
import sqlite3
import time

from moooney.db import backup, memoria, repo


@memoria.recuerda
def _cuenta(conn, *args):
    _cuenta.veces += 1
    return [conn.execute("SELECT COUNT(*) FROM budgets").fetchone()[0], *args]


def _reposa(db):
    """Lo escrito hace un rato, sin esperar de verdad."""
    hace = time.time_ns() - 10 * memoria.RECIENTE
    for f in (db, f"{db}-wal"):
        if os.path.exists(f):
            os.utime(f, ns=(hace, hace))


def _pide(db, *args):
    conn = memoria.abre(db)
    try:
        return _cuenta(conn, *args)
    finally:
        conn.close()


def _escribe(db, cat="Ocio"):
    conn = repo.connect(db)  # otra conexión, como la vigilancia
    with conn:
        conn.execute("INSERT INTO budgets (month, category, limit_amount, source) VALUES ('2025-01', ?, 1, 'config')", (cat,))
    conn.close()


def test_recuerda_hasta_que_algo_cambia(tmp_path, monkeypatch):
    _cuenta.veces = 0
    db, otra = tmp_path / "a.db", tmp_path / "b.db"
    for d in (db, otra):
        repo.connect(d).close()
        _reposa(d)
    assert [_pide(db), _pide(db)] == [[0], [0]] and _cuenta.veces == 1
    _pide(db).append("lo cambia quien lo recibe")
    assert _pide(db) == [0] and _pide(db, "x") == [0, "x"] and _cuenta.veces == 2

    _escribe(db)
    assert _pide(db) == [1] and _pide(otra) == [0], "cada base, lo suyo, y lo escrito por otro se ve en el acto"
    _escribe(db, "Hogar")
    assert _pide(db) == [2]
    _reposa(db)
    _pide(db)
    antes = _cuenta.veces
    _pide(db)
    assert _cuenta.veces == antes
    monkeypatch.setenv("MOOONEY_CARD_LIMIT", "1234")
    _pide(db)
    assert _cuenta.veces == antes + 1, "un ajuste que entra en las cuentas también caduca lo recordado"


def test_quien_escribe_no_recuerda(tmp_path):
    _cuenta.veces = 0
    db = tmp_path / "a.db"
    repo.connect(db).close()
    _reposa(db)
    conn = memoria.abre(db)
    assert _cuenta(conn) == [0]
    conn.execute("INSERT INTO budgets (month, category, limit_amount, source) VALUES ('2025-01', 'Ocio', 1, 'config')")
    assert _cuenta(conn) == [1]
    conn.rollback()
    conn.close()
    assert _pide(db) == [0]


def test_lo_escrito_a_media_peticion_ni_se_mezcla_ni_se_guarda(tmp_path):
    _cuenta.veces = 0
    db = tmp_path / "a.db"
    repo.connect(db).close()
    _reposa(db)
    assert _pide(db) == [0]
    conn = memoria.abre(db)
    _escribe(db)
    assert _cuenta(conn) == [1], "ya recordado, pero otro ha escrito después de abrir"
    conn.close()

    @memoria.recuerda
    def dos_lecturas(conn):
        a = conn.execute("SELECT COUNT(*) FROM budgets").fetchone()[0]
        if escribir:
            _escribe(db, escribir.pop())
        return a, conn.execute("SELECT COUNT(*) FROM budgets").fetchone()[0]

    escribir = ["Hogar"]
    _reposa(db)
    uno, otro = memoria.abre(db), memoria.abre(db)
    assert dos_lecturas(uno) == (1, 2)
    assert dos_lecturas(otro) == (2, 2), "la mezcla no se recuerda"
    uno.close()
    otro.close()


def test_base_por_enlace(tmp_path):
    _cuenta.veces = 0
    db, enlace = tmp_path / "a.db", tmp_path / "enlace.db"
    viva = repo.connect(db)  # abierta: lo escrito se queda en el -wal de al lado del fichero de verdad
    try:
        enlace.symlink_to(db)
    except OSError:  # Windows sin permiso para crear enlaces
        viva.close()
        return
    _reposa(db)
    assert _pide(enlace) == [0]
    _escribe(db)
    assert _pide(enlace) == [1]
    viva.close()


def test_por_un_enlace_sqlite_recibe_el_fichero_de_verdad(tmp_path, monkeypatch):
    """En Linux SQLite resuelve el enlace por su cuenta y en Windows no: se mira qué ruta se le da."""
    db, enlace = tmp_path / "a.db", tmp_path / "enlace.db"
    repo.connect(db).close()
    try:
        enlace.symlink_to(db)
    except OSError:  # Windows sin permiso para crear enlaces
        return
    abiertas, abre = [], sqlite3.connect
    monkeypatch.setattr(sqlite3, "connect", lambda ruta, *a, **k: abiertas.append(str(ruta)) or abre(ruta, *a, **k))
    repo.connect(enlace).close()
    copia = backup.make_backup(enlace, tmp_path / "copias")
    backup.restore_backup(copia, enlace, tmp_path / "copias")
    assert str(enlace) not in abiertas and str(db.resolve()) in abiertas


def test_volcado_del_wal_entre_las_dos_miradas(tmp_path, monkeypatch):
    _cuenta.veces = 0
    db = tmp_path / "a.db"
    repo.connect(db).close()
    _reposa(db)
    assert _pide(db) == [0]
    viva = repo.connect(db)
    with viva:
        viva.execute("INSERT INTO budgets (month, category, limit_amount, source) VALUES ('2025-01', 'Ocio', 1, 'config')")
    hace = time.time_ns() - 10 * memoria.RECIENTE
    os.utime(f"{db}-wal", ns=(hace, hace))  # solo el -wal: la base sigue como cuando se recordó
    de_verdad, miradas = os.stat, []

    def mira(f, *a, **k):
        if str(f).startswith(str(db)):
            miradas.append(f)
            if len(miradas) == 2:
                viva.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        return de_verdad(f, *a, **k)

    monkeypatch.setattr(memoria.os, "stat", mira)
    assert _pide(db) == [1]
    assert len(miradas) >= 2
    viva.close()
