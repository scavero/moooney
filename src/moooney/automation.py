"""Tareas automáticas de la vigilancia, todas desactivadas salvo que se configuren (ideas de la auditoría).

- Avisos al móvil (ntfy o Gotify con `MOOONEY_NTFY_URL`): solo textos genéricos, sin cifras ni comercios
  ("Finanzas: 3 avisos nuevos"). Es lo único que sale, y solo a la dirección que pongas.
- Recordatorio de exportar el extracto cuando los datos tienen más de `MOOONEY_REMIND_DAYS` días (35).
- Una vez al día, si `MOOONEY_AUTO_RETRY=1`, vuelve a categorizar los comercios pendientes; si
  `MOOONEY_AUTO_REPORT=1`, escribe el informe del mes anterior cuando falte (agregados al modelo de texto,
  como el botón de Informe).
- Copia cifrada de la copia diaria en `MOOONEY_OFFSITE_DIR` (un disco o carpeta de red montada) con la clave
  `MOOONEY_BACKUP_KEY`; se comprueba descifrándola antes de darla por buena (ver db/backup.py).
"""

import base64
import os
from collections.abc import Callable
from datetime import date
from pathlib import Path

import httpx

Logger = Callable[[str], None]
REMIND_DAYS = 35


# Formato común de los avisos del homelab: título «Equipo · Finanzas: qué pasa», prioridad y emoji de ntfy.
PRIORIDADES = {"urgente": (5, "rotating_light"), "alta": (4, "warning"), "normal": (3, "eyes"),
               "baja": (2, "white_check_mark")}


def notify(que_pasa: str, texto: str = "", *, prioridad: str = "normal",
           transport: httpx.BaseTransport | None = None) -> bool:
    """Aviso a MOOONEY_NTFY_URL (tema de ntfy, o URL de Gotify con ?token=). False si no hay o falla.
    Título «MOOONEY_EQUIPO · Finanzas: que_pasa» (equipo por defecto «moooney»)."""
    url = os.environ.get("MOOONEY_NTFY_URL", "").strip()
    if not url:
        return False
    titulo = f"{os.environ.get('MOOONEY_EQUIPO', '').strip() or 'moooney'} · Finanzas: {que_pasa}"
    nivel, emoji = PRIORIDADES[prioridad]
    try:
        with httpx.Client(timeout=10, transport=transport) as c:
            if "/message" in url:  # Gotify
                r = c.post(url, data={"title": titulo, "message": texto or que_pasa, "priority": str(nivel)})
            else:  # ntfy: las cabeceras HTTP no admiten tildes, el título va en RFC 2047
                r = c.post(url, content=(texto or que_pasa).encode("utf-8"), headers={
                    "Title": "=?UTF-8?B?" + base64.b64encode(titulo.encode("utf-8")).decode("ascii") + "?=",
                    "Priority": str(nivel), "Tags": f"{emoji},finanzas"})
        return r.status_code < 400
    except httpx.HTTPError:
        return False


def stale_days(as_of: str | None, today: date | None = None) -> int | None:
    """Días desde el último movimiento cargado, o None sin datos."""
    if not as_of:
        return None
    return ((today or date.today()) - date.fromisoformat(as_of)).days


def remind_days() -> int:
    try:
        return int(os.environ.get("MOOONEY_REMIND_DAYS", REMIND_DAYS))
    except ValueError:
        return REMIND_DAYS


def daily(settings, config_dir: Path, log: Logger, *, today: date | None = None) -> list[str]:
    """Lo que la vigilancia hace una vez al día. Devuelve qué ha hecho (para el registro y los tests)."""
    from moooney.analytics import investments, periods
    from moooney.categorize.pipeline import pending_jobs
    from moooney.db import repo
    from moooney.enrich import markets
    from moooney.llm.client import offline_enabled
    from moooney.report import advice
    from moooney.web import service

    hecho: list[str] = []
    conn = repo.connect(settings.paths.db_path)
    try:
        as_of = periods.as_of_date(conn)
        pendientes = len(pending_jobs(conn))
        prev = periods.prev_month(periods.month_of((today or date.today()).isoformat()))
        falta_informe = as_of is not None and as_of >= periods.month_bounds(prev)[1] and \
            advice.latest_report(conn, prev) is None
    finally:
        conn.close()
    dias = stale_days(as_of, today)
    if dias is not None and dias > remind_days() and notify(
            f"hace {dias} días sin extracto nuevo", "Exporta el último extracto del banco y súbelo a moooney."):
        hecho.append("recordatorio")
    paths = service.Paths(config_dir)
    if os.environ.get("MOOONEY_AUTO_RETRY") == "1" and pendientes:
        service.job_categorize(settings, paths, log)
        hecho.append("reintento")
    if os.environ.get("MOOONEY_AUTO_REPORT") == "1" and falta_informe:
        service.job_report(settings, paths, log, month=prev, use_model=True)
        hecho.append("informe")
        notify(f"informe de {prev} listo", "Está en la página Informe.", prioridad="baja")
    if not offline_enabled():
        conn = repo.connect(settings.paths.db_path)
        try:
            if conn.execute("SELECT 1 FROM investments WHERE state = 'confirmada' LIMIT 1").fetchone():
                with markets.Mercados(conn) as web:
                    for fallo in investments.refresca(conn, web, hoy=today):
                        log(f"inversiones: {fallo}")
                hecho.append("precios e IPC")
        finally:
            conn.close()
    return hecho


def offsite(copia: Path, log: Logger) -> Path | None:
    """Copia cifrada de `copia` en MOOONEY_OFFSITE_DIR, si está configurado."""
    from moooney.db.backup import encrypt_backup

    dest, key = os.environ.get("MOOONEY_OFFSITE_DIR", "").strip(), os.environ.get("MOOONEY_BACKUP_KEY", "").strip()
    if not dest or not key:
        return None
    out = encrypt_backup(copia, Path(dest), key)
    log(f"copia cifrada fuera del servidor: {out.name} (comprobada)")
    return out
