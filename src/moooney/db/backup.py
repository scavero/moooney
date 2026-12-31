"""Copias de seguridad de la base.

Se copia con la API de copia de SQLite (`Connection.backup`), que da un fichero coherente
aunque la web o la vigilancia estén escribiendo; copiar el `.db` a pelo puede dejar una copia
a medias. Cada copia es una base SQLite normal que se abre tal cual.

Nombre: `moooney-AAAAMMDD-HHMMSS[-motivo].db` en `paths.backups_dir`. La vigilancia hace una al
día, sin motivo, y se conservan las `keep` más recientes. Las demás (`manual`, y las de antes de
actualizar, borrar o restaurar) llevan motivo: ni cuentan como la del día ni se podan.
"""

from __future__ import annotations

import hashlib
import logging
import os
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from moooney import monedas
from moooney.config import carpeta_de_copias
from moooney.idioma import _

KEEP = 14
PREFIX = "moooney-"
ANTES_DE_ACTUALIZAR = "antes-de-actualizar"


@dataclass
class BackupInfo:
    path: Path
    created: datetime
    reason: str
    size: int


def fichero_real(db_path: Path) -> Path:
    """Si la base es un enlace, el fichero al que apunta: es lo que se le pasa a SQLite. En Windows no lo resuelve y pondría el -wal
    junto al enlace, con lo que quien abre por un nombre no ve lo escrito por el otro."""
    return Path(os.path.realpath(db_path)) if os.path.islink(db_path) else Path(db_path)


def _parse(path: Path) -> BackupInfo | None:
    stem = path.stem.removeprefix(PREFIX)
    try:
        created = datetime.strptime(stem[:15], "%Y%m%d-%H%M%S")
    except ValueError:
        return None
    return BackupInfo(path, created, stem[16:], path.stat().st_size)


def list_backups(dest_dir: Path) -> list[BackupInfo]:
    """Copias de la carpeta, de la más reciente a la más antigua."""
    if not dest_dir.exists():
        return []
    found = [b for p in dest_dir.glob(f"{PREFIX}*.db") if (b := _parse(p)) is not None]
    return sorted(found, key=lambda b: b.created, reverse=True)


def make_backup(db_path: Path, dest_dir: Path, *, reason: str = "", keep: int = KEEP,
                now: datetime | None = None) -> Path:
    """Copia coherente de la base y poda de las antiguas. Devuelve la ruta de la copia."""
    now = now or datetime.now()
    dest_dir.mkdir(parents=True, exist_ok=True)
    while (target := dest_dir / f"{PREFIX}{now:%Y%m%d-%H%M%S}{'-' + reason if reason else ''}.db").exists():
        now += timedelta(seconds=1)  # dos en el mismo segundo: la segunda no pisa la primera
    tmp = target.with_suffix(".part")
    src = sqlite3.connect(fichero_real(db_path))
    try:
        dst = sqlite3.connect(tmp)
        try:
            src.backup(dst)
        finally:
            dst.close()
    except BaseException:  # sin sitio en el disco, media copia solo estorba
        tmp.unlink(missing_ok=True)
        raise
    finally:
        src.close()
    tmp.replace(target)
    # solo se podan las diarias: las que llevan motivo se quedan hasta que las quite el usuario
    for old in [b for b in list_backups(dest_dir) if not b.reason][keep:]:
        old.path.unlink(missing_ok=True)
    return target


def antes_de_actualizar(conn: sqlite3.Connection) -> Path | None:
    """Copia de la base justo antes de que una versión nueva le cambie el esquema o los nombres de los comercios, y dónde queda.
    None si aún no es una base de moooney (nueva) o no está en un fichero."""
    db_path = conn.execute("PRAGMA database_list").fetchone()[2]
    if not db_path or not conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'transactions'").fetchone():
        return None
    copia = make_backup(Path(db_path), carpeta_de_copias(Path(db_path)), reason=ANTES_DE_ACTUALIZAR)
    logging.getLogger(__name__).warning("moooney se ha actualizado: antes de tocar tu base he guardado una copia en %s", copia)
    return copia


def backup_if_due(db_path: Path, dest_dir: Path, *, every: timedelta = timedelta(days=1),
                  keep: int = KEEP, now: datetime | None = None) -> Path | None:
    """Hace una copia si la última diaria tiene más de `every`. Para la vigilancia: una al día."""
    if not db_path.exists():
        return None
    now = now or datetime.now()
    last = [b for b in list_backups(dest_dir) if not b.reason]
    if last and now - last[0].created < every:
        return None
    return make_backup(db_path, dest_dir, keep=keep, now=now)


def restore_backup(backup: Path, db_path: Path, dest_dir: Path) -> Path:
    """Vuelve a una copia. Antes guarda la base actual como copia «antes-de-restaurar»,
    así restaurar tampoco pierde nada. Devuelve la ruta de esa copia previa. ValueError si el
    fichero está dañado o no es de moooney: en ese caso no se toca nada."""
    from moooney.db import repo

    db_path = fichero_real(db_path)
    if not backup.exists():
        raise FileNotFoundError(backup)
    check = sqlite3.connect(backup)
    try:
        sana = (check.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
                and check.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'transactions'").fetchone())
        nueva = sana and repo.version(check) > repo.ESQUEMA
        suya = monedas.guardada(check) if sana and not nueva and check.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'meta'").fetchone() else None
    except sqlite3.DatabaseError:
        sana = nueva = False
    finally:
        check.close()
    if not sana:
        raise ValueError(_("{fichero} está dañado o no es una copia de moooney", fichero=backup.name))
    if nueva:
        raise ValueError(_("{fichero} es de una versión de moooney más nueva que esta; actualiza moooney para volver a ella", fichero=backup.name))
    # con varias monedas, cada base sigue con la suya: la copia puede ser de antes de abrir la segunda
    fijo = {}
    if fija := monedas.fijada_en(db_path):
        if suya and suya != fija:
            raise ValueError(_("{fichero} está en {moneda} y estas cuentas, en {otra}", fichero=backup.name, moneda=monedas.nombre(monedas.MONEDAS[suya]),
                               otra=monedas.nombre(monedas.MONEDAS[fija])))
        with closing(sqlite3.connect(db_path)) as actual:
            fijo = dict(actual.execute("SELECT key, value FROM meta WHERE key IN ('moneda_fija', 'aparte')").fetchall())
    previa = make_backup(db_path, dest_dir, reason="antes-de-restaurar") if db_path.exists() else None
    src = sqlite3.connect(backup)
    try:
        dst = sqlite3.connect(db_path)
        try:
            src.backup(dst)
            # sus disparadores y vistas no: en una copia de otra persona pueden cambiar los datos. Los de moooney se vuelven a poner
            for tipo, nombre in dst.execute("SELECT type, name FROM sqlite_master WHERE type IN ('trigger', 'view')").fetchall():
                dst.execute(f'DROP {tipo} "{nombre.replace(chr(34), chr(34) * 2)}"')
            dst.commit()
            if repo.version(dst) == repo.ESQUEMA:  # de una anterior, lo hace `connect` al actualizarla
                dst.row_factory = sqlite3.Row
                repo._aplica_esquema(dst)
            if fijo:
                dst.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
                dst.executemany("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", fijo.items())
                dst.commit()
        finally:
            dst.close()
    finally:
        src.close()
    return previa or backup


MAGIC = b"MOOOENC1"


def _fernet(passphrase: str, salt: bytes):
    import base64

    from cryptography.fernet import Fernet

    # PBKDF2 con sal propia de cada copia: la clave escrita a mano no se usa tal cual
    raw = hashlib.pbkdf2_hmac("sha256", passphrase.encode("utf-8"), salt, 600_000, dklen=32)
    return Fernet(base64.urlsafe_b64encode(raw))


def encrypt_backup(backup: Path, dest_dir: Path, passphrase: str, *, keep: int = KEEP) -> Path:
    """Copia cifrada (AES con Fernet, clave derivada de `passphrase`) de una copia de la base en `dest_dir`
    (un disco o carpeta de red). Se comprueba descifrándola y abriéndola antes de darla por buena."""
    salt = os.urandom(16)
    data = MAGIC + salt + _fernet(passphrase, salt).encrypt(backup.read_bytes())
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / (backup.name + ".enc")
    tmp = target.with_suffix(".part")
    tmp.write_bytes(data)
    check = backup.with_suffix(".check")  # descifrada, junto a la original: en `dest_dir`, que puede ser una nube, ni un momento
    try:
        decrypt_backup(tmp, check, passphrase)
        conn = sqlite3.connect(check)
        try:
            if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError(_("la copia cifrada no pasa la comprobación"))
        finally:
            conn.close()
    finally:
        check.unlink(missing_ok=True)
    tmp.replace(target)
    viejas = sorted(dest_dir.glob(f"{PREFIX}*.db.enc"), reverse=True)
    for old in [v for v in viejas if v.name.removeprefix(PREFIX)[15:16] != "-"][keep:]:
        old.unlink(missing_ok=True)  # solo se podan las diarias, como en local
    return target


def decrypt_backup(encrypted: Path, out: Path, passphrase: str) -> Path:
    """Descifra una copia hecha con encrypt_backup (para restaurarla con `moooney backup --restore`)."""
    data = encrypted.read_bytes()
    if not data.startswith(MAGIC):
        raise ValueError(_("no es una copia cifrada de moooney"))
    salt, token = data[len(MAGIC):len(MAGIC) + 16], data[len(MAGIC) + 16:]
    from cryptography.fernet import InvalidToken

    try:
        out.write_bytes(_fernet(passphrase, salt).decrypt(token))
    except InvalidToken:
        raise ValueError(_("clave incorrecta o copia dañada")) from None
    return out


__all__ = ["BackupInfo", "antes_de_actualizar", "backup_if_due", "decrypt_backup", "encrypt_backup", "list_backups", "make_backup",
           "restore_backup"]
