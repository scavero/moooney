"""Vigilancia de la carpeta de Excel: cuando aparece un fichero nuevo, corre la pipeline.

Sondeo sencillo (sin dependencias): cada `interval` segundos mira los .xlsx de
`excel_dir`, calcula su hash y, si alguno no está en `imports`, ejecuta
ingesta → categorización → (enriquecimiento si está activado) → alertas.
Sirve igual en el portátil, como tarea programada o dentro del contenedor.
"""

import time
from collections.abc import Callable
from contextlib import suppress
from datetime import date
from pathlib import Path

from moooney import automation
from moooney.config import Settings
from moooney.db import repo
from moooney.db.backup import backup_if_due
from moooney.db.lock import Busy, pipeline_lock
from moooney.envfile import load_env_files
from moooney.ingest.detect import list_excel_files, sha256_file

Logger = Callable[[str], None]
REINTENTO = 600  # segundos: si el fallo no se arregla solo, no se repiten las consultas al modelo en cada vuelta


def pending_files(settings: Settings) -> list[Path]:
    """Ficheros de excel_dir cuyo hash no está importado todavía."""
    excel_dir = settings.paths.excel_dir
    if not excel_dir.exists():
        return []
    conn = repo.connect(settings.paths.db_path)
    try:
        return [p for p in list_excel_files(excel_dir) if repo.get_import_by_hash(conn, sha256_file(p)) is None]
    finally:
        conn.close()


def run_pipeline_once(settings: Settings, config_dir: Path, log: Logger, *, enrich: bool = True) -> int:
    """Ingesta + categorización + enriquecimiento (si procede) + alertas, con el mismo código que la web."""
    from moooney.web import service

    paths = service.Paths(config_dir)
    service.job_ingest(settings, log)
    service.job_categorize(settings, paths, log)
    enr = service.enrichment_settings_or_none(paths)
    if enrich and enr is not None and enr.enabled:
        service.job_enrich(settings, paths, log)
    return service.job_alerts(settings, paths, log) or 0  # alertas nuevas


def watch(settings: Settings, config_dir: Path, log: Logger, *, interval: float = 60.0,
          once: bool = False, sleeper: Callable[[float], None] = time.sleep,
          max_iterations: int | None = None) -> int:
    """Bucle de vigilancia. Devuelve cuántas veces corrió la pipeline.

    Nunca se cae por un fichero o un error puntual: un Excel que la ingesta no sabe leer
    se aparta (por su hash) y no vuelve a lanzar la pipeline hasta que el fichero cambie;
    cualquier otro error se informa y se reintenta. Una pasada que no termina (falla o se para el
    proceso) deja una marca junto a la base y se repite entera a los `REINTENTO` segundos: el Excel
    puede estar ya importado y faltar categorizar o calcular los avisos.
    """
    runs = 0
    iterations = 0
    ignorados: set[str] = set()  # hashes de Excel que no se han podido importar
    ultimo_dia = None  # tareas de una vez al día (ver automation.daily)
    marca = settings.paths.db_path.with_suffix(".a-medias")
    while True:
        with suppress(OSError):  # lo que se haya cambiado en Ajustes desde la vuelta anterior
            load_env_files(settings.paths.db_path.parent)
        try:  # copia diaria de la base: la vigilancia es lo único que está siempre en marcha
            copia = backup_if_due(settings.paths.db_path, settings.paths.backups_dir)
            if copia is not None:
                log(f"copia de seguridad: {copia.name}")
                automation.offsite(copia, log)
        except Exception as e:
            log(f"no se ha podido hacer la copia de seguridad ({type(e).__name__}: {e})")
            automation.notify("falló la copia de seguridad", "La vigilancia no ha podido copiar la base; mira su registro.",
                              prioridad="alta")
        if ultimo_dia != date.today():
            ultimo_dia = date.today()
            try:
                with pipeline_lock(settings.paths.db_path, wait=0):
                    hecho = automation.daily(settings, config_dir, log)
                if hecho:
                    log("tareas del día: " + ", ".join(hecho))
            except Busy:
                ultimo_dia = None  # la web estaba trabajando: se intenta en la vuelta siguiente
            except Exception as e:  # noqa: BLE001
                log(f"tareas del día fallidas ({type(e).__name__}: {e})")
        a_medias = marca.exists()
        try:
            nuevos = {sha256_file(p): p for p in pending_files(settings)}
            nuevos = {h: p for h, p in nuevos.items() if h not in ignorados}
            if nuevos or (a_medias and time.time() - marca.stat().st_mtime >= REINTENTO):
                log(f"{len(nuevos)} fichero(s) nuevo(s): " + ", ".join(p.name for p in nuevos.values()) if nuevos
                    else "la última pasada no terminó: se repite")
                with pipeline_lock(settings.paths.db_path, wait=0):
                    marca.touch()
                    nuevas = run_pipeline_once(settings, config_dir, log)
                    marca.unlink(missing_ok=True)
                runs += 1
                log("pipeline completada")
                if nuevas:
                    automation.notify(f"{nuevas} aviso{'s' if nuevas != 1 else ''} nuevo{'s' if nuevas != 1 else ''}",
                                      "Míralos en Avisos.")
                # solo se apartan los que estaban al empezar y siguen sin importar: los que han llegado
                # mientras tanto se importan en la vuelta siguiente
                for p in pending_files(settings):
                    h = sha256_file(p)
                    if h in nuevos:
                        ignorados.add(h)
                        log(f"{p.name}: no se ha podido importar; se ignora hasta que cambie el fichero")
            elif once:
                log("nada nuevo")
        except Busy:
            log("la web está trabajando con la base; se reintenta en la próxima vuelta")
        except Exception as e:  # la vigilancia sigue viva pase lo que pase en una vuelta
            log(f"error en la vigilancia ({type(e).__name__}: {e}); se reintenta sola")
            if not a_medias:  # un aviso por fallo, no uno por reintento
                automation.notify("falló la vigilancia de la carpeta", "Se reintenta sola; si no se arregla, mira su registro.",
                                  prioridad="alta")
        if once:
            return runs
        iterations += 1
        if max_iterations is not None and iterations >= max_iterations:
            return runs
        sleeper(interval)
