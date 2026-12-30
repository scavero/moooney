"""Acciones de la web: las mismas operaciones que la CLI, sin pasar por `rich`.

Cada función recibe su propia conexión (los trabajos corren en hilos) y un
`log` al que escribe líneas legibles. Nada aquí imprime por pantalla.
"""

import re
import sqlite3
from datetime import datetime
from pathlib import Path

import yaml

from moooney.analytics import alerts as alerts_mod
from moooney.analytics import budgets as budgets_mod
from moooney.analytics import periods
from moooney.analytics.recurring import detect_recurring, store_recurring
from moooney.categorize import embed
from moooney.categorize.keys import backfill_clean_keys, rebuild_clean_keys
from moooney.categorize.pipeline import (
    apply_decider,
    apply_embeddings,
    apply_refunds,
    apply_rules,
    build_questions,
    pending_jobs,
    refresh_rules,
)
from moooney.categorize.rules import load_rules, match_rules
from moooney.categorize.taxonomy import Taxonomy, load_taxonomy
from moooney.config import Settings
from moooney.db import repo
from moooney.db.memoria import recuerda, sello
from moooney.dinero import cuantos, eur, miles, redondea
from moooney.enrich.providers import build_providers, nominatim_url
from moooney.enrich.runner import run_enrichment, select_candidates
from moooney.enrich.settings import EnrichmentSettings, load_enrichment_settings
from moooney.ingest.load import ingest_directory
from moooney.llm.client import (
    CallRecorder,
    LLMClient,
    LLMError,
    LLMSettings,
    load_llm_settings,
    offline_enabled,
)
from moooney.llm.decide import build_decider
from moooney.monedas import actual, umbral
from moooney.web.jobs import Logger, report, stage


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class Paths:
    """Rutas de configuración junto a settings.yaml (por defecto, config/)."""

    def __init__(self, config_dir: Path) -> None:
        self.config_dir = config_dir
        self.llm = config_dir / "llm.yaml"
        self.enrichment = config_dir / "enrichment.yaml"
        self.budgets = config_dir / "budgets.yaml"
        self.categories = config_dir / "categories.yaml"
        self.rules = config_dir / "rules.yaml"


_taxonomias: dict[Path, tuple[tuple, Taxonomy]] = {}


def taxonomy_for(paths: Paths) -> Taxonomy:
    """La taxonomía, leída otra vez solo si el fichero ha cambiado: nadie la modifica después de cargarla."""
    marca = sello(paths.categories)
    vieja, tax = _taxonomias.get(paths.categories, (None, None))
    if marca is None or marca != vieja:
        tax = load_taxonomy(paths.categories)
        if marca is not None:
            _taxonomias[paths.categories] = marca, tax
    return tax


def llm_settings_or_none(paths: Paths) -> LLMSettings | None:
    """La configuración si se puede usar: con servidor y modelo. None si no."""
    try:
        llm = load_llm_settings(paths.llm)
    except FileNotFoundError:
        return None
    return llm if llm.listo else None


def enrichment_settings_or_none(paths: Paths) -> EnrichmentSettings | None:
    try:
        return load_enrichment_settings(paths.enrichment)
    except FileNotFoundError:
        return None


def test_llm_connection(paths: Paths, *, transport=None, conn: sqlite3.Connection | None = None) -> dict:
    """Comprueba dirección y clave con GET /models. Nunca registra ni devuelve la clave."""
    if offline_enabled():
        return {"ok": False, "message": "Modo offline: desactívalo en esta página para probar."}
    try:
        llm = load_llm_settings(paths.llm)
    except FileNotFoundError:
        return {"ok": False, "message": "Falta config/llm.yaml."}
    recorder = CallRecorder(conn) if conn is not None else None
    client = LLMClient(llm, transport=transport, recorder=recorder)
    try:
        modelos = client.list_models()
    except LLMError as e:
        return {"ok": False, "message": f"No funciona: {e}."}
    finally:
        client.close()
        if recorder is not None:
            recorder.flush()
    hay = f"Conecta: {cuantos(len(modelos), 'modelo')}."
    if not llm.models.get("redaccion"):
        return {"ok": False, "models": modelos, "message": f"{hay} Elige uno en «Modelo principal» y guarda."}
    ofrecidos = {m.removesuffix(":latest") for m in modelos}  # Ollama añade la etiqueta
    faltan = sorted({m for m in llm.models.values() if m and m.removesuffix(":latest") not in ofrecidos})
    if faltan:
        return {"ok": False, "models": modelos, "message": f"{hay} El servidor no ofrece: {', '.join(faltan)}."}
    return {"ok": True, "models": modelos, "message": f"{hay} Los que usa moooney están."}


# ---------- ediciones directas (rápidas, en la petición) ----------


def set_merchant_category(
    conn: sqlite3.Connection, taxonomy: Taxonomy, key: str, category: str, flow_type: str | None,
    subcategory: str | None = None,
) -> int:
    """Corrección manual: source=user, confianza 1. Devuelve transacciones afectadas.

    `category` puede venir como "Categoría|subcategoría" (el desplegable único de la web).
    Sin subcategoría válida se conserva la que tenía el comercio, si la categoría no cambia."""
    if "|" in category:
        category, _, subcategory = category.partition("|")
    if category not in taxonomy.categories:
        raise ValueError(f"categoría desconocida: {category}")
    if not flow_type or flow_type not in taxonomy.flow_types:
        flow_type = taxonomy.default_flow_type(category)
    subs = taxonomy.categories[category].subcategories
    if subcategory not in subs:
        old = repo.get_merchant(conn, key)
        keep = old is not None and old["category"] == category and old["subcategory"] in subs
        subcategory = old["subcategory"] if keep else None
    repo.upsert_merchant(
        conn, key=key, category=category, subcategory=subcategory, flow_type=flow_type,
        source="user", confidence=1.0, updated_at=_now(),
    )
    n = repo.propagate_to_transactions(
        conn, key=key, category=category, subcategory=subcategory, flow_type=flow_type, confidence=1.0
    )
    apply_refunds(conn)  # sus devoluciones van con él
    return n



def undo_merchant_category(conn: sqlite3.Connection, taxonomy: Taxonomy, key: str, category: str,
                           *, paths: Paths | None = None, antes: dict | None = None) -> int:
    """Deshace una corrección manual y deja la clave como estaba antes.

    Con `antes` (la fila que había al corregir) se restaura esa, venga de donde venga: lo que dijo el modelo no se
    puede volver a deducir.
    Con memoria previa no-user (regla, modelo, parecido): se restaura tal cual y se re-propaga.
    Sin ella: se borra la entrada «user» y se re-aplica la cascada determinista (reglas) a la clave;
    si nada la resuelve, se deja sin categorizar, que es donde estaba antes de la corrección.
    Devuelve filas re-propagadas."""
    old = antes or repo.get_merchant(conn, key)
    if antes:
        with conn:  # la corrección manual no se deja pisar: se quita antes de restaurar
            conn.execute("DELETE FROM merchants WHERE key = ?", (key,))
    elif old is not None and old["source"] == "user" and old["category"] == category:
        raise ValueError("esa corrección no se puede deshacer: no hay otra clasificación que restaurar")
    if antes or (old is not None and old["source"] != "user"):
        repo.upsert_merchant(conn, key=key, category=old["category"], subcategory=old["subcategory"],
                             flow_type=old["flow_type"], source=old["source"], confidence=old["confidence"],
                             updated_at=_now(), force=True)
        n = repo.propagate_to_transactions(
            conn, key=key, category=old["category"], subcategory=old["subcategory"],
            flow_type=old["flow_type"], confidence=old["confidence"],
        )
        apply_refunds(conn)
        return n
    # la clave solo tiene la entrada «user» de la corrección (o ninguna): se borra y se re-categoriza
    with conn:
        conn.execute("DELETE FROM merchants WHERE key = ? AND source = 'user'", (key,))
    row = _reclassify_key(conn, key, paths)
    if row is None:
        # sin regla que la resuelva: la clave vuelve a no tener categoría (como antes de la corrección)
        with conn:
            conn.execute("UPDATE transactions SET category = NULL, subcategory = NULL, flow_type = NULL,"
                         " confidence = NULL WHERE concept_clean = ?", (key,))
        apply_refunds(conn)
        return 0
    n = repo.propagate_to_transactions(
        conn, key=key, category=row["category"], subcategory=row["subcategory"],
        flow_type=row["flow_type"], confidence=row["confidence"],
    )
    apply_refunds(conn)
    return n


def _reclassify_key(conn: sqlite3.Connection, key: str, paths: Paths | None):
    """Reaplica las reglas deterministas a una clave concreta (sin modelo ni embeddings).
    Devuelve su fila de merchants o None si ninguna regla casa."""
    from moooney.categorize.pipeline import _save

    rules = load_rules(paths.rules if paths else None)
    match = match_rules(key, rules)
    if match is None:
        return None
    if not _save(conn, key=key, category=match.category, subcategory=match.subcategory,
                 flow_type=match.flow_type, source="rule", confidence=1.0, dry_run=False):
        return None
    return repo.get_merchant(conn, key)


def reapply_all_rules(conn: sqlite3.Connection, paths: Paths) -> int:
    """Reaplica todas las reglas (generales, locales y web) a lo que no corrigió el usuario, también a lo que está sin
    categoría. Devuelve las claves que cambiaron."""
    rules = load_rules(paths.rules, taxonomy_for(paths))
    cambiadas, _ = refresh_rules(conn, rules)
    nuevas, _ = apply_rules(conn, pending_jobs(conn), rules)
    apply_refunds(conn)  # las devoluciones van con su comercio
    repo.mark_card_settlements(conn)  # una liquidación recién clasificada puede tener ya sus compras importadas
    return cambiadas + nuevas


def set_budget(conn: sqlite3.Connection, paths: Paths, category: str, amount: float) -> None:
    """Cambia un límite del mes en curso y los siguientes; con 0 se quita."""
    if not 0 <= amount <= umbral(budgets_mod.MAX_LIMIT):  # tampoco deja pasar un NaN
        raise ValueError(f"escribe un importe de 0 a {eur(umbral(budgets_mod.MAX_LIMIT))}; con 0 se quita el límite")
    amount = redondea(amount)  # en euros, como se enseña: 0,40 € salía como «65 € de 0 €»
    limits = budgets_mod.load_budgets_config(paths.budgets)
    if amount == 0:
        limits.pop(category, None)
    else:
        limits[category] = amount
    budgets_mod.save_budgets_config(paths.budgets, limits, meta={"source": "user"})
    refresh_alerts(conn, paths)  # guarda los límites del mes y pone al día los avisos, que hablan del límite viejo


def propose_and_save_budgets(conn: sqlite3.Connection, paths: Paths, *, months: int, cut: float) -> dict:
    refresh_recurring(conn)
    as_of = periods.as_of_date(conn)
    if as_of is None:
        return {}
    month = periods.month_of(as_of)
    proposal = budgets_mod.propose_budgets(
        conn, month, months=months, cut=cut, as_of=as_of, first=periods.first_date(conn)
    )
    if proposal:
        limits = {c: v["limit"] for c, v in proposal.items()}
        budgets_mod.save_budgets_config(
            paths.budgets, limits, meta={"source": "proposal", "months": months, "cut": cut, "as_of": as_of}
        )
        refresh_alerts(conn, paths)
    return proposal


@recuerda
def refresh_recurring(conn: sqlite3.Connection) -> int:
    as_of = periods.as_of_date(conn)
    if as_of is None:
        return 0
    return store_recurring(conn, detect_recurring(conn, as_of), _now())


def refresh_alerts(conn: sqlite3.Connection, paths: Paths) -> tuple[int, int]:
    """Recalcula alertas. Devuelve (detectadas, nuevas)."""
    return _pone_al_dia(conn, tuple(budgets_mod.load_budgets_config(paths.budgets).items()))


@recuerda
def _pone_al_dia(conn: sqlite3.Connection, limites: tuple[tuple[str, float], ...]) -> tuple[int, int]:
    as_of = periods.as_of_date(conn)
    if as_of is None:
        return 0, 0
    refresh_recurring(conn)
    month = periods.month_of(as_of)
    limits_cfg = dict(limites)
    budgets_mod.materialize_month(conn, month, limits_cfg, source="config")  # al cerrar el mes, estos son los que tuvo
    rows = budgets_mod.budget_status(conn, month, limits_cfg, as_of=as_of) if limits_cfg else None
    found = alerts_mod.run_alerts(conn, as_of, rows, month)
    found += alerts_mod.previous_month_budget_alerts(conn, as_of, limits_cfg)
    return len(found), alerts_mod.store_alerts(conn, found)


def set_enrichment_enabled(paths: Paths, enabled: bool) -> None:
    """La elección va a `enrichment.local.yaml` (fuera de git): el repo público lo trae apagado."""
    from moooney.enrich.settings import local_path

    local = local_path(paths.enrichment)
    data = (yaml.safe_load(local.read_text(encoding="utf-8")) or {}) if local.is_file() else {}
    data["enabled"] = bool(enabled)
    local.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")


# ---------- trabajos en segundo plano ----------


def job_ingest(settings: Settings, log: Logger) -> None:
    conn = repo.connect(settings.paths.db_path, check_same_thread=False)
    try:
        report(log, "Leyendo los extractos de la carpeta y cargando los movimientos")
        outcomes = ingest_directory(settings.paths.excel_dir, conn, settings)
        if not outcomes:
            log(f"no hay extractos en {settings.paths.excel_dir}")
        for o in outcomes:
            if o.error:
                log(f"{o.filename}: no se ha podido leer ({o.error}); los demás siguen")
            elif o.skipped:
                log(f"{o.filename}: ya importado, se omite")
            else:
                log(f"{o.filename}: {cuantos(o.rows_total, 'fila')}, {cuantos(o.rows_new, 'nueva')} ({o.date_min} … {o.date_max})")
                if o.rows_incomplete:
                    una = o.rows_incomplete == 1
                    log(f"{o.filename}: OJO, {cuantos(o.rows_incomplete, 'fila')} sin fecha o sin importe que no se "
                        f"{'ha' if una else 'han'} cargado; {'compruébala' if una else 'compruébalas'} en el fichero")
                if o.rows_discarded:
                    log(f"{o.filename}: {cuantos(o.rows_discarded, 'fila')} sin cargar porque el banco las da por pendientes o rechazadas")
        report(log, "Identificando el comercio de los movimientos nuevos")
        n = backfill_clean_keys(conn)
        if n:
            log(f"comercio identificado en {cuantos(n, 'movimiento nuevo', 'movimientos nuevos')}")
    finally:
        conn.close()


def job_categorize(settings: Settings, paths: Paths, log: Logger, *, no_llm: bool = False,
                   refresh: bool = False, rebuild: bool = False, retry: bool = False,
                   second_opinion: bool = False, fill_subs: bool = False, limit: int | None = None) -> None:
    taxonomy = taxonomy_for(paths)
    rules = load_rules(paths.rules, taxonomy=taxonomy)
    conn = repo.connect(settings.paths.db_path, check_same_thread=False)
    recorder: CallRecorder | None = None
    cliente: LLMClient | None = None

    def get_cliente() -> LLMClient:
        nonlocal recorder, cliente
        if recorder is None:
            recorder = CallRecorder(conn)
        if cliente is None:
            cliente = LLMClient(llm, recorder=recorder)
        return cliente

    try:
        if rebuild:
            n_rows, n_mig = rebuild_clean_keys(conn)
            log(f"nombres de comercio recalculados: {cuantos(n_rows, 'movimiento cambia', 'movimientos cambian')} de nombre y "
                f"{cuantos(n_mig, 'comercio conserva', 'comercios conservan')} su categoría con el nuevo")
        backfill_clean_keys(conn)
        if refresh:
            n_upd, n_exam = refresh_rules(conn, rules)
            log(f"reglas reaplicadas: {cuantos(n_upd, 'comercio cambia', 'comercios cambian')}, de {miles(n_exam)} revisados")
        n_dev = apply_refunds(conn)
        if n_dev:
            log(f"devoluciones de compras: {cuantos(n_dev, 'resta', 'restan')} ya del gasto de su comercio")
        report(log, "Buscando los comercios sin categoría")
        jobs = pending_jobs(conn)[:limit]
        log(f"comercios sin categoría: {miles(len(jobs))}")
        report(log, "Aplicando tus reglas")
        n_rules, restantes = apply_rules(conn, jobs, rules)
        log(f"por las reglas: {cuantos(n_rules, 'clasificado')}")
        llm = llm_settings_or_none(paths)
        if restantes and llm is not None and not offline_enabled():
            cli = get_cliente()
            try:
                report(log, f"Buscando parecidos a los comercios ya conocidos ({cuantos(len(restantes), 'comercio')})")
                if llm.models.get("embeddings"):
                    n_emb, restantes = apply_embeddings(conn, restantes, cli, llm.models["embeddings"])
                    log(f"por parecido: {cuantos(n_emb, 'clasificado')}")
            except LLMError as e:
                log(f"por parecido: no se ha podido comprobar ({e}); se sigue sin ello")
            if restantes and not no_llm:
                decider = build_decider(llm, cli)
                n_clef, n_fail = apply_decider(
                    conn, restantes, decider, taxonomy, build_questions(taxonomy),
                    max_workers=llm.max_concurrency,
                    on_count=lambda k, n: report(log, "Preguntando al modelo por cada comercio", k, n),
                )
                log(f"por el modelo: {cuantos(n_clef, 'clasificado')}, {miles(n_fail)} sin respuesta")
        elif restantes:
            motivo = "modo offline" if offline_enabled() else "sin modelo; se pone en Ajustes"
            log(f"{cuantos(len(restantes), 'comercio sigue', 'comercios siguen')} sin categoría: no se ha preguntado al modelo ({motivo})")
        if (retry or second_opinion) and not no_llm:
            if llm is None or offline_enabled():
                log("no se ha preguntado al modelo por los dudosos: " + ("modo offline" if offline_enabled() else "sin modelo; se pone en Ajustes"))
            else:
                from moooney.categorize.reask import reask_dudosas
                from moooney.categorize.second_opinion import run_second_opinion

                cli = get_cliente()
                if retry:
                    report(log, "Volviendo a preguntar por los comercios dudosos")
                    rs = reask_dudosas(
                        conn, build_decider(llm, cli), taxonomy, build_questions(taxonomy),
                        max_workers=llm.max_concurrency, on_progress=lambda k, m: log(f"  {k}: {m}"),
                    )
                    log(f"reintento: {cuantos(rs.examined, 'dudoso')}, {cuantos(rs.improved, 'mejora', 'mejoran')} "
                        f"({cuantos(rs.changed, 'cambia', 'cambian')} de categoría), {miles(rs.failed)} sin respuesta")
                if second_opinion:
                    recorder.flush()
                    report(log, "El modelo de texto revisa los comercios dudosos")
                    ss = run_second_opinion(conn, cli, llm, taxonomy, on_progress=lambda k, m: log(f"  {k}: {m}"))
                    log(f"segunda opinión: {cuantos(ss.examined, 'dudoso')}, {cuantos(ss.changed, 'cambia', 'cambian')} de categoría, "
                        f"{cuantos(ss.confirmed, 'confirmado')}, {cuantos(ss.kept, 'sigue dudoso', 'siguen dudosos')}, "
                        f"{miles(ss.failed)} sin respuesta")
        if fill_subs:
            if llm is None or offline_enabled():
                log("no se ha preguntado al modelo por las subcategorías: " + ("modo offline" if offline_enabled() else "sin modelo; se pone en Ajustes"))
            else:
                from moooney.categorize.pipeline import fill_subcategories

                cli = get_cliente()
                report(log, "Preguntando la subcategoría de los comercios que no la tienen")
                n_exam, n_ok, n_ko = fill_subcategories(
                    conn, build_decider(llm, cli), taxonomy,
                    max_workers=llm.max_concurrency)
                log(f"subcategorías: {cuantos(n_exam, 'comercio')} sin ella, {cuantos(n_ok, 'rellenado')}, {miles(n_ko)} sin respuesta válida")
        apply_refunds(conn)  # otra vez: su comercio puede haberse categorizado en esta misma pasada
        repo.mark_card_settlements(conn)
        sin = conn.execute("SELECT COUNT(*) AS n FROM transactions WHERE category IS NULL").fetchone()["n"]
        log(f"movimientos sin categoría: {miles(sin)}")
    finally:
        if cliente is not None:
            cliente.close()
        if recorder is not None:
            recorder.flush()
        conn.close()


def enrich_preview(conn: sqlite3.Connection, paths: Paths) -> list[dict]:
    enr = enrichment_settings_or_none(paths)
    if enr is None:
        return []
    out = []
    for c in select_candidates(conn, enr):
        out.append({
            "key": c.key, "category": c.category, "confidence": c.confidence,
            "query": c.query, "url": nominatim_url(c.query, enr.nominatim_country_codes) if c.query else None,
        })
    return out


def job_enrich(settings: Settings, paths: Paths, log: Logger, *, limit: int | None = None) -> None:
    enr = enrichment_settings_or_none(paths)
    if enr is None:
        log("falta config/enrichment.yaml")
        return
    if not enr.enabled:
        log("la consulta en Internet está desactivada")
        return
    if offline_enabled():
        log("modo offline: no se hace ninguna consulta")
        return
    llm = llm_settings_or_none(paths)
    if llm is None:
        log("sin modelo no se puede usar lo que se encuentre")
        return
    taxonomy = taxonomy_for(paths)
    conn = repo.connect(settings.paths.db_path, check_same_thread=False)
    recorder = CallRecorder(conn)
    try:
        with LLMClient(llm, recorder=recorder) as cliente:
            candidates = select_candidates(conn, enr)
            con_consulta = sum(1 for c in candidates if c.query)
            log(f"{cuantos(len(candidates), 'comercio dudoso', 'comercios dudosos')}, {miles(con_consulta)} con un nombre que se puede consultar")
            total = min(len(candidates), limit) if limit else len(candidates)
            hechas = [0]

            def avance(key: str, prov: str) -> None:
                hechas[0] += 1
                log(f"  {key}: {prov}")
                report(log, "Consultando en Internet los comercios dudosos", min(hechas[0], total), total)

            report(log, "Consultando en Internet los comercios dudosos", 0, total)
            summary = run_enrichment(
                conn, enr, build_providers(enr), build_decider(llm, cliente), taxonomy,
                build_questions(taxonomy), candidates=candidates, limit=limit, on_progress=avance,
            )
            log(f"{cuantos(summary.queried, 'consultado')}, {miles(summary.hits)} con resultado, {cuantos(summary.errors, 'fallo')}")
            log(f"{cuantos(summary.improved, 'mejora', 'mejoran')} ({cuantos(summary.changed_category, 'cambia', 'cambian')} de categoría), "
                f"{cuantos(len(summary.still_low), 'sigue dudoso', 'siguen dudosos')}")
    finally:
        recorder.flush()
        conn.close()


def job_repair_overlaps(settings: Settings, log: Logger) -> int:
    """Arregla lo que cargaron las versiones anteriores a 1.5.1: quita los movimientos que
    entraron dos veces por solaparse extractos y recupera los que se juntaron en uno.
    Devuelve cuántos movimientos se recuperaron (hay que categorizarlos)."""
    from moooney.db.backup import make_backup
    from moooney.ingest.load import (
        find_overlap_duplicates,
        recover_missing,
        remove_overlap_duplicates,
    )

    conn = repo.connect(settings.paths.db_path, check_same_thread=False)
    try:
        report(log, "Buscando movimientos repetidos entre extractos que se solapan")
        ids = find_overlap_duplicates(conn)
        if ids:
            copia = make_backup(settings.paths.db_path, settings.paths.backups_dir, reason="antes-de-quitar-repetidos")
            log(f"copia de la base antes de quitar nada: {copia.name}")
        n = remove_overlap_duplicates(conn, ids)
        log(f"movimientos repetidos quitados: {n}" if n else "ningún movimiento repetido entre extractos")
        report(log, "Releyendo los extractos de la carpeta por si falta algún movimiento")
        r = recover_missing(conn, settings)
        log(f"movimientos recuperados: {r}" if r else "no faltaba ningún movimiento")
        if r:
            backfill_clean_keys(conn)
        repo.mark_card_settlements(conn)
        return r
    finally:
        conn.close()


def job_repair(real: Settings, settings: Settings, paths: Paths, log: Logger) -> None:
    """Revisar extractos solapados y dejar la analítica al día con lo que cambie."""
    stage(log, "Revisar extractos")
    recuperados = job_repair_overlaps(real, log)
    if recuperados:
        stage(log, "Categorizar")
        job_categorize(settings, paths, log)
    stage(log, "Recalcular avisos")
    job_alerts(settings, paths, log)


def job_undo(settings: Settings, paths: Paths, import_id: int, log: Logger) -> None:
    from moooney.db.backup import make_backup
    from moooney.ingest.load import undo_import

    conn = repo.connect(settings.paths.db_path, check_same_thread=False)
    try:
        copia = make_backup(settings.paths.db_path, settings.paths.backups_dir, reason="antes-de-deshacer")
        log(f"copia de la base antes de quitar nada: {copia.name}")
        quitados, vuelven, perdidos = undo_import(conn, settings, import_id)
        log(f"{cuantos(quitados, 'movimiento quitado', 'movimientos quitados')}")
        if vuelven:
            log(f"{cuantos(vuelven, 'movimiento vuelve', 'movimientos vuelven')} a entrar: también venían en otro extracto")
            backfill_clean_keys(conn)
        for nombre in perdidos:
            log(f"OJO: {nombre} cubre las mismas fechas y ya no está en la carpeta; súbelo otra vez por si compartían movimientos")
        repo.mark_card_settlements(conn)
    finally:
        conn.close()
    if vuelven:
        job_categorize(settings, paths, log)
    job_alerts(settings, paths, log)


def job_alerts(settings: Settings, paths: Paths, log: Logger) -> int:
    conn = repo.connect(settings.paths.db_path, check_same_thread=False)
    try:
        report(log, "Buscando pagos recurrentes")
        n = refresh_recurring(conn)
        log(f"recurrentes detectados: {n}")
        report(log, "Comprobando presupuestos y avisos")
        found, nuevas = refresh_alerts(conn, paths)
        log(f"avisos detectados: {found}, nuevos: {nuevas}")
    finally:
        conn.close()
    return nuevas


def job_duplicates(settings: Settings, paths: Paths, log: Logger) -> None:
    """El decider opina sobre los grupos de posibles duplicados que aún no tienen veredicto."""
    from moooney.analytics import duplicates

    llm = llm_settings_or_none(paths)
    if llm is None or offline_enabled():
        log("revisión omitida: " + ("modo offline" if offline_enabled() else "sin modelo; se pone en Ajustes"))
        return
    conn = repo.connect(settings.paths.db_path, check_same_thread=False)
    recorder = CallRecorder(conn)
    cliente = LLMClient(llm, recorder=recorder)
    try:
        report(log, "Preguntando al modelo por los posibles duplicados")
        n, dup, ko = duplicates.review(conn, build_decider(llm, cliente, "duplicates"), now=_now(),
                                       max_workers=llm.max_concurrency)
        log(f"posibles duplicados: {cuantos(n, 'grupo revisado', 'grupos revisados')}, {cuantos(dup, 'probable')}, {miles(ko)} sin respuesta válida")
    finally:
        cliente.close()
        recorder.flush()
        conn.close()


def job_backup(settings: Settings, log: Logger) -> None:
    """Copia de seguridad de la base del usuario (ver db/backup.py)."""
    from moooney.db.backup import make_backup

    stage(log, "Copia de seguridad")
    copia = make_backup(settings.paths.db_path, settings.paths.backups_dir, reason="manual")
    mb = f"{copia.stat().st_size / 1e6:.1f}".replace(".", ",")
    log(f"copia guardada: {copia.name} ({mb} MB)")
    log("esta no se borra sola; para volver a ella: moooney backup --restore <fichero>")


def job_reset(settings: Settings, log: Logger) -> None:
    """Empezar de cero: borra movimientos y extractos y conserva memoria de comercios,
    presupuestos y configuración (ver ingest/reset.py)."""
    from moooney.ingest.reset import reset_data

    stage(log, "Borrar movimientos")
    conn = repo.connect(settings.paths.db_path, check_same_thread=False)
    try:
        report(log, "Borrando extractos, movimientos, avisos e informes")
        r = reset_data(conn, settings)
    finally:
        conn.close()
    log(f"borrado: {cuantos(r.movimientos, 'movimiento')} de {cuantos(r.importaciones, 'importación', 'importaciones')}")
    log(f"borrado: {cuantos(r.excel, 'extracto')} de la carpeta de entrada, {miles(r.csv)} CSV y {cuantos(r.informes, 'informe')}")
    log("se conservan la memoria de comercios, los presupuestos y la configuración")
    if r.copia is not None:
        log(f"copia de la base antes de borrar: {r.copia.name} (moooney backup --restore para volver)")


def chat_ask(conn: sqlite3.Connection, paths: Paths, question: str):
    """Pregunta al asistente y guarda la conversación. Devuelve el Answer (o el error en él)."""
    from moooney.chat import agent
    from moooney.chat.tools import Context

    q = agent.check_question(question)  # ValueError si no vale: no se guarda nada
    llm = llm_settings_or_none(paths)
    if offline_enabled():
        raise ValueError("el asistente necesita el modelo y estás en modo offline")
    if llm is None:
        raise ValueError("el asistente necesita un modelo. Ponlo en Ajustes")
    previous = agent.history_for_model(conn)
    agent.save(conn, "user", q)
    refresh_recurring(conn)
    recorder = CallRecorder(conn)
    client = LLMClient(llm, recorder=recorder)
    try:
        answer = agent.ask(client, llm, Context(conn, paths.budgets), q, previous)
        agent.save(conn, "assistant", answer.content, tools_used=answer.tools_used)
    except LLMError as e:
        answer = agent.Answer(content="", error=f"El modelo no ha podido responder: {e}.")
        agent.save(conn, "assistant", answer.error, error=True)
    finally:
        client.close()
        recorder.flush()
    return answer


def recurring_calendar(rows, as_of: str | None, *, months: int = 3) -> str:
    """iCalendar con las próximas apariciones (hasta `months` meses) de cada recurrente activo."""
    from datetime import date, timedelta

    from moooney.analytics.recurring import vencimientos

    if not as_of:
        return "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//moooney//ES\r\nEND:VCALENDAR\r\n"
    hasta = (date.fromisoformat(as_of) + timedelta(days=31 * months)).isoformat()
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//moooney//ES", "X-WR-CALNAME:moooney recurrentes"]
    for r in rows:
        for d in map(date.fromisoformat, vencimientos(r, as_of, hasta)):
            signo = "Ingreso" if r["flow_type"] == "income" else "Cargo"
            texto = f"{signo} {r['key']} ({abs(float(r['amount_avg'])):.{actual().decimales}f} {actual().simbolo})".replace(",", "\\,").replace(";", "\\;")
            lines += ["BEGIN:VEVENT", f"UID:{r['key'].replace(' ', '-')}-{d:%Y%m%d}@moooney",
                      f"DTSTAMP:{d:%Y%m%d}T000000Z", f"DTSTART;VALUE=DATE:{d:%Y%m%d}",
                      f"DTEND;VALUE=DATE:{d + timedelta(days=1):%Y%m%d}", f"SUMMARY:{texto}", "END:VEVENT"]
    return "\r\n".join([*lines, "END:VCALENDAR"]) + "\r\n"


def unrule(conn: sqlite3.Connection, paths: Paths, pattern: str) -> int:
    """Tras quitar una regla: lo que categorizó ella queda como si no hubiera existido. Lo que casa con otra regla pasa a
    esa; lo demás, con sus devoluciones y los comercios que heredaron por parecido, vuelve a no tener categoría para que
    la cascada lo decida. Devuelve cuántos comercios quedan sin categoría."""
    rules = load_rules(paths.rules, taxonomy=taxonomy_for(paths))
    suyas: dict[str, tuple] = {}
    fuera: set[str] = set()
    for key, *era in conn.execute("SELECT key, category, subcategory, flow_type FROM merchants WHERE source = 'rule'"):
        m = match_rules(key, rules)
        if re.search(pattern, key) and (m is None or [m.category, m.subcategory, m.flow_type] != era):
            suyas[key] = tuple(era)
            if m is None:
                fuera.add(key)
    fuera |= {d for d, in conn.execute("SELECT key FROM merchants WHERE source = 'rule' AND key LIKE 'DEVOLUCION %'")
              if d[11:] in fuera and match_rules(d, rules) is None}
    for r in conn.execute("SELECT m.key, m.category, m.subcategory, m.flow_type, e.model, e.vector FROM merchants m"
                          " JOIN merchant_embeddings e ON e.key = m.key WHERE m.source = 'embedding'").fetchall():
        if (r["category"], r["subcategory"], r["flow_type"]) not in suyas.values():
            continue
        hit = embed.find_similar_labeled(conn, embed._from_blob(r["vector"]), model=r["model"])
        if hit and hit[0]["key"] in suyas:
            fuera.add(r["key"])
    with conn:
        for k in fuera:
            conn.execute("DELETE FROM merchants WHERE key = ?", (k,))
            conn.execute("UPDATE transactions SET category = NULL, subcategory = NULL, flow_type = NULL,"
                         " confidence = NULL WHERE concept_clean = ?", (k,))
    reapply_all_rules(conn, paths)
    return sum(repo.get_merchant(conn, k) is None for k in fuera)


def _quick(llm: LLMSettings) -> LLMSettings:
    """Para lo que se pinta mientras escribes: si el modelo tarda, mejor nada que esperar."""
    return llm.model_copy(update={"timeout_s": min(llm.timeout_s, 8.0), "max_retries": 0})


def chat_suggest(conn: sqlite3.Connection, paths: Paths) -> list[str]:
    """Con qué seguir la conversación, según el modelo ligero. [] si no hay modelo o no responde."""
    from moooney.chat import agent, followups

    llm = llm_settings_or_none(paths)
    if llm is None or offline_enabled() or not followups.suggest_model(llm):
        return []
    recorder = CallRecorder(conn)
    client = LLMClient(_quick(llm), recorder=recorder)
    try:
        return followups.model_followups(client, llm, agent.history_for_model(conn))
    finally:
        client.close()
        recorder.flush()


def chat_complete(conn: sqlite3.Connection, paths: Paths, typed: str) -> list[str]:
    """Cómo terminar lo que se está escribiendo, según el modelo ligero. [] si no hay modelo."""
    from moooney.chat import agent, followups

    llm = llm_settings_or_none(paths)
    if llm is None or offline_enabled() or not followups.suggest_model(llm) or len(typed.strip()) < followups.MIN_TYPED:
        return []
    recorder = CallRecorder(conn)
    client = LLMClient(_quick(llm), recorder=recorder)
    try:
        return followups.model_completions(client, llm, agent.history_for_model(conn), typed)
    finally:
        client.close()
        recorder.flush()
