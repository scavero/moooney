"""Copias de seguridad de la base.

Se copia con la API de copia de SQLite (`Connection.backup`), que da un fichero coherente
aunque la web o la vigilancia estén escribiendo; copiar el `.db` a pelo puede dejar una copia
a medias. Cada copia es una base SQLite normal que se abre tal cual.

Nombre: `moooney-AAAAMMDD-HHMMSS[-motivo].db` en `paths.backups_dir`. La vigilancia hace una al
día, sin motivo, y se conservan las `keep` más recientes. Las demás (`manual`, y las de antes de
borrar o restaurar) llevan motivo: ni cuentan como la del día ni se podan.
"""

from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

KEEP = 14
PREFIX = "moooney-"


@dataclass
class BackupInfo:
    path: Path
    created: datetime
    reason: str
    size: int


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
    name = f"{PREFIX}{now:%Y%m%d-%H%M%S}{'-' + reason if reason else ''}.db"
    target = dest_dir / name
    tmp = target.with_suffix(".part")
    src = sqlite3.connect(db_path)
    try:
        dst = sqlite3.connect(tmp)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    tmp.replace(target)
    # solo se podan las diarias: las que llevan motivo se quedan hasta que las quite el usuario
    for old in [b for b in list_backups(dest_dir) if not b.reason][keep:]:
        old.path.unlink(missing_ok=True)
    return target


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
    if not backup.exists():
        raise FileNotFoundError(backup)
    check = sqlite3.connect(backup)
    try:
        sana = (check.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
                and check.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'transactions'").fetchone())
    except sqlite3.DatabaseError:
        sana = False
    finally:
        check.close()
    if not sana:
        raise ValueError(f"{backup.name} está dañado o no es una copia de moooney")
    previa = make_backup(db_path, dest_dir, reason="antes-de-restaurar") if db_path.exists() else None
    src = sqlite3.connect(backup)
    try:
        dst = sqlite3.connect(db_path)
        try:
            src.backup(dst)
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
    import os

    salt = os.urandom(16)
    data = MAGIC + salt + _fernet(passphrase, salt).encrypt(backup.read_bytes())
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / (backup.name + ".enc")
    tmp = target.with_suffix(".part")
    tmp.write_bytes(data)
    check = tmp.with_suffix(".check")
    try:
        decrypt_backup(tmp, check, passphrase)
        conn = sqlite3.connect(check)
        try:
            if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("la copia cifrada no pasa la comprobación")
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
        raise ValueError("no es una copia cifrada de moooney")
    salt, token = data[len(MAGIC):len(MAGIC) + 16], data[len(MAGIC) + 16:]
    from cryptography.fernet import InvalidToken

    try:
        out.write_bytes(_fernet(passphrase, salt).decrypt(token))
    except InvalidToken:
        raise ValueError("clave incorrecta o copia dañada") from None
    return out


__all__ = ["BackupInfo", "backup_if_due", "decrypt_backup", "encrypt_backup", "list_backups", "make_backup",
           "restore_backup"]
