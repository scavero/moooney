"""CLI de moooney: ingesta, categorización, enriquecimiento y revisión."""

import contextlib
import importlib.metadata
import json
import os
from pathlib import Path
from typing import Literal

import typer
from rich.console import Console
from rich.table import Table

from moooney import envfile, espacios, idioma, pais
from moooney.analytics import alerts as alerts_mod
from moooney.analytics import budgets as budgets_mod
from moooney.analytics import periods
from moooney.analytics.metrics import build_report
from moooney.analytics.recurring import load_recurring
from moooney.categorize.evaluate import CALIBRATION_BINS, evaluate, load_labels
from moooney.categorize.keys import backfill_clean_keys, key_stats
from moooney.categorize.pipeline import (
    apply_rules,
    build_questions,
    pending_jobs,
)
from moooney.categorize.rules import load_rules
from moooney.categorize.taxonomy import clave_categoria, load_taxonomy, nombre_categoria
from moooney.config import Settings, config_dir, load_settings, raiz
from moooney.db import repo
from moooney.dinero import eur as _eur
from moooney.enrich.providers import build_providers, nominatim_url
from moooney.enrich.runner import EnrichSummary, run_enrichment, select_candidates
from moooney.enrich.settings import load_enrichment_settings
from moooney.idioma import N_, _, ngettext
from moooney.ingest.columnas import COLUMNAS
from moooney.ingest.leer import leer_extracto
from moooney.ingest.load import ingest_directory
from moooney.ingest.parse_santander import HeaderError, ParseError
from moooney.ingest.perfil import propone
from moooney.ingest.tablas import lee_tabla
from moooney.ingest.valores import ORDENES
from moooney.llm.client import (
    CallRecorder,
    LLMClient,
    load_llm_settings,
    offline_enabled,
)
from moooney.llm.decide import build_decider
from moooney.monedas import actual
from moooney.web import service
from moooney.web.jobs import pausa


def _lee_idioma(args: list[str]) -> None:
    """MOOONEY_IDIOMA puede estar solo en data/.env (Ajustes), y la ayuda sale antes de que la orden abra su configuración. Aquí solo se lee:
    pedir la ayuda no crea carpetas ni claves."""
    config = next((Path(v or sig) for a, sig in zip(args, [*args[1:], ""], strict=True) for n, _igual, v in [a.partition("=")] if n == "--config"), None)
    if not (config or raiz() / "config" / "settings.yaml").is_file():
        return
    try:
        settings = load_settings(config)
    except Exception:  # noqa: BLE001  # la configuración está mal: lo dirá la orden
        return
    envfile.lee_env_files(settings.paths.db_path.parent, (idioma.VARIABLE,))


def _traduce_ayuda(orden) -> None:
    """La ayuda se escribe con `N_` al cargar el módulo. Typer construye las órdenes de nuevo en cada ejecución: se traducen ahí, todas a la vez."""
    orden.help = orden.help and _(orden.help)
    for p in orden.params:
        p.help = p.help and _(p.help)
        p.metavar = p.metavar and _(p.metavar)
    for otra in getattr(orden, "commands", {}).values():
        _traduce_ayuda(otra)


class _Ordenes(typer.core.TyperGroup):
    def make_context(self, info_name, args, parent=None, **extra):
        _lee_idioma(args)
        _traduce_ayuda(self)
        return super().make_context(info_name, args, parent, **extra)

    def invoke(self, ctx):
        try:
            return super().invoke(ctx)
        except repo.BaseInservible as e:
            console.print(str(e), style="red", markup=False, soft_wrap=True)
            raise typer.Exit(code=1) from None


app = typer.Typer(cls=_Ordenes)
console = Console()

CONFIG_OPTION = typer.Option(None, "--config", help=N_("Ruta a settings.yaml."))


_moneda: str | None = None  # `--moneda`, para toda la orden


def _muestra_version(valor: bool) -> None:
    if valor:
        try:
            version = importlib.metadata.version("moooney")
        except importlib.metadata.PackageNotFoundError:
            version = "dev"
        typer.echo(version)
        raise typer.Exit()


@app.callback(help=N_("Pipeline local de finanzas personales."))
def _comun(
    moneda: str = typer.Option(None, "--moneda", metavar=N_("CÓDIGO"), help=N_("Con varias monedas, las cuentas de esa (USD). Sin ella, las de siempre.")),
    version: bool = typer.Option(False, "--version", callback=_muestra_version, is_eager=True, help=N_("Muestra la versión de moooney y sale.")),
) -> None:
    global _moneda
    _moneda = moneda and moneda.upper()


def _importe(valor: float, decimales: int | None = None, signo: str = "+") -> str:
    """Las tablas en castellano llevan «+1,234.50 €»; en otro idioma, como lo escriba él."""
    decimales = actual().decimales if decimales is None else decimales
    if idioma.actual() == idioma.CASTELLANO:
        return f"{valor:{signo},.{decimales}f} {actual().simbolo}"
    return (signo if valor >= 0 else "") + _eur(valor, decimales)


def _pct(valor: float, decimales: int = 0) -> str:
    return f"{valor:.{decimales}f} %" if idioma.actual() == idioma.CASTELLANO else idioma.por_ciento(valor, decimales)


def _solo_para_ti(settings: Settings) -> None:
    """La base y las copias, solo para el usuario que ejecuta moooney; lo nuevo ya lo hace `umask`. En Windows no cambia nada."""
    for s in espacios.todos(settings).values():
        db = s.paths.db_path
        for path, modo in ((db, 0o600), (db.with_name(db.name + "-wal"), 0o600), (db.with_name(db.name + "-shm"), 0o600),
                           (s.paths.backups_dir, 0o700), (s.paths.clean_dir, 0o700)):
            with contextlib.suppress(OSError):  # no existe, o es de otro usuario o de un disco sin permisos
                path.chmod(modo)


def _settings(config: Path | None) -> Settings:
    os.umask(0o077)  # aquí, y no al arrancar: la web pública que genera `snapshot` sí tiene que poder leerse
    try:
        settings = load_settings(config)
    except FileNotFoundError as e:
        console.print(f"[red]{e}[/red]")
        raise typer.Exit(code=1) from None
    # Claves: variable de entorno > data/.env (guardado desde la web) > ./.env
    envfile.load_env_files(settings.paths.db_path.parent)
    _solo_para_ti(settings)
    if _moneda:
        abiertas = espacios.todos(settings)
        if (clave := espacios.busca(settings, _moneda)) is None:
            console.print(f"[red]{_('No hay cuentas en {moneda}. Hay: {monedas}', moneda=_moneda, monedas=', '.join(map(espacios.codigo, abiertas.values())))}[/red]")
            raise typer.Exit(code=1)
        settings = abiertas[clave]
    return settings


def _explica_csv(contenido: bytes) -> None:
    """Solo las posiciones y sus funciones; ni los nombres de las columnas ni las celdas del extracto."""
    try:
        formato, filas = lee_tabla(contenido)
        if formato != "CSV":
            return
        perfil, dudas = propone(filas)
    except ParseError:
        return  # si tampoco hay una propuesta útil, se conserva el error de lectura
    if not perfil.columnas:
        return
    console.print(_("Columnas detectadas:"))
    for rol, i in sorted(perfil.columnas.items(), key=lambda par: par[1]):
        console.print(f"{i + 1}: {_(COLUMNAS[rol])}")
    pendiente = f" ({_('por confirmar')})"
    if "fecha" in perfil.columnas:
        orden = _("Orden de las fechas: {orden}", orden=_(ORDENES[perfil.fecha]))
        if "fecha" in dudas:
            orden += pendiente
        console.print(orden)
    if perfil.columnas.keys() & {"importe", "cargo", "abono", "saldo", "comision"}:
        decimal = _("Separador decimal: {separador}", separador=perfil.decimal)
        if "decimal" in dudas:
            decimal += pendiente
        console.print(decimal)


@app.command(help=N_("Comprueba si moooney entiende un extracto. No muestra conceptos ni importes."))
def inspect(
    ruta: Path = typer.Argument(..., metavar=N_("ruta"), help=N_("Extracto a comprobar.")),
    config: Path = CONFIG_OPTION,
) -> None:
    settings = _settings(config)
    try:
        conn = repo.connect(settings.paths.db_path) if settings.paths.db_path.exists() else None  # los bancos aprendidos
        result = leer_extracto(ruta, settings.profiles, conn)
    except ParseError as e:
        console.print(f"[red]{_('No se ha podido interpretar {fichero}: {motivo}', fichero=ruta.name, motivo=e)}[/red]")
        if isinstance(e, HeaderError) and ruta.suffix.lower() == ".csv":
            _explica_csv(ruta.read_bytes())
        raise typer.Exit(code=1) from None

    movs = result.movs
    console.print(f"[bold]{_('Banco:')}[/bold] {result.bank}")
    console.print(f"[bold]{_('Hoja:')}[/bold] {result.sheet_name}")
    console.print(f"[bold]{_('Fila de cabecera:')}[/bold] {result.header_row}")
    console.print(f"[bold]{_('Cuenta:')}[/bold] {_('IBAN detectado') if result.account_found else _('etiqueta fija')}")

    table = Table(title=_("Mapeo de columnas"))
    table.add_column(_("Columna destino"))
    table.add_column(_("Cabecera original"))
    for target, original in result.mapping.items():
        table.add_row(target, original)
    for original in result.unmapped:
        table.add_row("[dim]—[/dim]", f"[dim]{original}[/dim]")
    console.print(table)

    console.print(f"[bold]{_('Filas de datos:')}[/bold] {len(movs)}")
    if movs:
        console.print(f"[bold]{_('Fecha mínima:')}[/bold] {min(m['date'] for m in movs)}")
        console.print(f"[bold]{_('Fecha máxima:')}[/bold] {max(m['date'] for m in movs)}")
        n_pos = sum(m["amount"] > 0 for m in movs)
        n_neg = sum(m["amount"] < 0 for m in movs)
        console.print(f"[bold]{_('Suma de control:')}[/bold] {_('{n_pos} importes positivos, {n_neg} negativos', n_pos=n_pos, n_neg=n_neg)}")


@app.command(help=N_("Importa los Excel nuevos a data/clean y a SQLite. Idempotente."))
def ingest(
    dir: Path = typer.Option(None, "--dir", help=N_("Directorio con ficheros Excel.")),
    config: Path = CONFIG_OPTION,
) -> None:
    settings = _settings(config)
    directory = dir or settings.paths.excel_dir
    conn = repo.connect(settings.paths.db_path)
    try:
        outcomes = ingest_directory(directory, conn, settings)
    finally:
        conn.close()

    table = Table(title=_("Ingesta"))
    table.add_column(_("Fichero"))
    table.add_column(_("Filas totales"), justify="right")
    table.add_column(_("Filas nuevas"), justify="right")
    table.add_column(_("Rango de fechas"))
    for o in outcomes:
        if o.error:
            table.add_row(o.filename, "[red]—[/red]", f"[red]{_('no se pudo leer')}[/red]", f"[red]{o.error}[/red]")
        elif o.skipped:
            table.add_row(o.filename, "[dim]—[/dim]", f"[dim]{_('0 (repetido)')}[/dim]", "[dim]—[/dim]")
        else:
            rng = f"{o.date_min} … {o.date_max}" if o.date_min else "—"
            sueltas = f" [yellow]{_('(+{n} sin fecha o importe, no cargadas)', n=o.rows_incomplete)}[/yellow]" if o.rows_incomplete else ""
            table.add_row(o.filename, f"{o.rows_total}{sueltas}", str(o.rows_new), rng)
    console.print(table)


@app.command("totp-secret", help=N_("Genera un secreto para el segundo factor: ponlo en MOOONEY_TOTP_SECRET y añádelo a tu app."))
def totp_secret() -> None:
    from moooney.web.auth import new_totp_secret

    s = new_totp_secret()
    console.print(f"MOOONEY_TOTP_SECRET={s}")
    enlace = f"otpauth://totp/moooney?secret={s}&issuer=moooney"
    console.print(_("En la app (Aegis, Google Authenticator…): {enlace}", enlace=enlace))


@app.command(help=N_(
    "Empezar de cero: borra movimientos, importaciones y los Excel de la carpeta de entrada.\n\n"
    "Conserva la memoria de comercios, los presupuestos y la configuración. No se puede deshacer."
))
def reset(
    yes: bool = typer.Option(False, "--yes", help=N_("Borrar de verdad; sin esto solo cuenta.")),
    config: Path = CONFIG_OPTION,
) -> None:
    from moooney.ingest.reset import reset_data, summary

    settings = _settings(config)
    conn = repo.connect(settings.paths.db_path)
    try:
        if not yes:
            s = summary(conn, settings)
            console.print(_("Se borrarían {movimientos} movimientos de {importaciones} importaciones y {excel} Excel de la carpeta de entrada. "
                            "Con --yes se borran.", movimientos=s["movimientos"], importaciones=s["importaciones"], excel=s["excel"]))
            return
        from moooney.db.lock import pipeline_lock

        with pipeline_lock(settings.cerrojo):
            r = reset_data(conn, settings)
        console.print(_("Borrados {movimientos} movimientos, {importaciones} importaciones, {excel} Excel, {csv} CSV limpios y {informes} informes. "
                        "La memoria de comercios se conserva.", movimientos=r.movimientos, importaciones=r.importaciones, excel=r.excel,
                        csv=r.csv, informes=r.informes))
    finally:
        conn.close()


@app.command(help=N_(
    "Copia de seguridad de la base: memoria de comercios, correcciones, presupuestos y movimientos.\n\n"
    "Sin opciones hace una copia ahora. La vigilancia (`watch`) ya hace una al día y *Empezar de\n"
    "cero* otra antes de borrar. Se guardan las 14 diarias más recientes en\n"
    "`paths.backups_dir`; las que se piden a mano no se borran solas."
))
def backup(
    list_: bool = typer.Option(False, "--list", help=N_("Lista las copias guardadas.")),
    restore: Path | None = typer.Option(None, "--restore", help=N_("Vuelve a esta copia (antes guarda la actual).")),
    decrypt: Path | None = typer.Option(None, "--decrypt", help=N_("Descifra una copia .enc (MOOONEY_BACKUP_KEY).")),
    config: Path = CONFIG_OPTION,
) -> None:
    from moooney.db.backup import list_backups, make_backup, restore_backup

    settings = _settings(config)
    db, dest = settings.paths.db_path, settings.paths.backups_dir
    if decrypt is not None:
        from moooney.db.backup import decrypt_backup

        out = dest / decrypt.name.removesuffix(".enc")
        decrypt_backup(decrypt, out, os.environ.get("MOOONEY_BACKUP_KEY", ""))
        console.print(_("Descifrada en {fichero}. Para volver a ella: moooney backup --restore {copia}", fichero=out, copia=out.name))
        return
    if list_:
        copias = list_backups(dest)
        if not copias:
            console.print(_("No hay copias en {carpeta}.", carpeta=dest))
        for b in copias:
            motivo = f" ({b.reason})" if b.reason else ""
            dia = f"{b.created:%d/%m/%Y}" if idioma.actual() == idioma.CASTELLANO else idioma.dia_y_mes(b.created.isoformat(), True)
            console.print(f"{b.path.name}  {dia} {b.created:%H:%M}  {f"{b.size / 1e6:.1f}".replace(".", idioma.decimal())} MB{motivo}")
        return
    if restore is not None:
        fichero = restore if restore.exists() else dest / restore
        from moooney.db.lock import pipeline_lock

        try:
            with pipeline_lock(settings.cerrojo):  # espera a que acaben la web y la vigilancia
                previa = restore_backup(fichero, db, dest)
        except (FileNotFoundError, ValueError) as e:
            console.print(f"[red]{_('No se ha restaurado nada: {motivo}', motivo=e)}[/red]")
            raise typer.Exit(1) from None
        console.print(_("Restaurada {fichero}. La base que había se ha guardado en {previa}. Reinicia la web si está abierta.",
                        fichero=fichero.name, previa=previa.name))
        return
    if not db.exists():
        console.print(_("No hay base en {fichero}: nada que copiar.", fichero=db))
        raise typer.Exit(1)
    console.print(_("Copia guardada en {fichero}", fichero=make_backup(db, dest, reason="manual")))


@app.command(help=N_(
    "Extractos solapados: copias de un mismo movimiento y movimientos perdidos (cargas < 1.5.1).\n\n"
    "Sin --apply solo cuenta las copias. Con --apply las quita, relee los Excel de la carpeta\n"
    "para recuperar lo que faltase; después conviene `moooney categorize`."
))
def dedupe(
    apply: bool = typer.Option(False, "--apply", help=N_("Borrar de verdad; sin esto solo cuenta.")),
    config: Path = CONFIG_OPTION,
) -> None:
    from moooney.ingest.load import (
        find_overlap_duplicates,
        recover_missing,
        remove_overlap_duplicates,
    )

    settings = _settings(config)
    conn = repo.connect(settings.paths.db_path)
    try:
        ids = find_overlap_duplicates(conn)
        if not apply:
            console.print(_("{n} movimientos repetidos entre extractos. Con --apply se quitan y se recuperan los que falten "
                            "releyendo los Excel.", n=len(ids)))
            return
        console.print(ngettext("Quitado {n} movimiento repetido.", "Quitados {n} movimientos repetidos.", remove_overlap_duplicates(conn, ids)))
        console.print(ngettext("Recuperado {n} movimiento que faltaba.", "Recuperados {n} movimientos que faltaban.", recover_missing(conn, settings)))
        backfill_clean_keys(conn)
        repo.mark_card_settlements(conn)
    finally:
        conn.close()


@app.command(help=N_("Estado de la base de datos. Solo agregados."))
def status(
    config: Path = CONFIG_OPTION,
    como_json: bool = typer.Option(False, "--json", help=N_("Escribe los agregados en JSON, sin la tabla.")),
) -> None:
    settings = _settings(config)
    conn = repo.connect(settings.paths.db_path)
    try:
        st = repo.get_status(conn)
    finally:
        conn.close()

    if como_json:
        typer.echo(json.dumps(st))
        return

    table = Table(title="moooney status")
    table.add_column(_("Métrica"))
    table.add_column(_("Valor"), justify="right")
    rng = (
        f"{st['date_min']} … {st['date_max']}"
        if st["date_min"]
        else _("sin datos")
    )
    table.add_row(_("Transacciones"), f"{st['transactions']:,}")
    table.add_row(_("Rango de fechas"), rng)
    table.add_row(_("Sin categoría"), f"{st['uncategorized']:,}")
    table.add_row(_("Imports"), str(st["imports"]))
    table.add_row(_("Último import"), st["last_import_at"] or "—")
    if len(abiertas := espacios.todos(settings)) > 1:
        table.add_row(_("Moneda"), espacios.codigo(settings))
        table.add_row(_("Otras (--moneda)"), ", ".join(c for s in abiertas.values() if (c := espacios.codigo(s)) != espacios.codigo(settings)))
    console.print(table)


@app.command(help=N_("Claves de comercio normalizadas: transacciones e importe total por clave."))
def merchants(
    limit: int = typer.Option(60, "--limit", help=N_("Máximo de claves a mostrar.")),
    config: Path = CONFIG_OPTION,
) -> None:
    settings = _settings(config)
    conn = repo.connect(settings.paths.db_path)
    try:
        updated = backfill_clean_keys(conn)
        stats = key_stats(conn)
    finally:
        conn.close()

    if updated:
        console.print(f"[dim]{_('concept_clean calculado para {n} filas', n=updated)}[/dim]")
    table = Table(title=_("Claves de comercio ({n} distintas)", n=len(stats)))
    table.add_column(_("Clave"))
    table.add_column(_("Tx"), justify="right")
    table.add_column(_("Importe total"), justify="right")
    table.add_column(_("Categoría"))
    for row in stats[:limit]:
        cat = nombre_categoria(row["category"]) or f"[yellow]{_('sin categorizar')}[/yellow]"
        table.add_row(row["key"], str(row["n"]), _importe(row["total"]), cat)
    console.print(table)


@app.command(help=N_(
    "Categoriza las claves nuevas en cascada: reglas -> embeddings -> modelo.\n\n"
    "Es el mismo trabajo que la web y la vigilancia (`service.job_categorize`); aquí solo se añade el ensayo\n"
    "sin escribir (`--dry-run`)."
))
def categorize(
    limit: int = typer.Option(0, "--limit", help=N_("Máximo de claves nuevas a procesar (0 = todas).")),
    dry_run: bool = typer.Option(False, "--dry-run", help=N_("No escribe en la DB ni llama a modelos.")),
    no_llm: bool = typer.Option(False, "--no-llm", help=N_("Solo reglas y embeddings; sin modelo.")),
    refresh: bool = typer.Option(
        False, "--refresh-rules", help=N_("Reaplica rules.yaml a claves ya categorizadas (no user).")
    ),
    enrich: bool = typer.Option(
        False, "--enrich", help=N_("Tras la cascada, enriquece por web lo que quede dudoso (fase 2.5).")
    ),
    rebuild: bool = typer.Option(
        False, "--rebuild-keys",
        help=N_("Recalcula todas las claves de comercio (tras cambiar la normalización), migrando la memoria."),
    ),
    retry_dudosas: bool = typer.Option(
        False, "--retry-dudosas",
        help=N_("Vuelve a preguntar al decider por las dudosas con tipo de operación y resumen web."),
    ),
    second_opinion: bool = typer.Option(
        False, "--second-opinion",
        help=N_("Segunda opinión del modelo de texto, por lotes, sobre las dudosas que sigan siéndolo."),
    ),
    fill_subs: bool = typer.Option(
        False, "--fill-subcategories",
        help=N_("Pregunta al decider la subcategoría de los comercios ya categorizados que no la tienen."),
    ),
    config: Path = CONFIG_OPTION,
) -> None:
    settings = _settings(config)
    paths = _paths(config, settings)
    try:
        taxonomy = load_taxonomy(paths.categories)
        load_rules(paths.rules, taxonomy)
    except (FileNotFoundError, ValueError) as e:
        console.print(f"[red]{e}[/red]")
        raise typer.Exit(code=1) from None
    if dry_run:
        conn = repo.connect(settings.paths.db_path)
        try:
            jobs = pending_jobs(conn)[: limit or None]
            rules = load_rules(paths.rules, taxonomy, pais.guardado(conn))
            n_rules, restantes = apply_rules(conn, jobs, rules, dry_run=True)
        finally:
            conn.close()
        console.print(_("[bold]{n}[/bold] claves pendientes; reglas: [green]{n_reglas}[/green], {resto} irían a embeddings y decider",
                        n=len(jobs), n_reglas=n_rules, resto=len(restantes)))
        console.print(f"[dim]{_('dry-run: no se ha escrito nada')}[/dim]")
        return
    service.job_categorize(settings, paths, console.print, no_llm=no_llm, refresh=refresh, rebuild=rebuild,
                           retry=retry_dudosas, second_opinion=second_opinion, fill_subs=fill_subs,
                           limit=limit or None)
    if enrich:
        enr = service.enrichment_settings_or_none(paths)
        if enr is None or not enr.enabled:
            console.print(_("[yellow]enriquecimiento desactivado[/yellow]; usa 'moooney enrich --dry-run' para ver qué saldría"))
        elif not no_llm:
            service.job_enrich(settings, paths, console.print)
    conn = repo.connect(settings.paths.db_path)
    try:
        _print_categorizacion(conn)
    finally:
        conn.close()


def _print_enrich_summary(summary: EnrichSummary) -> None:
    table = Table(title=_("Enriquecimiento externo"))
    table.add_column(_("Métrica"))
    table.add_column(_("Valor"), justify="right")
    table.add_row(_("Claves candidatas"), str(summary.candidates))
    table.add_row(_("Descartadas (sin consulta válida)"), str(summary.skipped_no_query))
    table.add_row(_("Consultadas"), str(summary.queried))
    for prov, n in sorted(summary.by_provider.items()):
        table.add_row(f"  {_('peticiones a {proveedor}', proveedor=prov)}", str(n))
    table.add_row(_("Con resultado"), str(summary.hits))
    table.add_row(_("Sin resultado"), str(summary.misses))
    table.add_row(_("Errores de proveedor/modelo"), str(summary.errors))
    table.add_row(_("Mejoraron la confianza"), f"[green]{summary.improved}[/green]")
    table.add_row(_("Cambiaron de categoría"), str(summary.changed_category))
    table.add_row(_("Siguen dudosas (para review)"), str(len(summary.still_low)))
    console.print(table)


@app.command(help=N_("Busca en Nominatim/buscadores qué es un comercio dudoso y repregunta al modelo."))
def enrich(
    dry_run: bool = typer.Option(
        False, "--dry-run", help=N_("Lista las consultas que se enviarían, sin enviar nada.")
    ),
    limit: int = typer.Option(0, "--limit", help=N_("Máximo de consultas en esta ejecución (0 = config).")),
    force: bool = typer.Option(False, "--force", help=N_("Reconsulta claves ya en caché.")),
    key: str = typer.Option(None, "--key", help=N_("Solo esta clave de comercio.")),
    out: Path = typer.Option(
        None, "--out", help=N_("Con --dry-run, escribe la lista a este fichero en vez de a pantalla.")
    ),
    config: Path = CONFIG_OPTION,
) -> None:
    settings = _settings(config)
    try:
        taxonomy = load_taxonomy(_paths(config, settings).categories)
        enr = load_enrichment_settings(_paths(config, settings).enrichment)
    except (FileNotFoundError, ValueError) as e:
        console.print(f"[red]{e}[/red]")
        raise typer.Exit(code=1) from None

    conn = repo.connect(settings.paths.db_path, check_same_thread=False)
    recorder: CallRecorder | None = None
    try:
        candidates = select_candidates(conn, enr, force=force, only_key=key)
        con_consulta = [c for c in candidates if c.query]
        tope = min(enr.max_queries_per_run, limit or enr.max_queries_per_run)

        if dry_run:
            lines = [
                "# moooney enrich --dry-run · " + _("{n} candidatas, {con_consulta} con consulta, tope {tope} por ejecución",
                                                    n=len(candidates), con_consulta=len(con_consulta), tope=tope),
                "# " + _("proveedores en orden: {proveedores}", proveedores=", ".join(enr.providers)),
                "# " + _("formato: clave | categoría actual (conf) | consulta | URL de ejemplo (Nominatim)"),
            ]
            for c in con_consulta[:tope]:
                lines.append(
                    f"{c.key} | {nombre_categoria(c.category)} ({c.confidence:.2f}) | {c.query} | "
                    f"{nominatim_url(c.query, enr.nominatim_country_codes)}"
                )
            descartadas = [c.key for c in candidates if not c.query]
            if descartadas:
                lines.append(
                    "# " + _("descartadas sin consulta ({n}): {claves}", n=len(descartadas), claves=", ".join(descartadas))
                )
            if out is not None:
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text("\n".join(lines) + "\n", encoding="utf-8")
                console.print(
                    _("[bold]{n}[/bold] consultas listadas en {fichero} ({candidatas} candidatas, {descartadas} descartadas). Nada enviado.",
                      n=len(con_consulta[:tope]), fichero=out, candidatas=len(candidates), descartadas=len(descartadas))
                )
            else:
                for line in lines:
                    console.print(line, markup=False, highlight=False)
                console.print(f"[dim]{_('dry-run: nada enviado')}[/dim]")
            return

        if not enr.enabled:
            console.print(
                _("[red]El enriquecimiento está desactivado.[/red] Revisa primero "
                  "'moooney enrich --dry-run' y, si estás de acuerdo con lo que saldría, pon "
                  "'enabled: true' en config/enrichment.yaml.")
            )
            raise typer.Exit(code=1)
        if offline_enabled():
            console.print(f"[red]{_('MOOONEY_OFFLINE=1: enrich necesita red')}[/red]")
            raise typer.Exit(code=1)
        try:
            llm = load_llm_settings(_paths(config, settings).llm)
        except FileNotFoundError as e:
            console.print(f"[red]{e}[/red]")
            raise typer.Exit(code=1) from None
        if not llm.listo:
            console.print(f"[red]{_('no hay modelo: ponlo en Ajustes')}[/red]")
            raise typer.Exit(code=1)
        recorder = CallRecorder(conn)
        with LLMClient(llm, recorder=recorder) as cliente:
            _print_enrich_summary(run_enrichment(
                conn, enr, build_providers(enr), build_decider(llm, cliente), taxonomy, build_questions(taxonomy),
                candidates=candidates, limit=limit or None,
            ))
            pausa(console.print, cliente.parado)
    finally:
        if recorder is not None:
            recorder.flush()
        conn.close()


def _print_categorizacion(conn) -> None:
    """Resumen por source y por categoría, solo agregados."""
    src_table = Table(title=_("Categorización por source"))
    src_table.add_column(_("Source"))
    src_table.add_column(_("Claves"), justify="right")
    src_table.add_column(_("Transacciones"), justify="right")
    for row in conn.execute(
        """
        SELECT m.source AS s, COUNT(DISTINCT m.key) AS claves,
               COUNT(t.concept_clean) AS tx
        FROM merchants m
        LEFT JOIN transactions t ON t.concept_clean = m.key
        GROUP BY m.source ORDER BY tx DESC
        """
    ):
        src_table.add_row(row["s"], str(row["claves"]), f"{row['tx']:,}")
    console.print(src_table)

    cat_table = Table(title=_("Transacciones por categoría"))
    cat_table.add_column(_("Categoría"))
    cat_table.add_column(_("Tx"), justify="right")
    cat_table.add_column(_("Gasto"), justify="right")
    total_tx = 0
    total_gasto = 0.0
    gasto_otros = 0.0
    for row in conn.execute(
        """
        SELECT category AS c, COUNT(*) AS n,
               SUM(CASE WHEN amount < 0 THEN -amount ELSE 0 END) AS gasto
        FROM transactions GROUP BY category ORDER BY n DESC
        """
    ):
        gasto = row["gasto"] or 0.0
        total_tx += row["n"]
        total_gasto += gasto
        if row["c"] == "Otros":
            gasto_otros = gasto
        cat_table.add_row(nombre_categoria(row["c"]) or _("(sin categorizar)"), f"{row['n']:,}", _importe(gasto, 0, signo=""))
    console.print(cat_table)

    sin_cat = conn.execute(
        "SELECT COUNT(*) AS n FROM transactions WHERE category IS NULL"
    ).fetchone()["n"]
    pct_cat = 100.0 * (total_tx - sin_cat) / total_tx if total_tx else 0.0
    pct_otros = 100.0 * gasto_otros / total_gasto if total_gasto else 0.0
    console.print(
        _("categorizadas: [bold]{categorizadas}[/bold] de las transacciones · gasto en Otros: [bold]{otros}[/bold]",
          categorizadas=_pct(pct_cat, 1), otros=_pct(pct_otros, 1))
    )


@app.command(help=N_("Revisa claves con confianza baja o en Otros y las corrige a mano."))
def review(
    threshold: float = typer.Option(0.7, "--threshold", help=N_("Confianza por debajo de la cual revisar.")),
    config: Path = CONFIG_OPTION,
) -> None:
    settings = _settings(config)
    try:
        taxonomy = load_taxonomy(_paths(config, settings).categories)
    except (FileNotFoundError, ValueError) as e:
        console.print(f"[red]{e}[/red]")
        raise typer.Exit(code=1) from None

    conn = repo.connect(settings.paths.db_path)
    try:
        backfill_clean_keys(conn)
        pendientes = conn.execute(
            """
            SELECT m.key, m.category, m.flow_type, m.source, m.confidence,
                   COUNT(t.concept_clean) AS n, COALESCE(SUM(t.amount), 0) AS total
            FROM merchants m LEFT JOIN transactions t ON t.concept_clean = m.key
            WHERE m.confidence < ? OR m.category = 'Otros'
            GROUP BY m.key
            ORDER BY ABS(COALESCE(SUM(t.amount), 0)) DESC
            """,
            (threshold,),
        ).fetchall()
        if not pendientes:
            console.print(_("[green]Nada que revisar:[/green] todas las claves superan el umbral."))
            return

        table = Table(title=_("Claves para revisar (umbral {umbral})", umbral=threshold))
        table.add_column("#", justify="right")
        table.add_column(_("Clave"))
        table.add_column(_("Tx"), justify="right")
        table.add_column(_("Total"), justify="right")
        table.add_column(_("Categoría actual"))
        table.add_column(_("Conf."))
        table.add_column(_("Source"))
        for i, row in enumerate(pendientes, start=1):
            table.add_row(
                str(i),
                row["key"][:40],
                str(row["n"]),
                _importe(row["total"], 0),
                nombre_categoria(row["category"]) or "—",
                f"{row['confidence']:.2f}",
                row["source"],
            )
        console.print(table)

        categorias = taxonomy.category_names
        cat_menu = Table(box=None, pad_edge=False)
        cat_menu.add_column("#", justify="right")
        cat_menu.add_column(_("Categoría"))
        cat_menu.add_column(_("flow_type por defecto"))
        for i, nombre in enumerate(categorias, start=1):
            cat_menu.add_row(str(i), nombre_categoria(nombre), taxonomy.default_flow_type(nombre))

        while True:
            opcion = console.input(f"\n[cyan]{_('nº de clave a corregir (q para salir):')}[/cyan] ").strip()
            if opcion.lower() in {"q", "quit", "salir", ""}:
                break
            if not opcion.isdigit() or not 1 <= int(opcion) <= len(pendientes):
                console.print(f"[red]{_('opción fuera de rango')}[/red]")
                continue
            fila = pendientes[int(opcion) - 1]
            console.print(f"[bold]{fila['key']}[/bold]  {_('(ahora: {categoría} · {flujo})', categoría=nombre_categoria(fila['category']), flujo=fila['flow_type'])}")
            console.print(cat_menu)
            eleccion = console.input(f"[cyan]{_('nº de categoría:')}[/cyan] ").strip()
            if not eleccion.isdigit() or not 1 <= int(eleccion) <= len(categorias):
                console.print(f"[red]{_('opción fuera de rango, no se cambia nada')}[/red]")
                continue
            categoria = categorias[int(eleccion) - 1]
            flujo = console.input(
                f"[cyan]flow_type ({', '.join(taxonomy.flow_type_names)} "
                f"[Enter = {taxonomy.default_flow_type(categoria)}]):[/cyan] "
            ).strip()
            if flujo not in taxonomy.flow_types:
                flujo = taxonomy.default_flow_type(categoria)
            service.set_merchant_category(conn, taxonomy, fila["key"], categoria, flujo)
            console.print(
                f"[green]{_('guardado')}[/green] {fila['key']} -> {nombre_categoria(categoria)} ({flujo}) · source=user"
            )
    finally:
        conn.close()


@app.command(name="eval-modelo", help=N_("Mide al decider contra claves etiquetadas a mano. No escribe en merchants."))
def eval_modelo(
    etiquetas: Path = typer.Option(
        None,
        "--labels",
        help=N_("CSV con columnas key,category,flow_type (por defecto, data/eval/merchants_labeled.csv)."),
    ),
    config: Path = CONFIG_OPTION,
) -> None:
    settings = _settings(config)
    etiquetas = etiquetas or raiz() / "data/eval/merchants_labeled.csv"
    try:
        taxonomy = load_taxonomy(_paths(config, settings).categories)
        llm = load_llm_settings(_paths(config, settings).llm)
    except (FileNotFoundError, ValueError) as e:
        console.print(f"[red]{e}[/red]")
        raise typer.Exit(code=1) from None
    if offline_enabled():
        console.print(f"[red]{_('MOOONEY_OFFLINE=1: eval-modelo necesita llamar al modelo')}[/red]")
        raise typer.Exit(code=1)
    if not llm.listo:
        console.print(f"[red]{_('no hay modelo: ponlo en Ajustes')}[/red]")
        raise typer.Exit(code=1)

    try:
        labels = load_labels(etiquetas)
    except (FileNotFoundError, ValueError) as e:
        console.print(f"[red]{e}[/red]")
        raise typer.Exit(code=1) from None
    console.print(_("[bold]{n}[/bold] claves etiquetadas en {fichero}", n=len(labels), fichero=etiquetas))

    conn = repo.connect(settings.paths.db_path, check_same_thread=False)
    recorder = CallRecorder(conn)
    try:
        cliente = LLMClient(llm, recorder=recorder)
        decider = build_decider(llm, cliente)
        questions = build_questions(taxonomy)
        report = evaluate(
            conn, labels, decider, taxonomy, questions, max_workers=llm.a_la_vez
        )
    finally:
        recorder.flush()
        conn.close()

    for motivo in cliente.parado.values():
        console.print(_("[red]Se ha dejado de preguntar al modelo: {motivo}.[/red] La medida está incompleta.", motivo=_(motivo)))
    table = Table(title=_("Calibración del decider"))
    table.add_column(_("Confianza"))
    table.add_column(_("Aciertos"), justify="right")
    table.add_column(_("Total"), justify="right")
    table.add_column(_("Precisión"), justify="right")
    for nombre, *_tramo in CALIBRATION_BINS:
        ok, n = report.cat_bins[nombre]
        tabla = f"{ok / n:.0%}" if n else "—"
        table.add_row(nombre, str(ok), str(n), tabla)
    console.print(table)

    if report.misses:
        mt = Table(title=_("Fallos de categoría"))
        mt.add_column(_("Clave"))
        mt.add_column(_("Esperada"))
        mt.add_column(_("Dicha"))
        mt.add_column(_("Conf."), justify="right")
        for clave, esperada, dicha, conf in report.misses:
            mt.add_row(clave[:40], nombre_categoria(esperada), nombre_categoria(dicha), f"{conf:.2f}")
        console.print(mt)

    if report.flow_misses:
        ft = Table(title=_("Fallos de flow_type"))
        ft.add_column(_("Clave"))
        ft.add_column(_("Esperado"))
        ft.add_column(_("Dicho"))
        for clave, esperado, dicho in report.flow_misses:
            ft.add_row(clave[:40], esperado, dicho)
        console.print(ft)

    for clave in report.missing:
        console.print(f"[yellow]{_('clave no encontrada en la DB:')}[/yellow] {clave}")
    if report.errors:
        console.print(f"[yellow]{_('{n} llamadas fallidas (no cuentan)', n=report.errors)}[/yellow]")

    cat_ok = report.category_accuracy() > 0.85
    flow_ok = report.flow_accuracy() > 0.95
    bien, mal = "[green]OK[/green]", f"[red]{_('FALLO')}[/red]"
    console.print(
        f"{_('categoría:')} [bold]{report.category_accuracy():.1%}[/bold] (>{_pct(85)} {bien if cat_ok else mal}) · "
        f"flow_type: [bold]{report.flow_accuracy():.1%}[/bold] (>{_pct(95)} {bien if flow_ok else mal}) · "
        f"{_('evaluadas:')} {report.evaluated}/{report.total}"
    )
    if not (cat_ok and flow_ok):
        raise typer.Exit(code=1)


# ---------- fase 3: analítica ----------


def _delta(v: float | None) -> str:
    if v is None:
        return "—"
    color = "red" if v > 0 else "green"
    return f"[{color}]{'+' if v > 0 else ''}{_eur(v)}[/{color}]"


def _paths(config: Path | None, settings: Settings):
    """Rutas de config junto a settings.yaml, como en la web (respeta --config)."""
    return service.Paths(config.parent if config else config_dir(), settings)


@app.command(help=N_("Métricas del mes: ingresos, gastos, ahorro, fijo/variable y gasto por categoría."))
def metrics(
    month: str = typer.Option(None, "--month", help=N_("Mes YYYY-MM (por defecto, el del último movimiento).")),
    months: int = typer.Option(6, "--months", help=N_("Meses de serie a mostrar.")),
    config: Path = CONFIG_OPTION,
) -> None:
    settings = _settings(config)
    conn = repo.connect(settings.paths.db_path)
    try:
        service.refresh_recurring(conn)
        try:
            report = build_report(conn, month, n_months=months)
        except ValueError as e:
            console.print(f"[red]{e}[/red]")
            raise typer.Exit(code=1) from None
    finally:
        conn.close()

    s = report.summary
    aviso = "" if s.full_month else f" [dim]{_('(mes incompleto)')}[/dim]"
    console.print(f"[bold]{_('Mes {mes}', mes=report.month)}[/bold]{aviso} · {_('datos hasta {día}', día=report.as_of)}")
    t = Table(title=_("Resumen del mes"))
    t.add_column(_("Métrica"))
    t.add_column(_("Valor"), justify="right")
    t.add_row(_("Ingresos"), _eur(s.income, 2))
    t.add_row(_("Gastos"), _eur(s.expenses, 2))
    t.add_row("  " + _("fijos (recurrentes)"), _eur(s.fixed_expenses, 2))
    t.add_row("  " + _("variables"), _eur(s.variable_expenses, 2))
    t.add_row(_("Ahorro neto (ingresos - gastos)"), _eur(s.net, 2))
    t.add_row(_("Tasa de ahorro"), "—" if s.savings_rate is None else f"{s.savings_rate:.0%}")
    t.add_row(_("Aportado a inversión"), _eur(s.investment, 2))
    t.add_row(_("Movimientos"), str(s.n_tx))
    console.print(t)

    serie = Table(title=_("Últimos {n} meses", n=len(report.series)))
    for i, col in enumerate((_("Mes"), _("Ingresos"), _("Gastos"), _("Fijos"), _("Ahorro"), _("Tasa"), _("Inversión"))):
        serie.add_column(col, justify="right" if i else "left")
    for m in report.series:
        serie.add_row(
            m.month + ("" if m.full_month else "*"), _eur(m.income, 2), _eur(m.expenses, 2),
            _eur(m.fixed_expenses, 2), _eur(m.net, 2),
            "—" if m.savings_rate is None else f"{m.savings_rate:.0%}", _eur(m.investment, 2),
        )
    console.print(serie)
    if any(not m.full_month for m in report.series):
        console.print(f"[dim]* {_('mes incompleto en los datos')}[/dim]")

    cat = Table(title=_("Gasto por categoría"))
    for i, col in enumerate((_("Categoría"), _("Importe"), "%", _("Fijo"), _("vs mes ant."), _("vs media"))):
        cat.add_column(col, justify="right" if i else "left")
    for c in report.categories:
        cat.add_row(nombre_categoria(c.category), _eur(c.amount), _pct(c.pct), _eur(c.fixed_amount),
                    _delta(c.delta_prev), _delta(c.delta_avg))
    console.print(cat)
    n_hist = max((c.n_prev_months for c in report.categories), default=0)
    console.print(f"[dim]{_('vs media: {n} meses completos anteriores', n=n_hist)}[/dim]")


@app.command(help=N_("Detecta cargos e ingresos recurrentes (periodo, importe, próxima fecha)."))
def recurring(
    all_items: bool = typer.Option(False, "--all", help=N_("Incluye recurrentes inactivos.")),
    config: Path = CONFIG_OPTION,
) -> None:
    settings = _settings(config)
    conn = repo.connect(settings.paths.db_path)
    try:
        n = service.refresh_recurring(conn)
        rows = load_recurring(conn, active_only=not all_items)
    finally:
        conn.close()
    t = Table(title=_("Recurrentes ({n} de {total} detectados)", n=len(rows), total=n))
    for col in (_("Clave"), _("Categoría"), _("Periodo"), _("Importe"), _("Fijo"), _("Último"), _("Próximo"), _("Activo")):
        t.add_column(col)
    for r in rows:
        t.add_row(
            r["key"][:36], nombre_categoria(r["category"]) or "—", _(r["period_label"]),
            _importe(r["amount_avg"]), _("sí") if r["amount_cv"] <= 0.15 else _("varía"),
            r["last_seen"], r["next_expected"], _("sí") if r["active"] else _("no"),
        )
    console.print(t)


budget_app = typer.Typer(help=N_("Presupuestos mensuales por categoría."))
app.add_typer(budget_app, name="budget")


@budget_app.command("init", help=N_("Propone límites por categoría (mediana del histórico menos un recorte) y los guarda."))
def budget_init(
    months: int = typer.Option(6, "--months", help=N_("Meses completos de histórico para la mediana.")),
    cut: float = typer.Option(0.10, "--cut", help=N_("Recorte objetivo en categorías variables (0.10 = 10 %).")),
    force: bool = typer.Option(False, "--force", help=N_("Sobrescribe config/budgets.yaml si existe.")),
    config: Path = CONFIG_OPTION,
) -> None:
    settings = _settings(config)
    path = _paths(config, settings).budgets
    if path.exists() and not force:
        console.print(f"[yellow]{_('{fichero} ya existe; usa --force para regenerarlo', fichero=path)}[/yellow]")
        raise typer.Exit(code=1)
    conn = repo.connect(settings.paths.db_path)
    try:
        proposal = service.propose_and_save_budgets(conn, _paths(config, settings), months=months, cut=cut)
    finally:
        conn.close()
    if not proposal:
        console.print(f"[red]{_('no hay meses completos suficientes para proponer presupuestos')}[/red]")
        raise typer.Exit(code=1)
    t = Table(title=_("Propuesta de presupuesto (mediana de {n} meses completos)", n=months))
    for i, col in enumerate((_("Categoría"), _("Mediana"), _("% fijo"), _("Recorte"), _("Límite"))):
        t.add_column(col, justify="right" if i else "left")
    for cat, v in proposal.items():
        t.add_row(nombre_categoria(cat), _eur(v["median"]), f"{v['fixed_share']:.0%}",
                  f"{v['cut_applied']:.0%}", f"[bold]{_eur(v['limit'])}[/bold]")
    console.print(t)
    console.print(_("guardado en {fichero}; ajústalo a mano o con [bold]moooney budget set[/bold]", fichero=path))


@budget_app.command("set", help=N_("Fija el límite de una categoría (para el mes actual y los siguientes)."))
def budget_set(
    categoria: str = typer.Argument(..., metavar=N_("categoria"), help=N_("Categoría tal como aparece en categories.yaml.")),
    importe: float = typer.Argument(..., metavar=N_("importe"), help=N_("Límite mensual; 0 lo quita.")),
    config: Path = CONFIG_OPTION,
) -> None:
    settings = _settings(config)
    try:
        taxonomy = load_taxonomy(_paths(config, settings).categories)
    except (FileNotFoundError, ValueError) as e:
        console.print(f"[red]{e}[/red]")
        raise typer.Exit(code=1) from None
    categoria = clave_categoria(categoria)
    if categoria not in taxonomy.categories:
        console.print(f"[red]{_('categoría desconocida: {categoría}', categoría=repr(categoria))}[/red]")
        raise typer.Exit(code=1)
    conn = repo.connect(settings.paths.db_path)
    try:
        service.set_budget(conn, _paths(config, settings), categoria, importe)
    except ValueError as e:
        console.print(f"[red]{e}[/red]")
        raise typer.Exit(code=1) from None
    finally:
        conn.close()
    if importe == 0:
        console.print(f"[green]{nombre_categoria(categoria)}: {_('sin presupuesto')}[/green]")
        return
    console.print(f"[green]{nombre_categoria(categoria)}: {_('{importe}/mes', importe=_importe(importe, 0, signo=''))}[/green]")


@budget_app.command("show", help=N_("Gastado frente a presupuesto, con proyección a fin de mes."))
def budget_show(
    month: str = typer.Option(None, "--month", help=N_("Mes YYYY-MM (por defecto, el actual).")),
    config: Path = CONFIG_OPTION,
) -> None:
    settings = _settings(config)
    limits_cfg = budgets_mod.load_budgets_config(_paths(config, settings).budgets)
    conn = repo.connect(settings.paths.db_path)
    try:
        as_of = periods.as_of_date(conn)
        if as_of is None:
            console.print(f"[red]{_('no hay transacciones')}[/red]")
            raise typer.Exit(code=1)
        month = month or periods.month_of(as_of)
        limits = budgets_mod.limits_for_month(conn, month, limits_cfg)
        if not limits:
            console.print(f"[yellow]{_('sin presupuestos: ejecuta `moooney budget init`')}[/yellow]")
            raise typer.Exit(code=1)
        rows = budgets_mod.budget_status(conn, month, limits, as_of=as_of)
    finally:
        conn.close()
    t = Table(title=_("Presupuesto {mes} (datos hasta {día})", mes=month, día=as_of))
    for i, col in enumerate((_("Categoría"), _("Límite"), _("Gastado"), "%", _("Restante"), _("Proyección"))):
        t.add_column(col, justify="right" if i else "left")
    for r in rows:
        color = {"crit": "red", "warn": "yellow"}.get(r.tone, "green")
        t.add_row(nombre_categoria(r.category), _eur(r.limit), _eur(r.spent), f"[{color}]{_pct(r.pct)}[/{color}]",
                  _eur(r.remaining), _eur(r.projected))
    console.print(t)


@app.command(help=N_("Detecta alertas (presupuesto, anomalías, duplicados, recurrentes, saldo, comisiones)."))
def alerts(
    ack: int = typer.Option(None, "--ack", help=N_("Marca como vista la alerta con este id.")),
    ack_all: bool = typer.Option(False, "--ack-all", help=N_("Marca todas como vistas.")),
    config: Path = CONFIG_OPTION,
) -> None:
    settings = _settings(config)
    conn = repo.connect(settings.paths.db_path)
    try:
        if ack is not None or ack_all:
            n = alerts_mod.acknowledge(conn, None if ack_all else ack)
            console.print(f"[green]{_('{n} alerta(s) marcadas como vistas', n=n)}[/green]")
            return
        as_of = periods.as_of_date(conn)
        if as_of is None:
            console.print(f"[red]{_('no hay transacciones')}[/red]")
            raise typer.Exit(code=1)
        detectadas, nuevas = service.refresh_alerts(conn, _paths(config, settings))
        pendientes = alerts_mod.pending_alerts(conn)
    finally:
        conn.close()
    console.print(_("{n} alertas detectadas, [bold]{nuevas}[/bold] nuevas, {pendientes} pendientes de ver (datos hasta {día})",
                    n=detectadas, nuevas=nuevas, pendientes=len(pendientes), día=as_of))
    if not pendientes:
        return
    t = Table(title=_("Alertas pendientes"))
    for col in ("id", _("Nivel"), _("Fecha"), _("Tipo"), _("Mensaje")):
        t.add_column(col)
    colores = {"critical": "red", "warning": "yellow", "info": "cyan"}
    for a in pendientes:
        c = colores.get(a["severity"], "white")
        t.add_row(str(a["id"]), f"[{c}]{a['severity']}[/{c}]", a["date"], a["type"], a["message"])
    console.print(t)
    console.print("[dim]moooney alerts --ack ID  ·  --ack-all[/dim]")


# ---------- fase 5: informe y vigilancia ----------


@app.command(help=N_("Informe mensual con consejos (Markdown en reports/YYYY-MM.md; en la web está siempre al día)."))
def report(
    month: str = typer.Option(None, "--month", help=N_("Mes YYYY-MM (por defecto, el del último movimiento).")),
    config: Path = CONFIG_OPTION,
) -> None:
    from moooney.report import advice
    settings = _settings(config)
    conn = repo.connect(settings.paths.db_path)
    try:
        service.refresh_recurring(conn)
        texto = advice.informe(conn, month)
        m = month or periods.month_of(periods.as_of_date(conn) or "")
    finally:
        conn.close()
    settings.paths.reports_dir.mkdir(parents=True, exist_ok=True)
    (settings.paths.reports_dir / f"{m}.md").write_text(texto + "\n", encoding="utf-8")
    console.print(texto, markup=False, highlight=False)


@app.command(help=N_("Pregunta al asistente por tus finanzas (consulta agregados y responde con el modelo de texto)."))
def ask(
    question: str = typer.Argument(..., help=N_("La pregunta, entre comillas.")),
    new: bool = typer.Option(False, "--new", help=N_("Empieza una conversación nueva (olvida las anteriores).")),
    config: Path = CONFIG_OPTION,
) -> None:
    from moooney.chat import agent
    from moooney.llm.ocultos import visible
    settings = _settings(config)
    paths = _paths(config, settings)
    conn = repo.connect(settings.paths.db_path)
    try:
        if new:
            agent.clear(conn)
        try:
            answer = service.chat_ask(conn, paths, question)
        except ValueError as e:
            console.print(str(e), style="red", markup=False)
            raise typer.Exit(1) from e
    finally:
        conn.close()
    if answer.error:
        console.print(answer.error, style="red", markup=False)
        raise typer.Exit(1)
    console.print(visible(answer.content), markup=False, highlight=False)
    if answer.tools_used:
        console.print(f"[dim]{_('consultado: {herramientas}', herramientas=', '.join(dict.fromkeys(answer.tools_used)))}[/dim]")


@app.command(help=N_("Vigila data/excel y corre la pipeline entera cuando aparece un Excel nuevo."))
def watch(
    interval: float = typer.Option(60.0, "--interval", help=N_("Segundos entre comprobaciones.")),
    once: bool = typer.Option(False, "--once", help=N_("Comprueba una vez y sale (para tareas programadas).")),
    config: Path = CONFIG_OPTION,
) -> None:
    from moooney.ingest.watch import watch as watch_loop

    settings = _settings(config)
    console.print(_("vigilando {carpeta} cada {segundos} s (Ctrl+C para parar)", carpeta=settings.paths.excel_dir, segundos=round(interval)))
    try:
        runs = watch_loop(espacios.principal(settings), _paths(config, settings).config_dir, lambda line: console.print(line, markup=False),
                          interval=interval, once=once)
    except KeyboardInterrupt:
        console.print(_("parado"))
        return
    if once:
        console.print(_("pipeline ejecutada {n} vez/veces", n=runs))


# ---------- fase 4: web ----------


@app.command(help=N_("Interfaz web local. Sin datos, pide el primer extracto o enseña una demo marcada como tal."))
def web(
    host: str = typer.Option("127.0.0.1", "--host", help=N_("Solo local por defecto. 0.0.0.0 para exponerlo en la red.")),
    port: int = typer.Option(8765, "--port"),
    open_browser: bool = typer.Option(True, "--open/--no-open", help=N_("Abre el navegador al arrancar.")),
    reload: bool = typer.Option(False, "--reload", help=N_("Recarga automática (desarrollo).")),
    demo: bool = typer.Option(False, "--demo", help=N_("Fuerza los datos de demostración aunque haya datos reales.")),
    sin_clave: bool = typer.Option(False, "--sin-clave", help=N_("Permite --host en la red sin usuario ni contraseña: cualquiera que llegue podrá verlo todo.")),
    config: Path = CONFIG_OPTION,
) -> None:
    import threading
    import webbrowser

    import uvicorn

    from moooney.web import auth
    from moooney.web.app import create_app

    _settings(config)
    # en un contenedor se escucha en todas y quien abre el puerto es Docker: ahí no se sabe, y lo avisa la propia página
    en_red = host not in ("127.0.0.1", "localhost", "::1") and not Path("/.dockerenv").exists()
    falta = auth.incompleto()
    if falta or en_red and not sin_clave and not auth.accounts() and not auth.proxy_auth_on():
        motivo = falta or _("con --host {host} entraría cualquiera de tu red. Pon MOOONEY_USER y MOOONEY_PASSWORD, o añade --sin-clave si es lo que quieres", host=host)
        console.print(f"[red]{_('No arranco: {motivo}', motivo=motivo)}[/red]")
        raise typer.Exit(code=1)
    if config is not None:
        os.environ["MOOONEY_CONFIG"] = str(config)
    url = f"http://{host}:{port}/"
    if open_browser and not reload:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    console.print(_("[bold]moooney[/bold] en {url}  (Ctrl+C para parar)", url=url))
    if config is None and raiz() != Path():
        console.print(_("Tus datos y tu configuración están en {carpeta}", carpeta=raiz()), soft_wrap=True, highlight=False)
    if demo:
        os.environ["MOOONEY_FORCE_DEMO"] = "1"
    # proxy_headers: de serie, uvicorn cambia la dirección de quien llama desde este equipo por la que ponga en X-Forwarded-For, y con la
    # de MOOONEY_TRUSTED_PROXIES entraba sin contraseña. Quien necesita esa cabecera (web/app.py) la lee por su cuenta.
    if reload:
        envfile.lee_env_files(Path(), ())  # suelta el idioma de data/.env: el proceso hijo lo creería fijado en el entorno, y Ajustes no dejaría cambiarlo
        uvicorn.run("moooney.web.app:app_from_env", host=host, port=port, reload=True, factory=True, proxy_headers=False)
    else:
        web_app = create_app(config, force_demo=demo)
        web_app.state.moooney.en_red = en_red
        uvicorn.run(web_app, host=host, port=port, proxy_headers=False)


@app.command(help=N_("La web pública de GitHub Pages: presentación y demo de solo lectura. Nunca usa datos reales."))
def snapshot(
    out: Path = typer.Option(Path("site"), "--out", help=N_("Carpeta de salida (se vacía antes).")),
    config: Path = typer.Option(None, "--config-dir", help=N_("Configuración a usar (por defecto, la de moooney).")),
) -> None:
    from moooney.web.snapshot import build_snapshot

    r = build_snapshot(out, repo_config=config)
    console.print(_("{páginas} páginas y {ficheros} ficheros estáticos en {carpeta} ({mb} MB)", páginas=r.pages, ficheros=r.assets, carpeta=out,
                    mb=round(r.size_bytes / 1e6, 1)))
    if r.missing:
        console.print(_("{n} enlaces sin página: en la demo muestran un aviso", n=len(r.missing)))


@app.command(help=N_("Genera una base sintética (sin datos reales) para probar la web y los comandos."))
def demo(
    target: Path = typer.Option(None, "--target", help=N_("Carpeta de la demo (por defecto, data/demo).")),
    serve: bool = typer.Option(False, "--serve", help=N_("Arranca la web sobre la demo tras generarla.")),
    port: int = typer.Option(8765, "--port"),
    open_browser: bool = typer.Option(True, "--open/--no-open"),
) -> None:
    from moooney.demo import build_demo

    target = target or raiz() / "data/demo"
    settings_path = build_demo(target)
    console.print(_("[green]demo generada[/green] en {carpeta} · config: {fichero}", carpeta=target, fichero=settings_path))
    console.print(f"{_('pruébala con:')} [bold]{'uv run ' if raiz() == Path() else ''}moooney web --config {settings_path}[/bold]")
    if serve:
        web(host="127.0.0.1", port=port, open_browser=open_browser, reload=False, demo=True, sin_clave=False, config=settings_path)


@app.command(help=N_("Exporta los movimientos categorizados a CSV, QIF u OFX."))
def export(
    formato: Literal["csv", "qif", "ofx"] = typer.Option("csv", "--format"),
    out: Path = typer.Option(None, "--out", help=N_("Fichero de salida (por defecto, data/clean/movimientos con la extensión del formato).")),
    month: str | None = typer.Option(None, "--month", help=N_("Solo un mes (YYYY-MM).")),
    category: str | None = typer.Option(None, "--category", help=N_("Solo una categoría.")),
    config: Path = CONFIG_OPTION,
) -> None:
    from moooney.export import transactions_ofx, transactions_qif, write_csv

    settings = _settings(config)
    out = out or (settings.paths.clean_dir if settings.principal else raiz() / "data/clean") / f"movimientos.{formato}"
    conn = repo.connect(settings.paths.db_path)
    try:
        filtros = {"month": month, "category": category and clave_categoria(category)}
        if formato == "csv":
            n = write_csv(conn, out, **filtros)
        else:
            exportar = transactions_qif if formato == "qif" else transactions_ofx
            texto, n = exportar(conn, **filtros)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(texto, encoding="utf-8")
    finally:
        conn.close()
    console.print(ngettext("[green]{n} movimiento[/green] exportado a {fichero}", "[green]{n} movimientos[/green] exportados a {fichero}", n, fichero=out))


if __name__ == "__main__":
    app()
