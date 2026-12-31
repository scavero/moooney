"""Cerrojo entre procesos (web y vigilancia) para no importar ni categorizar dos veces a la vez.

Es un bloqueo del sistema operativo sobre un fichero junto a la base: se suelta solo si el proceso
muere, así que no deja cerrojos huérfanos. Funciona entre contenedores que comparten `data/`.
"""

import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from moooney.idioma import _


class Busy(RuntimeError):
    """Otro proceso tiene el cerrojo y no se ha querido esperar."""


def _try_lock(fd: int) -> bool:
    try:
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _unlock(fd: int) -> None:
    if os.name == "nt":
        import msvcrt

        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_UN)


def lock_path(db_path: Path) -> Path:
    return Path(db_path).with_name(Path(db_path).name + ".lock")


@contextmanager
def pipeline_lock(db_path: Path, *, wait: float | None = None, poll: float = 0.5) -> Iterator[None]:
    """Cerrojo exclusivo. `wait=None` espera lo que haga falta; `wait=0` no espera y lanza Busy."""
    path = lock_path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        start = time.monotonic()
        while not _try_lock(fd):
            if wait is not None and time.monotonic() - start >= wait:
                raise Busy(_("otro proceso de moooney está importando o categorizando"))
            time.sleep(poll)
        try:
            yield
        finally:
            _unlock(fd)
    finally:
        os.close(fd)
