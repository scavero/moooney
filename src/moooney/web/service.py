"""Acciones de la web: las mismas operaciones que la CLI, sin pasar por `rich`.

Cada función recibe su propia conexión (los trabajos corren en hilos) y un
`log` al que escribe líneas legibles. Nada aquí imprime por pantalla.
"""

import re
import sqlite3
from datetime import datetime
from pathlib import Path

import yaml

from moooney import espacios, pais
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
from moooney.dinero import eur, miles, redondea
from moooney.enrich.providers import build_providers, nominatim_url
from moooney.enrich.runner import run_enrichment, select_candidates
from moooney.enrich.settings import EnrichmentSettings, load_enrichment_settings
from moooney.idioma import _, ngettext, numero
from moooney.ingest.load import ingest_directory
from moooney.llm.client import (
    CallRecorder,
    LLMClient,
    LLMError,
    LLMSettings,
    load_llm_settings,
    offline_enabled,
)
from moooney.llm.decide import FORMATO, ClefChatDecider, build_decider
from moooney.monedas import actual, umbral
from moooney.web.jobs import Logger, pausa, report, stage


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class Paths:
    """Rutas de configuración junto a settings.yaml (por defecto, config/). Los límites son dinero: cada moneda tiene los suyos."""

    def __init__(self, config_dir: Path, settings: Settings | None = None) -> None:
        self.config_dir = config_dir
        self.llm = config_dir / "llm.yaml"
        self.enrichment = config_dir / "enrichment.yaml"
        self.budgets = espacios.ruta_presupuestos(settings, config_dir) if settings else config_dir / "budgets.yaml"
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


# Lo que ocupan, de ollama.com/library (30-12-2026). Todos usan herramientas; la memoria deja sitio al contexto que pide Pregunta.
PROPUESTOS = [(8, "qwen3.5:4b", 3.3), (12, "qwen3.5:9b", 6.6), (24, "qwen3.5:27b", 17)]
CONTEXTO_MINIMO, CONTEXTO_RECOMENDADO = 8_000, 16_384  # solo las instrucciones y las consultas de Pregunta ya son unos 4.000
EN_ESTE_EQUIPO = ("http://localhost:11434/v1", "http://host.docker.internal:11434/v1", "http://localhost:1234/v1")


def _busca_servidor(llm: LLMSettings, transport) -> LLMSettings | None:
    """El primer servidor de modelos de este equipo que conteste: Ollama, Ollama visto desde Docker o LM Studio."""
    for url in EN_ESTE_EQUIPO:
        posible = llm.model_copy(update={"base_url": url, "timeout_s": 2.0})
        with LLMClient(posible, transport=transport, clave="") as c:
            try:
                c.list_models()
                return posible.model_copy(update={"timeout_s": llm.timeout_s})
            except LLMError:
                continue
    return None


def _prueba_modelo(client: LLMClient, modelo: str) -> tuple[bool, str]:
    try:
        sabe = client.usa_herramientas(modelo)
    except LLMError as e:
        return False, _("{modelo} no contesta: {motivo}.", modelo=modelo, motivo=_(str(e)))
    if not sabe:
        return False, _("{modelo} puede clasificar comercios, pero no hace consultas: Pregunta no funcionará con él. Prueba otro.", modelo=modelo)
    hay = client.contexto(modelo)
    if hay and hay < CONTEXTO_MINIMO:
        return False, _("{modelo} funciona, pero Ollama solo le deja leer {hay} tokens y Pregunta necesita más. En los ajustes de Ollama, sube"
                        " «Context length» a 16k (o arráncalo con OLLAMA_CONTEXT_LENGTH={n}).", modelo=modelo, hay=hay, n=CONTEXTO_RECOMENDADO)
    return True, _("{modelo} sirve para clasificar y para Pregunta.", modelo=modelo)


def _prueba_decision(client: LLMClient, modelo: str) -> str | None:
    """Lo que falla en el modelo de decisión, o None. Uno de chat no sabe qué hacer con una pregunta sin instrucciones. Va una inventada."""
    opciones = {"Compras": "ropa, libros, tecnología", "Otros": "no se sabe"}
    try:
        r = ClefChatDecider(client, modelo, "connection_test").decide(
            "Concepto de un apunte: LIBRERIA INVENTADA. Importe medio: -20 EUR (gasto) en 3 apariciones.",
            {"category": {"type": "choice", "instructions": "Categoria del movimiento", "criteria": opciones}})
    except LLMError as e:
        if str(e) != FORMATO:
            return _("{modelo} no contesta: {motivo}.", modelo=modelo, motivo=_(str(e)))
    else:
        if r["category"].choice in opciones:
            return None
    return _("{modelo} no es un modelo de decisión y no clasificaría nada. Deja «Decisión» vacío y lo hará el principal.", modelo=modelo)


def test_llm_connection(paths: Paths, *, transport=None, conn: sqlite3.Connection | None = None, escrito: dict | None = None) -> dict:
    """Comprueba dirección y clave con GET /models y, si hay modelo elegido, que sepa hacer lo que se le va a pedir. Nunca registra ni
    devuelve la clave. `escrito`: lo que hay en el formulario sin guardar (`url`, `redaccion`, `clef` y `clave`, None si vale la guardada)."""
    if offline_enabled():
        return {"ok": False, "message": _("Modo offline: desactívalo en esta página para probar.")}
    try:
        llm = load_llm_settings(paths.llm)
    except FileNotFoundError:
        return {"ok": False, "message": _("Falta config/llm.yaml.")}
    clave, encontrado = None, None
    if escrito is not None:
        clave = escrito["clave"]
        llm = llm.model_copy(update={"base_url": escrito["url"], "models": llm.models | {p: escrito[p] for p in ("redaccion", "clef")}})
    if not llm.base_url:
        if (llm := _busca_servidor(llm, transport)) is None:
            return {"ok": False, "message": _("No hay ningún servidor de modelos en este equipo. Instala Ollama y descarga uno de los propuestos,"
                                              " o escribe la dirección del tuyo.")}
        encontrado, clave = llm.base_url, ""
    # el primer uso carga el modelo en memoria, y puede tardar más que una petición normal
    llm = llm.model_copy(update={"timeout_s": max(llm.espera, 90.0), "max_retries": 0})
    recorder = CallRecorder(conn) if conn is not None else None
    client = LLMClient(llm, transport=transport, recorder=recorder, clave=clave)
    try:
        return {"url": encontrado, **_comprueba(client, llm)}
    except LLMError as e:
        return {"ok": False, "message": _("No funciona: {motivo}.", motivo=_(str(e)))}
    finally:
        client.close()
        if recorder is not None:
            recorder.flush()


def _comprueba(client: LLMClient, llm: LLMSettings) -> dict:
    modelos = client.list_models()
    if not modelos:
        return {"ok": False, "models": [], "message": _("El servidor contesta, pero no tiene ningún modelo. Descarga uno de los propuestos.")}
    hay = ngettext("Conecta: {n} modelo.", "Conecta: {n} modelos.", len(modelos))
    if not llm.models.get("redaccion"):
        return {"ok": False, "models": modelos, "message": hay + " " + _("Elige uno en «Modelo principal» y guarda.")}
    ofrecidos = {m.removesuffix(":latest") for m in modelos}  # Ollama añade la etiqueta
    faltan = sorted({m for m in llm.models.values() if m and m.removesuffix(":latest") not in ofrecidos})
    if faltan:
        return {"ok": False, "models": modelos, "message": hay + " " + _("El servidor no ofrece: {modelos}.", modelos=", ".join(faltan))}
    ok, dice = _prueba_modelo(client, llm.models["redaccion"])
    if ok and (clef := llm.models.get("clef")) and (falla := _prueba_decision(client, clef)):
        ok, dice = False, falla
    return {"ok": ok, "models": modelos, "message": dice}


# ---------- ediciones directas (rápidas, en la petición) ----------


def _elegida(taxonomy: Taxonomy, category: str, subcategory: str | None = None, flow_type: str | None = None) -> tuple[str, str | None, str]:
    """(categoría, subcategoría, flujo) de lo que manda un desplegable: "Categoría|subcategoría" o la categoría sola. Sin flujo válido, el suyo."""
    if "|" in category:
        category, _sep, subcategory = category.partition("|")
    if category not in taxonomy.categories:
        raise ValueError(_("categoría desconocida: {categoría}", categoría=category))
    if subcategory not in taxonomy.categories[category].subcategories:
        subcategory = None
    if flow_type not in taxonomy.flow_types:
        # un Bizum no es un traspaso, aunque vaya en Transferencias: el recibido devuelve un gasto y el enviado lo es
        flow_type = "expense" if (subcategory or "").startswith("bizum ") else taxonomy.default_flow_type(category)
    return category, subcategory, flow_type


def set_transaction_category(conn: sqlite3.Connection, taxonomy: Taxonomy, tx_id: int, category: str, *, con_su_nota: bool = False) -> int:
    """La categoría de un solo movimiento, o de todos los Bizum con su misma nota. Devuelve cuántos cambian."""
    category, subcategory, flow_type = _elegida(taxonomy, category)
    return repo.set_override(conn, tx_id, category=category, subcategory=subcategory, flow_type=flow_type, now=_now(), con_su_nota=con_su_nota)


def set_merchant_category(
    conn: sqlite3.Connection, taxonomy: Taxonomy, key: str, category: str, flow_type: str | None,
    subcategory: str | None = None,
) -> int:
    """Corrección manual: source=user, confianza 1. Devuelve transacciones afectadas.

    `category` puede venir como "Categoría|subcategoría" (el desplegable único de la web).
    Sin subcategoría válida se conserva la que tenía el comercio, si la categoría no cambia."""
    old = repo.get_merchant(conn, key)
    if old is not None and "|" not in category and old["category"] == category and subcategory not in taxonomy.categories[category].subcategories:
        subcategory = old["subcategory"]
    category, subcategory, flow_type = _elegida(taxonomy, category, subcategory, flow_type)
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
        raise ValueError(_("esa corrección no se puede deshacer: no hay otra clasificación que restaurar"))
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

    rules = load_rules(paths.rules if paths else None, taxonomy_for(paths) if paths else None, pais.guardado(conn))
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
    rules = load_rules(paths.rules, taxonomy_for(paths), pais.guardado(conn))
    cambiadas, _ = refresh_rules(conn, rules)
    nuevas, _ = apply_rules(conn, pending_jobs(conn), rules)
    apply_refunds(conn)  # las devoluciones van con su comercio
    repo.mark_card_settlements(conn)  # una liquidación recién clasificada puede tener ya sus compras importadas
    return cambiadas + nuevas


def set_budget(conn: sqlite3.Connection, paths: Paths, category: str, amount: float) -> None:
    """Cambia un límite del mes en curso y los siguientes; con 0 se quita."""
    if not 0 <= amount <= umbral(budgets_mod.MAX_LIMIT):  # tampoco deja pasar un NaN
        raise ValueError(_("escribe un importe de 0 a {máximo}; con 0 se quita el límite", máximo=eur(umbral(budgets_mod.MAX_LIMIT))))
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


def sin_modelo() -> str:
    return _("modo offline") if offline_enabled() else _("sin modelo; se pone en Ajustes")


def job_ingest(settings: Settings, log: Logger) -> None:
    conn = repo.connect(settings.paths.db_path, check_same_thread=False)
    try:
        report(log, _("Leyendo los extractos de la carpeta y cargando los movimientos"))
        outcomes = ingest_directory(settings.paths.excel_dir, conn, settings)
        if not outcomes:
            log(_("no hay extractos en {carpeta}", carpeta=settings.paths.excel_dir))
        for o in outcomes:
            if o.error:
                log(_("{fichero}: no se ha podido leer ({motivo}); los demás siguen", fichero=o.filename, motivo=o.error))
            elif o.skipped:
                log(_("{fichero}: ya importado, se omite", fichero=o.filename))
            else:
                log(f"{o.filename}: {ngettext('{n} fila', '{n} filas', o.rows_total)}, {ngettext('{n} nueva', '{n} nuevas', o.rows_new)} ({o.date_min} … {o.date_max})")
                if o.rows_incomplete:
                    log(ngettext("{fichero}: OJO, {n} fila sin fecha o sin importe que no se ha cargado; compruébala en el fichero",
                                 "{fichero}: OJO, {n} filas sin fecha o sin importe que no se han cargado; compruébalas en el fichero",
                                 o.rows_incomplete, fichero=o.filename))
                if o.rows_discarded:
                    log(ngettext("{fichero}: {n} fila sin cargar porque el banco la da por pendiente o rechazada",
                                 "{fichero}: {n} filas sin cargar porque el banco las da por pendientes o rechazadas",
                                 o.rows_discarded, fichero=o.filename))
        report(log, _("Identificando el comercio de los movimientos nuevos"))
        n = backfill_clean_keys(conn)
        if n:
            log(ngettext("comercio identificado en {n} movimiento nuevo", "comercio identificado en {n} movimientos nuevos", n))
    finally:
        conn.close()


def job_categorize(settings: Settings, paths: Paths, log: Logger, *, no_llm: bool = False,
                   refresh: bool = False, rebuild: bool = False, retry: bool = False,
                   second_opinion: bool = False, fill_subs: bool = False, limit: int | None = None) -> None:
    taxonomy = taxonomy_for(paths)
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
        rules = load_rules(paths.rules, taxonomy, pais.guardado(conn))
        if rebuild:
            n_rows, n_mig = rebuild_clean_keys(conn)
            log(ngettext("nombres de comercio recalculados: {n} movimiento cambia de nombre", "nombres de comercio recalculados: {n} movimientos cambian de nombre", n_rows))
            log(ngettext("{n} comercio conserva su categoría con el nombre nuevo", "{n} comercios conservan su categoría con el nombre nuevo", n_mig))
        backfill_clean_keys(conn)
        if refresh:
            n_upd, n_exam = refresh_rules(conn, rules)
            log(ngettext("reglas reaplicadas: {n} comercio cambia, de {total} revisados", "reglas reaplicadas: {n} comercios cambian, de {total} revisados",
                         n_upd, total=miles(n_exam)))
        n_dev = apply_refunds(conn)
        if n_dev:
            log(ngettext("devoluciones de compras: {n} resta ya del gasto de su comercio", "devoluciones de compras: {n} restan ya del gasto de su comercio", n_dev))
        report(log, _("Buscando los comercios sin categoría"))
        jobs = pending_jobs(conn)[:limit]
        log(_("comercios sin categoría: {n}", n=miles(len(jobs))))
        report(log, _("Aplicando tus reglas"))
        n_rules, restantes = apply_rules(conn, jobs, rules)
        log(ngettext("por las reglas: {n} clasificado", "por las reglas: {n} clasificados", n_rules))
        llm = llm_settings_or_none(paths)
        if restantes and llm is not None and not offline_enabled():
            cli = get_cliente()
            try:
                report(log, ngettext("Buscando parecidos a los comercios ya conocidos ({n} comercio)",
                                     "Buscando parecidos a los comercios ya conocidos ({n} comercios)", len(restantes)))
                if llm.models.get("embeddings"):
                    n_emb, restantes = apply_embeddings(conn, restantes, cli, llm.models["embeddings"])
                    log(ngettext("por parecido: {n} clasificado", "por parecido: {n} clasificados", n_emb))
            except LLMError as e:
                log(_("por parecido: no se ha podido comprobar ({motivo}); se sigue sin ello", motivo=_(str(e))))
            if restantes and not no_llm:
                decider = build_decider(llm, cli)
                n_clef, n_fail = apply_decider(
                    conn, restantes, decider, taxonomy, build_questions(taxonomy),
                    max_workers=llm.a_la_vez,
                    on_count=lambda k, n: report(log, _("Preguntando al modelo por cada comercio"), k, n),
                )
                log(ngettext("por el modelo: {n} clasificado, {fallos} sin respuesta", "por el modelo: {n} clasificados, {fallos} sin respuesta", n_clef, fallos=miles(n_fail)))
                if n_fail and cli.ultimo_fallo and not cli.parado:  # si se ha parado, ya lo dice `pausa`
                    log(f"  {_(cli.ultimo_fallo)}")
        elif restantes:
            log(ngettext("{n} comercio sigue sin categoría: no se ha preguntado al modelo ({motivo})",
                         "{n} comercios siguen sin categoría: no se ha preguntado al modelo ({motivo})", len(restantes), motivo=sin_modelo()))
        if (retry or second_opinion) and not no_llm:
            if llm is None or offline_enabled():
                log(_("no se ha preguntado al modelo por los dudosos: {motivo}", motivo=sin_modelo()))
            else:
                from moooney.categorize.reask import reask_dudosas
                from moooney.categorize.second_opinion import run_second_opinion

                cli = get_cliente()
                if retry:
                    report(log, _("Volviendo a preguntar por los comercios dudosos"))
                    rs = reask_dudosas(
                        conn, build_decider(llm, cli), taxonomy, build_questions(taxonomy),
                        max_workers=llm.a_la_vez, on_progress=lambda k, m: log(f"  {k}: {m}"),
                    )
                    log(_("reintento: {dudosos} dudosos, {mejoran} mejoran ({cambian} cambian de categoría), {fallos} sin respuesta",
                          dudosos=miles(rs.examined), mejoran=miles(rs.improved), cambian=miles(rs.changed), fallos=miles(rs.failed)))
                if second_opinion:
                    recorder.flush()
                    report(log, _("El modelo de texto revisa los comercios dudosos"))
                    ss = run_second_opinion(conn, cli, llm, taxonomy, on_progress=lambda k, m: log(f"  {k}: {m}"))
                    log(_("segunda opinión: {dudosos} dudosos, {cambian} cambian de categoría, {confirmados} confirmados, {siguen} siguen dudosos, "
                          "{fallos} sin respuesta", dudosos=miles(ss.examined), cambian=miles(ss.changed), confirmados=miles(ss.confirmed),
                          siguen=miles(ss.kept), fallos=miles(ss.failed)))
        if fill_subs:
            if llm is None or offline_enabled():
                log(_("no se ha preguntado al modelo por las subcategorías: {motivo}", motivo=sin_modelo()))
            else:
                from moooney.categorize.pipeline import fill_subcategories

                cli = get_cliente()
                report(log, _("Preguntando la subcategoría de los comercios que no la tienen"))
                n_exam, n_ok, n_ko = fill_subcategories(
                    conn, build_decider(llm, cli), taxonomy,
                    max_workers=llm.a_la_vez)
                log(_("subcategorías: {total} comercios sin ella, {rellenados} rellenados, {fallos} sin respuesta válida",
                      total=miles(n_exam), rellenados=miles(n_ok), fallos=miles(n_ko)))
        if cliente is not None:
            pausa(log, cliente.parado)
        apply_refunds(conn)  # otra vez: su comercio puede haberse categorizado en esta misma pasada
        repo.mark_card_settlements(conn)
        sin = conn.execute("SELECT COUNT(*) AS n FROM transactions WHERE category IS NULL").fetchone()["n"]
        log(_("movimientos sin categoría: {n}", n=miles(sin)))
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
        log(_("falta config/enrichment.yaml"))
        return
    if not enr.enabled:
        log(_("la consulta en Internet está desactivada"))
        return
    if offline_enabled():
        log(_("modo offline: no se hace ninguna consulta"))
        return
    llm = llm_settings_or_none(paths)
    if llm is None:
        log(_("sin modelo no se puede usar lo que se encuentre"))
        return
    taxonomy = taxonomy_for(paths)
    conn = repo.connect(settings.paths.db_path, check_same_thread=False)
    recorder = CallRecorder(conn)
    try:
        with LLMClient(llm, recorder=recorder) as cliente:
            candidates = select_candidates(conn, enr)
            con_consulta = sum(1 for c in candidates if c.query)
            log(ngettext("{n} comercio dudoso, {con_nombre} con un nombre que se puede consultar",
                         "{n} comercios dudosos, {con_nombre} con un nombre que se puede consultar", len(candidates), con_nombre=miles(con_consulta)))
            total = min(len(candidates), limit) if limit else len(candidates)
            hechas = [0]

            def avance(key: str, prov: str) -> None:
                hechas[0] += 1
                log(f"  {key}: {prov}")
                report(log, _("Consultando en Internet los comercios dudosos"), min(hechas[0], total), total)

            report(log, _("Consultando en Internet los comercios dudosos"), 0, total)
            summary = run_enrichment(
                conn, enr, build_providers(enr), build_decider(llm, cliente), taxonomy,
                build_questions(taxonomy), candidates=candidates, limit=limit, on_progress=avance,
            )
            log(_("{total} consultados, {hallados} con resultado, {fallos} fallos", total=miles(summary.queried), hallados=miles(summary.hits),
                  fallos=miles(summary.errors)))
            log(_("{mejoran} mejoran ({cambian} cambian de categoría), {siguen} siguen dudosos", mejoran=miles(summary.improved),
                  cambian=miles(summary.changed_category), siguen=miles(len(summary.still_low))))
            pausa(log, cliente.parado)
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
        report(log, _("Buscando movimientos repetidos entre extractos que se solapan"))
        ids = find_overlap_duplicates(conn)
        if ids:
            copia = make_backup(settings.paths.db_path, settings.paths.backups_dir, reason="antes-de-quitar-repetidos")
            log(_("copia de la base antes de quitar nada: {fichero}", fichero=copia.name))
        n = remove_overlap_duplicates(conn, ids)
        log(_("movimientos repetidos quitados: {n}", n=n) if n else _("ningún movimiento repetido entre extractos"))
        report(log, _("Releyendo los extractos de la carpeta por si falta algún movimiento"))
        r = recover_missing(conn, settings)
        log(_("movimientos recuperados: {n}", n=r) if r else _("no faltaba ningún movimiento"))
        if r:
            backfill_clean_keys(conn)
        repo.mark_card_settlements(conn)
        return r
    finally:
        conn.close()


def job_repair(real: Settings, settings: Settings, paths: Paths, log: Logger) -> None:
    """Revisar extractos solapados y dejar la analítica al día con lo que cambie."""
    stage(log, _("Revisar extractos"))
    recuperados = job_repair_overlaps(real, log)
    if recuperados:
        stage(log, _("Categorizar"))
        job_categorize(settings, paths, log)
    stage(log, _("Recalcular avisos"))
    job_alerts(settings, paths, log)


def job_undo(settings: Settings, paths: Paths, import_id: int, log: Logger) -> None:
    from moooney.db.backup import make_backup
    from moooney.ingest.load import undo_import

    conn = repo.connect(settings.paths.db_path, check_same_thread=False)
    try:
        copia = make_backup(settings.paths.db_path, settings.paths.backups_dir, reason="antes-de-deshacer")
        log(_("copia de la base antes de quitar nada: {fichero}", fichero=copia.name))
        quitados, vuelven, perdidos = undo_import(conn, settings, import_id)
        log(ngettext("{n} movimiento quitado", "{n} movimientos quitados", quitados))
        if vuelven:
            log(ngettext("{n} movimiento vuelve a entrar: también venía en otro extracto", "{n} movimientos vuelven a entrar: también venían en otro extracto", vuelven))
            backfill_clean_keys(conn)
        for nombre in perdidos:
            log(_("OJO: {fichero} cubre las mismas fechas y ya no está en la carpeta; súbelo otra vez por si compartían movimientos", fichero=nombre))
        repo.mark_card_settlements(conn)
    finally:
        conn.close()
    if vuelven:
        job_categorize(settings, paths, log)
    job_alerts(settings, paths, log)


def job_alerts(settings: Settings, paths: Paths, log: Logger) -> int:
    conn = repo.connect(settings.paths.db_path, check_same_thread=False)
    try:
        report(log, _("Buscando pagos recurrentes"))
        n = refresh_recurring(conn)
        log(_("recurrentes detectados: {n}", n=n))
        report(log, _("Comprobando presupuestos y avisos"))
        found, nuevas = refresh_alerts(conn, paths)
        log(_("avisos detectados: {total}, nuevos: {nuevos}", total=found, nuevos=nuevas))
    finally:
        conn.close()
    return nuevas


def job_duplicates(settings: Settings, paths: Paths, log: Logger) -> None:
    """El decider opina sobre los grupos de posibles duplicados que aún no tienen veredicto."""
    from moooney.analytics import duplicates

    llm = llm_settings_or_none(paths)
    if llm is None or offline_enabled():
        log(_("revisión omitida: {motivo}", motivo=sin_modelo()))
        return
    conn = repo.connect(settings.paths.db_path, check_same_thread=False)
    recorder = CallRecorder(conn)
    cliente = LLMClient(llm, recorder=recorder)
    try:
        report(log, _("Preguntando al modelo por los posibles duplicados"))
        n, dup, ko = duplicates.review(conn, build_decider(llm, cliente, "duplicates"), now=_now(),
                                       max_workers=llm.a_la_vez)
        log(_("posibles duplicados: {revisados} grupos revisados, {probables} probables, {fallos} sin respuesta válida",
              revisados=miles(n), probables=miles(dup), fallos=miles(ko)))
        pausa(log, cliente.parado)
    finally:
        cliente.close()
        recorder.flush()
        conn.close()


def job_backup(settings: Settings, log: Logger) -> None:
    """Copia de seguridad de la base del usuario (ver db/backup.py)."""
    from moooney.db.backup import make_backup

    stage(log, _("Copia de seguridad"))
    copia = make_backup(settings.paths.db_path, settings.paths.backups_dir, reason="manual")
    log(_("copia guardada: {fichero} ({mb} MB)", fichero=copia.name, mb=numero(copia.stat().st_size / 1e6, 1)))
    log(_("esta no se borra sola; para volver a ella: {orden}", orden="moooney backup --restore"))


def job_reset(settings: Settings, log: Logger) -> None:
    """Empezar de cero: borra movimientos y extractos y conserva memoria de comercios,
    presupuestos y configuración (ver ingest/reset.py)."""
    from moooney.ingest.reset import reset_data

    stage(log, _("Borrar movimientos"))
    conn = repo.connect(settings.paths.db_path, check_same_thread=False)
    try:
        report(log, _("Borrando extractos, movimientos, avisos e informes"))
        r = reset_data(conn, settings)
    finally:
        conn.close()
    log(_("borrados: {movimientos} movimientos, {importaciones} importaciones, {extractos} extractos, {csv} CSV y {informes} informes",
          movimientos=miles(r.movimientos), importaciones=miles(r.importaciones), extractos=miles(r.excel), csv=miles(r.csv), informes=miles(r.informes)))
    log(_("se conservan la memoria de comercios, los presupuestos y la configuración"))
    if r.copia is not None:
        log(_("copia de la base antes de borrar: {fichero} ({orden} para volver)", fichero=r.copia.name, orden="moooney backup --restore"))


def chat_ask(conn: sqlite3.Connection, paths: Paths, question: str):
    """Pregunta al asistente y guarda la conversación. Devuelve el Answer (o el error en él)."""
    from moooney.chat import agent
    from moooney.chat.tools import Context

    q = agent.check_question(question)  # ValueError si no vale: no se guarda nada
    llm = llm_settings_or_none(paths)
    if offline_enabled():
        raise ValueError(_("el asistente necesita el modelo y estás en modo offline"))
    if llm is None:
        raise ValueError(_("el asistente necesita un modelo. Ponlo en Ajustes"))
    previous = agent.history_for_model(conn)
    agent.save(conn, "user", q)
    refresh_recurring(conn)
    recorder = CallRecorder(conn)
    client = LLMClient(llm, recorder=recorder)
    try:
        answer = agent.ask(client, llm, Context(conn, paths.budgets), q, previous)
        agent.save(conn, "assistant", answer.content, tools_used=answer.tools_used)
    except LLMError as e:
        answer = agent.Answer(content="", error=_("El modelo no ha podido responder: {motivo}.", motivo=_(str(e))))
        agent.save(conn, "assistant", answer.error, error=True)
    finally:
        client.close()
        recorder.flush()
    return answer


def recurring_calendar(rows, as_of: str | None, *, months: int = 3, de: str = "") -> str:
    """iCalendar con las próximas apariciones (hasta `months` meses) de cada recurrente activo."""
    from datetime import date, timedelta

    from moooney.analytics.recurring import vencimientos

    if not as_of:
        return "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//moooney//ES\r\nEND:VCALENDAR\r\n"
    hasta = (date.fromisoformat(as_of) + timedelta(days=31 * months)).isoformat()
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//moooney//ES", "X-WR-CALNAME:" + _("moooney recurrentes") + de]
    for r in rows:
        for d in map(date.fromisoformat, vencimientos(r, as_of, hasta)):
            signo = _("Ingreso") if r["flow_type"] == "income" else _("Cargo")
            texto = f"{signo} {r['key']} ({abs(float(r['amount_avg'])):.{actual().decimales}f} {actual().simbolo})".replace(",", "\\,").replace(";", "\\;")
            lines += ["BEGIN:VEVENT", f"UID:{r['key'].replace(' ', '-')}-{d:%Y%m%d}@moooney",
                      f"DTSTAMP:{d:%Y%m%d}T000000Z", f"DTSTART;VALUE=DATE:{d:%Y%m%d}",
                      f"DTEND;VALUE=DATE:{d + timedelta(days=1):%Y%m%d}", f"SUMMARY:{texto}", "END:VEVENT"]
    return "\r\n".join([*lines, "END:VCALENDAR"]) + "\r\n"


def unrule(conn: sqlite3.Connection, paths: Paths, pattern: str) -> int:
    """Tras quitar una regla: lo que categorizó ella queda como si no hubiera existido. Lo que casa con otra regla pasa a
    esa; lo demás, con sus devoluciones y los comercios que heredaron por parecido, vuelve a no tener categoría para que
    la cascada lo decida. Devuelve cuántos comercios quedan sin categoría."""
    rules = load_rules(paths.rules, taxonomy_for(paths), pais.guardado(conn))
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
    return llm.model_copy(update={"timeout_s": min(llm.espera, 8.0), "max_retries": 0})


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
