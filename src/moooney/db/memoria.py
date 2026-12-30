"""Memoria de los cálculos caros de la web: mientras la base no cambie, la misma pregunta tiene la misma respuesta.

Solo recuerda en las conexiones que abre la web (`abre`); en el resto (consola, trabajos, pruebas) `recuerda` no hace nada.
Lo recordado caduca al cambiar la base (también si la cambia otro proceso, como la vigilancia), el día o los ajustes que entran en
las cuentas, y cada base lleva lo suyo: la demo y los datos de verdad no se mezclan. No hay datos por usuario que separar: todas
las cuentas de la web ven la misma base.
"""

import functools
import os
import pickle
import sqlite3
import time
from datetime import date
from pathlib import Path

from moooney import idioma
from moooney.db import repo

AJUSTES = ("MOOONEY_DEBTS_COMPLETE", "MOOONEY_CARD_LIMIT")  # los que lee analytics/
RECIENTE = 100_000_000  # ns: dos cambios seguidos pueden llevar la misma hora, así que lo recién escrito no se recuerda

_memorias: dict[str, tuple[tuple, dict]] = {}


class Conexion(sqlite3.Connection):
    memoria: dict | None = None
    marca: tuple | None = None
    ficheros: tuple[Path, ...] = ()

    def al_dia(self) -> bool:
        """Si lo recordado vale ahora mismo: nadie ha escrito desde que se abrió, ni esta conexión ni otra."""
        return self.memoria is not None and not self.total_changes and sello(*self.ficheros) == self.marca


def sello(*ficheros: Path) -> tuple | None:
    """Lo que cambia cuando cambia alguno de los ficheros. None si no es de fiar: alguno se acaba de escribir."""
    out = []
    for f in ficheros:
        try:
            s = os.stat(f)
        except FileNotFoundError:
            out.append(None)
            continue
        if time.time_ns() - s.st_mtime_ns < RECIENTE:
            if s.st_size:
                return None
        out.append((s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns) if s.st_size else None)  # un -wal vacío es como no tenerlo
    return tuple(out)


def abre(db_path: Path) -> sqlite3.Connection:
    """Una conexión de la web, con lo recordado de la base tal como está ahora."""
    # El -wal, primero: al volcarse, su contenido pasa a la base antes de vaciarse; mirado al revés, el cambio podría no verse en
    # ninguno. Y junto al fichero de verdad, que es donde lo pone SQLite si la ruta es un enlace.
    real = os.path.realpath(db_path)
    ficheros = (Path(f"{real}-wal"), Path(real))
    marca = sello(*ficheros)
    conn = repo.connect(db_path, check_same_thread=False, factory=Conexion)
    if marca is not None:
        version = (marca, date.today(), *(os.environ.get(a) for a in AJUSTES))
        vieja, memoria = _memorias.get(str(db_path), (None, {}))
        if vieja != version:
            memoria = {}
            _memorias[str(db_path)] = version, memoria
        conn.memoria, conn.marca, conn.ficheros = memoria, marca, ficheros
    return conn


def recuerda(fn):
    """Recuerda lo que devuelve `fn(conn, …)`. Si alguien ha escrito desde que se abrió la conexión, ni se usa ni se guarda: a mitad
    del cálculo mezclaría lo de antes y lo de después. Se guarda en bytes: quien lo recibe puede cambiarlo sin tocar lo de los demás."""
    @functools.wraps(fn)
    def con_memoria(conn, *args, **kwargs):
        if not isinstance(conn, Conexion) or not conn.al_dia():
            return fn(conn, *args, **kwargs)
        memoria = conn.memoria
        clave = (idioma.actual(), fn.__module__, fn.__name__, args, tuple(sorted(kwargs.items())))
        try:
            guardado = memoria.get(clave)
        except TypeError:  # algún argumento no vale de clave (una lista, un informe ya hecho)
            return fn(conn, *args, **kwargs)
        if guardado is None:
            valor = fn(conn, *args, **kwargs)
            if conn.al_dia():
                memoria[clave] = pickle.dumps(valor)
            return valor
        return pickle.loads(guardado)
    return con_memoria
