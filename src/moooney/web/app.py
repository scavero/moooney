"""Aplicación web local de moooney: FastAPI + Jinja + HTMX.

Toda la funcionalidad de la CLI, desde el navegador y en local (127.0.0.1).
Las páginas leen la misma base SQLite; las acciones largas corren como trabajos
en segundo plano (ver jobs.py) y las ediciones (categoría, presupuesto, alerta
vista) responden con fragmentos HTML que HTMX intercambia en la página.
"""

import html
import http
import importlib.metadata
import ipaddress
import os
import re
import sqlite3
import threading
import time
from collections.abc import Iterator, Sequence
from contextlib import closing
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Annotated
from urllib.parse import quote, urlencode, urlsplit

import jinja2
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from markupsafe import Markup, escape
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.staticfiles import StaticFiles

from moooney import envfile, espacios, idioma, monedas, pais
from moooney.analytics import alerts as alerts_mod
from moooney.analytics import budgets as budgets_mod
from moooney.analytics import duplicates as duplicates_mod
from moooney.analytics import forecast as forecast_mod
from moooney.analytics import goals as goals_mod
from moooney.analytics import insights as insights_mod
from moooney.analytics import investments as inv_mod
from moooney.analytics import period_summary as period_mod
from moooney.analytics import periods
from moooney.analytics import score as score_mod
from moooney.analytics import trends as trends_mod
from moooney.analytics.metrics import build_report, monthly_series, monthly_summary
from moooney.analytics.periods import Period
from moooney.analytics.price_changes import detect_price_changes
from moooney.analytics.recurring import gastos_fijos, load_recurring
from moooney.analytics.yearly import _totals as period_totals
from moooney.categorize import web_rules
from moooney.categorize.normalize import repite
from moooney.categorize.rules import Rule
from moooney.categorize.taxonomy import con_tildes, nombre_categoria
from moooney.chat import agent as chat_agent
from moooney.chat import followups as chat_followups
from moooney.config import Settings, config_dir, load_settings
from moooney.db import memoria, repo
from moooney.db.backup import ANTES_DE_ACTUALIZAR, list_backups
from moooney.dinero import eur, miles, redondea, variacion
from moooney.enrich import markets
from moooney.enrich.providers import ProviderError
from moooney.export import export_filename, transactions_csv
from moooney.idioma import N_, _, ngettext
from moooney.ingest import perfil as perfiles
from moooney.ingest.formatos import etiqueta
from moooney.ingest.load import OtraMoneda, balance_gaps, find_overlap_duplicates, moneda_para
from moooney.ingest.parse_santander import ParseError, normalize_name
from moooney.ingest.reset import CONFIRM_WORD
from moooney.ingest.tablas import lee_tabla
from moooney.ingest.upload import (
    MAX_BYTES,
    UploadResult,
    acepta,
    descarta,
    excel_name,
    por_revisar,
    save_upload,
)
from moooney.ingest.valores import ORDENES
from moooney.llm.client import (
    BASE_URL_ENV,
    MODEL_ENV,
    NINGUNO,
    LLMSettings,
    load_llm_settings,
    offline_enabled,
)
from moooney.llm.ocultos import visible
from moooney.nombres import legible, legible_al_principio
from moooney.report import advice
from moooney.web import auth, graficos, queries, service
from moooney.web.jobs import JobRegistry, stage
from moooney.web.service import Paths

HERE = Path(__file__).resolve().parent


class CachedStaticFiles(StaticFiles):
    """Estáticos cacheables: la version los hace inmutables por un año (el ?v= de las plantillas los
    cambia al modificarlos) y sin ETag, para que un Ctrl+F5 con un If-None-Match viejo no devuelva un
    304 que deje al navegador con el JS o CSS de otra versión."""

    async def get_response(self, path: str, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        # sin ETag: StaticFiles lo compara con el If-None-Match del cliente y un 304 dejaría al
        # navegador con una versión vieja tras un Ctrl+F5; con el buster (?v=) la URL ya versiona.
        if "etag" in response.headers:
            del response.headers["etag"]
        return response

# Etiquetas humanas para los identificadores internos. La interfaz está en castellano:
# nunca se enseña `card_settlement`, `clef_web` ni `anomalous_amount` al usuario.
FLOW_LABEL = {"expense": N_("gasto"), "income": N_("ingreso"), "transfer_internal": N_("traspaso"),
              "investment": N_("inversión"), "card_settlement": N_("tarjeta"),
              "card_settlement_covered": N_("tarjeta (compras ya contadas)")}
SOURCE_LABEL = {"user": N_("corregido por ti"), "rule": N_("regla"), "clef": N_("modelo"), "clef_web": N_("modelo + web"),
                "embedding": N_("parecido"), "llm": N_("segunda opinión")}
PURPOSE_LABEL = {"categorize": N_("categorizar"), "embedding": N_("buscar parecidos"), "second_opinion": N_("segunda opinión"),
                 "report": N_("informe"), "trends": N_("lectura de tendencias"), "chat": N_("pregunta"), "chat_followups": N_("ideas de Pregunta"),
                 "chat_complete": N_("ideas de Pregunta"), "connection_test": N_("probar conexión"), "duplicates": N_("posibles duplicados")}
WEB_LABEL = {"ft": ("Financial Times", N_("fondos y precios")), "quefondos": ("QueFondos", N_("fondos y precios")), "ine": ("INE", N_("inflación")),
             "eurostat": ("Eurostat", N_("inflación")), "ons": ("ONS", N_("inflación")), "bls": ("BLS", N_("inflación"))}
WEB_STATUS_LABEL = {"hit": N_("encontrado"), "miss": N_("sin resultado")}
MOTIVOS_COPIA = {"manual": N_("manual"), ANTES_DE_ACTUALIZAR: N_("antes de actualizar"), "antes-de-borrar": N_("antes de borrar"), "antes-de-restaurar": N_("antes de restaurar"),
                 "antes-de-deshacer": N_("antes de deshacer"), "antes-de-quitar-repetidos": N_("antes de quitar repetidos")}
SEVERITY_LABEL = {"critical": N_("Importante"), "warning": N_("Aviso"), "info": N_("Dato")}
ALERT_TYPE_LABEL = {
    "budget_80": N_("cerca del límite"), "budget_100": N_("presupuesto superado"), "anomalous_amount": N_("importe anómalo"),
    "duplicate_charge": N_("cargo duplicado"), "new_recurring": N_("recurrente nuevo"), "price_increase": N_("subida de precio"),
    "bill_rising": N_("recibo al alza"),
    "missing_income": N_("ingreso que no llega"), "negative_balance": N_("saldo en negativo"), "bank_fee": N_("comisión bancaria"),
}
ALERT_EXPLAIN = {
    "budget_80": N_("Una categoría ha consumido el 80 % de su límite mensual antes de acabar el mes."),
    "budget_100": N_("Una categoría ha superado su límite mensual."),
    "anomalous_amount": N_("Un cargo muy por encima de lo que sueles pagar en ese comercio."),
    "duplicate_charge": N_("Mismo comercio e importe en menos de dos días: puede ser un cobro repetido."),
    "price_increase": N_("Una cuota fija que ha pasado a cobrarse más cara, con lo que supone al año."),
    "bill_rising": N_("Un recibo variable (luz, agua…) cuyos últimos cargos salen claramente más caros que los anteriores."),
    "new_recurring": N_("Un cargo que empezó a repetirse hace menos de 90 días."),
    "missing_income": N_("Un ingreso recurrente que no llegó cuando tocaba."),
    "negative_balance": N_("Con los recurrentes previstos y lo que te falta por pagar de las tarjetas, el saldo quedaría en negativo algún día de los próximos 30."),
    "bank_fee": N_("Comisiones cobradas por el banco en los últimos 30 días."),
}


@dataclass
class AppState:
    settings: Settings
    paths: Paths
    jobs: JobRegistry
    force_demo: bool = False
    env_sources: dict[str, str] | None = None  # de dónde salió cada clave (entorno o fichero)
    # Lo que decía cada comercio antes de corregirlo, para «Deshacer»: {(base, clave): fila de merchants}.
    # shortcut: en memoria, porque el aviso dura segundos; si se quiere deshacer tras un reinicio, a una tabla.
    antes: dict[tuple[Path, str], dict] = field(default_factory=dict)
    en_red: bool = False  # escucha fuera de este equipo (`web --host`)
    propuesto: str = ""  # el idioma del navegador con que se enseña una instalación nueva, hasta que se guarda
    compartido: str = ""  # lo que contestó la última subida con «Compartir», para enseñarlo una vez en Importar


@dataclass
class Active:
    """Lo que la petición actual usa de verdad: los datos del usuario o la demo."""

    settings: Settings
    paths: Paths
    demo: bool


def _real_is_empty(settings: Settings) -> bool:
    conn = repo.connect(settings.paths.db_path)
    try:
        return conn.execute("SELECT COUNT(*) AS n FROM transactions").fetchone()["n"] == 0
    finally:
        conn.close()


def _sin_estrenar(settings: Settings) -> bool:
    """Ni movimientos ni nada aprendido: quien borró sus datos para empezar de cero no es nuevo."""
    with closing(repo.connect(settings.paths.db_path)) as conn:
        return not any(conn.execute(f"SELECT 1 FROM {t} LIMIT 1").fetchone() for t in ("transactions", "transactions_removed", "merchants", "imports"))


_demo_lock = threading.Lock()


def demo_settings_path(settings: Settings, config_dir: Path) -> Path:
    """Ruta del settings.yaml de la demo, construyéndola si aún no existe."""
    from moooney.demo import build_demo

    codigo = idioma.actual()  # cada idioma, con sus comercios y sus metas
    target = settings.paths.db_path.parent / ("demo" if codigo == idioma.CASTELLANO else f"demo-{codigo}")
    settings_path = target / "config" / "settings.yaml"
    with _demo_lock:  # dos peticiones a la vez crearían la base una encima de la otra
        if not (target / "moooney.db").exists() or not settings_path.exists():
            build_demo(target, source_config=config_dir)
    return settings_path


def pct(value: float | None, decimals: int = 0) -> str:
    return "—" if value is None else idioma.por_ciento(value * 100, decimals)


def eur_cts(value: float) -> Markup:
    """«1.234,56 €» con los céntimos en pequeño (`.cts` en app.css): para las cifras destacadas, no para el texto corrido."""
    euros, coma, cts = eur(value, 2).rpartition(idioma.decimal())
    if not coma:  # el yen no tiene céntimos
        return Markup(eur(value, 2).replace("-", "−"))
    return Markup(f'{euros.replace("-", "−")}<small class="cts">{coma}{cts[:2]}</small>{cts[2:]}')


def entre(desde: float, hasta: float) -> str:
    """«100–200 €», con la moneda una sola vez."""
    return idioma.con_moneda(f"{miles(redondea(desde))}–{miles(redondea(hasta))}", monedas.actual().simbolo)


def fecha(value: str | None, con_anio: bool | None = None) -> str:
    """'2026-10-06' → '6 oct', y con el año si no es el actual (`con_anio` lo pone siempre o nunca). La fecha ISO va en el title."""
    if not value or len(value) < 10:
        return value or "—"
    return idioma.dia_y_mes(value, value[:4] != f"{date.today():%Y}" if con_anio is None else con_anio)


def fecha_aviso(a: sqlite3.Row) -> str:
    """La fecha de un aviso; en los de presupuesto, que son del mes entero, el mes («dic», no «1 dic»)."""
    if not a["type"].startswith("budget"):
        return fecha(a["date"])
    return idioma.nombre_mes(int(a["date"][5:7]), corto=True) if a["date"][:4] == f"{date.today():%Y}" else mes(a["date"], short=True)


def fecha_hora(value: str | None) -> str:
    """'2026-12-28T10:07:31' → '28 dic 10:07'. Si no cabe se parte entre el día y la hora, nunca dentro de la fecha."""
    value = hora_local(value) if value else None
    return f"{fecha(value).replace(' ', '\u00a0')} {value[11:16]}" if value else "—"


def hora_local(value: str) -> str:
    """Las importaciones se guardan en UTC («…+00:00») y los trabajos en la hora de aquí: todo a la de aquí."""
    d = datetime.fromisoformat(value)
    return d.astimezone().replace(tzinfo=None).isoformat() if d.tzinfo else value


def mayuscula(texto: str) -> str:
    """Solo la primera letra: `capitalize` pasa a minúsculas el resto, y «IBAN» salía «iban»."""
    return texto[:1].upper() + texto[1:]


def fecha_larga(value: str | None) -> str:
    """'2026-10-10' → 'Sábado 10 de octubre', y con el año si no es el actual, como `fecha`. Cabecera de día en Movimientos."""
    if not value or len(value) < 10:
        return value or "—"
    return idioma.dia_de_la_semana(value, value[:4] != f"{date.today():%Y}")


def group_by_day(rows: list, days: dict[str, float]) -> list[dict]:
    """Agrupa filas ya ordenadas por fecha en bloques {date, rows, total} para la cabecera de día. `days` trae la suma de cada
    día entero (`queries.day_totals`): la página puede llevar solo una parte."""
    groups: list[dict] = []
    for t in rows:
        if not groups or groups[-1]["date"] != t["date"]:
            groups.append({"date": t["date"], "rows": [], "total": days.get(t["date"])})
        groups[-1]["rows"].append(t)
    return groups


CAT_SHOW_ROWS = 12  # movimientos que se ven por grupo en la vista «por categoría» (el resto, en su filtro)


def cat_colors(tax) -> dict[str, int]:
    """Un número de color (--cat-1..17) por categoría, en el orden del taxonomy: estable entre páginas."""
    return {c: i + 1 for i, c in enumerate(tax.categories)}


def group_by_category(rows: list, colors: dict) -> list[dict]:
    """Agrupa todas las filas del filtro por categoría: {cat, color, count, total, rows}.
    Orden por movimiento absoluto (lo que más se mueve primero); `rows` es el avance visible y
    `count`/`total` los del grupo entero (la plantilla enlaza al filtro de la categoría para verlos)."""
    groups: dict[str, dict] = {}
    for t in rows:
        c = t["category"] or "(sin categoría)"
        g = groups.setdefault(c, {"cat": c, "color": colors.get(c, 0), "count": 0, "total": 0.0,
                                  "gross": 0.0, "rows": []})
        amount = float(t["amount"] or 0)
        g["count"] += 1
        g["total"] += amount
        g["gross"] += abs(amount)
        if len(g["rows"]) < CAT_SHOW_ROWS:
            g["rows"].append(t)
    return sorted(groups.values(), key=lambda g: -g["gross"])


def mes(value: str | None, short: bool = False) -> str:
    """'2026-10' → 'octubre 2026' (o 'oct 26')."""
    if not value or len(value) < 7:
        return value or "—"
    return idioma.mes_y_anio(value, short)


def periodo(p: Period, short: bool = False) -> str:
    """Nombre de un periodo: 'octubre 2026', 'T4 2026', '2026' o '15 ene 2026 – 10 mar 2026'."""
    if p.kind == "month":
        return mes(p.key, short)
    if p.kind == "quarter":
        return idioma.trimestre(int(p.key[-1]), p.key[:4])
    if p.kind == "year":
        return p.key
    return f"{fecha(p.start, True)} – {fecha(p.end, True)}"


def period_url(p: Period, path: str = "/") -> str:
    if p.kind == "month":
        return f"{path}?month={p.key}"
    if p.kind == "range":
        return f"{path}?start={p.start}&end={p.end}"
    return f"{path}?period={p.key}"


# Cinco secciones y «Datos» aparte. Las páginas de siempre siguen en su dirección; las que
# comparten sección se enseñan como pestañas dentro de ella. (nombre, destino, pestañas)
SECTIONS: list[tuple[str, str, list[tuple[str, str]]]] = [
    (N_("Resumen"), "/", [(N_("Resumen"), "/"), (N_("Avisos"), "/alerts")]),  # alertas y recurrentes; /recurring redirige ahí
    (N_("Movimientos"), "/transactions", []),
    (N_("Tendencias"), "/trends", [(N_("Tendencias"), "/trends"), (N_("Inversiones"), "/investments")]),
    (N_("Plan"), "/budgets", []),  # presupuestos y metas, en una página; /goals redirige aquí
    (N_("Pregunta"), "/chat", [(N_("Pregunta"), "/chat"), (N_("Informe mensual"), "/report")]),
    (N_("Datos"), "/pipeline", [(N_("Importar"), "/pipeline"), (N_("Comercios"), "/merchants"), (N_("Ajustes"), "/settings")]),
]

# Direcciones que pertenecen a una sección sin ser una pestaña suya.
RUTAS = {h for _s, href, tabs in SECTIONS for h in (href, *(t for _t, t in tabs))}
EXTRA_PATHS = {"Plan": ["/goals"], "Resumen": ["/recurring"]}


def section_of(path: str) -> tuple[str, list[tuple[str, str]]]:
    """Sección a la que pertenece una ruta y sus pestañas (vacías si la sección es una sola página)."""
    for name, href, tabs in SECTIONS:
        for target in [href, *(h for _t, h in tabs), *(EXTRA_PATHS.get(name, []))]:
            if path == target or (target != "/" and path.startswith(target)):
                return name, tabs
    return "Resumen", []


def month_explorer(conn: sqlite3.Connection, month: str, as_of: str) -> dict:
    """Datos del explorador del Resumen mensual: gasto de cada día por categoría, este mes y el anterior."""
    first_date = periods.first_date(conn) or as_of
    a, b = periods.month_bounds(month)
    cut = min(b, as_of)
    days = periods.days_in_month(month)

    def per_day(start: str, n: int, raw: dict[str, dict[str, float]]) -> dict[str, list[float]]:
        return {c: [d.get(f"{start[:8]}{i:02d}", 0.0) for i in range(1, n + 1)] for c, d in raw.items()}

    prev = periods.last_n_months(month, 1)[0]
    pa, pb = periods.month_bounds(prev)
    has_prev = prev in periods.full_months(conn, as_of, first_date)  # con uno a medias no se compara
    comun = periods.conocido(conn, as_of)
    return {
        "kind": "month", "id": month, "tx": f"month={month}",
        "days": days, "cutoff": int(cut[8:10]), "partial": cut < b,
        "comparable": int(min(cut, comun)[8:10]) if comun >= a else 0,  # hasta qué día se conoce todo: con un extracto atrasado, antes que cutoff
        "daily": per_day(a, days, queries.spend_by_day(conn, a, cut)),
        "prev": per_day(pa, periods.days_in_month(prev), queries.spend_by_day(conn, pa, pb)) if has_prev else None,
        "prev_days": periods.days_in_month(prev), "label": idioma.nombre_mes(int(month[5:7])),
        "prev_label": idioma.nombre_mes(int(prev[5:7])),
    }


def period_explorer(conn: sqlite3.Connection, p: periods.Period, ps) -> dict:
    """Datos del explorador de un trimestre, un año o un rango: gasto de cada mes por categoría."""
    by_day = queries.spend_by_day(conn, ps.start, ps.cutoff)
    months = [m.month for m in ps.months]
    idx = {m: i for i, m in enumerate(months)}
    by_month: dict[str, list[float]] = {}
    for c, d in by_day.items():
        row = by_month.setdefault(c, [0.0] * len(months))
        for day, g in d.items():
            if day[:7] in idx:
                row[idx[day[:7]]] += g
    return {
        "kind": "period", "id": p.key,
        "tx": f"start={p.start}&end={p.end}" if p.kind == "range" else f"month={p.key}",
        "cats": [c.category for c in ps.categories if c.amount > 0],
        "months": months, "by_month": {c: [round(v, 2) for v in row] for c, row in by_month.items()},
        "income": [round(m.income, 2) for m in ps.months],
    }


def month_bars(conn: sqlite3.Connection, month: str, report, fme, as_of: str, first: str | None) -> dict:
    """Tira de 12 meses del Resumen: ingresos y gastos por mes (barras HTML que son enlaces al mes), con lo
    previsto del mes en curso apilado y la media de los meses completos anteriores al elegido (hasta 6).
    La ventana acaba en el último mes con datos si el elegido cae dentro; si no, en el elegido."""
    last = periods.month_of(as_of)
    end = last if month in [*periods.last_n_months(last, 11), last] else month
    series = report.series[-12:] if end == report.month and len(report.series) >= 12 else \
        monthly_series(conn, end, 12, as_of=as_of, first=first)
    first_month = periods.month_of(first) if first else None
    fc = {"inc": 0.0, "exp": 0.0}
    if fme is not None and fme.month in [s.month for s in series]:
        cur = next(s for s in series if s.month == fme.month)
        fc = {"inc": max(fme.income - cur.income, 0.0), "exp": max(fme.expenses - cur.expenses, 0.0)}
    con_fc = bool(fc["inc"] or fc["exp"])
    prev = forecast_mod.full_months_before(conn, month, 6, as_of=as_of, first=first)
    n = len(prev)
    avg_inc = sum(s.income for s in prev) / n if n else 0.0
    avg_exp = sum(s.expenses for s in prev) / n if n else 0.0
    # la media puede ser de meses que no se ven: cuenta en la escala, o su línea se sale
    # una escala para «Ambos» (ingresos y gastos comparables) y otra por serie para los modos Ingresos y Gastos
    peak_inc = max([s.income for s in series] + [avg_inc] + ([fme.income] if con_fc else [])) or 1.0
    peak_exp = max([s.expenses for s in series] + [avg_exp] + ([fme.expenses] if con_fc else [])) or 1.0
    peak = max(peak_inc, peak_exp)

    def pct(v: float, top: float | None = None) -> float:
        return round(max(v, 0.0) / (top or peak) * 100, 1)

    sel = next((s for s in report.series if s.month == month), None)
    # sparklines de los KPI y delta contra el mes anterior (tendencia con signo y palabra, no solo color)
    idx = next((i for i, s in enumerate(series) if s.month == month), None)
    prev_s = series[idx - 1] if idx and series[idx - 1].full_month else None
    prev_label = prev_title = None
    cur_s, comun = sel, periods.conocido(conn, as_of)
    if sel and prev_s:
        prev_label, prev_title = idioma.nombre_mes(int(prev_s.month[5:7]), corto=True), mes(prev_s.month)
        if month == last and not sel.full_month:
            # a medias: los mismos días de los dos, hasta el último que se conoce de todas las cuentas; si no, siempre salía «gastas menos»
            dia = min(int(comun[8:10]), periods.days_in_month(prev_s.month))
            cur_s, prev_s = (period_totals(conn, f"{m}-01", f"{m}-{dia:02d}") for m in (month, prev_s.month))
            dias = f"1–{dia}" if dia > 1 else "1"
            prev_label = _("{días} {mes}", días=dias, mes=prev_label)
            prev_title = (_("{días} de {mes}, hasta donde llegan todos tus extractos", días=dias, mes=prev_title) if comun < as_of
                          else _("{días} de {mes}", días=dias, mes=prev_title))
            if comun[:7] != month:  # alguna cuenta no tiene nada de este mes
                prev_label = None

    def spark(vals: list[float]) -> str:
        low = min(0.0, *vals)  # lo apartado es negativo el mes que se saca más de lo que se mete
        top = (max(vals) - low) or 1.0
        return " ".join(f"{round(i / max(len(vals) - 1, 1) * 96, 1)},{round(19 - (v - low) / top * 17, 1)}"
                        for i, v in enumerate(vals))

    def mom(cur_v: float | None, prev_v: float | None) -> int | None:
        v = variacion(cur_v, prev_v) if prev_label and cur_v >= 0 else None
        return None if v is None else round(v)

    cols = []
    for s in series:
        is_fc = fme is not None and s.month == fme.month
        name = mes(s.month)
        aria = _("{periodo}: ingresos {ingresos}, gastos {gastos}, ahorro {ahorro}", periodo=name, ingresos=eur(s.income, 2),
                 gastos=eur(s.expenses, 2), ahorro=eur(s.net, 2))
        if is_fc and (fc["inc"] or fc["exp"]):
            aria += _("; parcial, previsto ingresos {ingresos} y gastos {gastos}", ingresos=eur(fme.income), gastos=eur(fme.expenses))
        cols.append({
            "month": s.month, "initial": idioma.inicial_mes(int(s.month[5:7])), "aria": aria,
            "url": None if first_month and s.month < first_month else f"/?month={s.month}",
            "inc_pct": pct(s.income), "exp_pct": pct(s.expenses),
            "inc_fc_pct": pct(fc["inc"]) if is_fc else 0.0, "exp_fc_pct": pct(fc["exp"]) if is_fc else 0.0,
            "inc_solo": pct(s.income, peak_inc), "exp_solo": pct(s.expenses, peak_exp),
            "inc_fc_solo": pct(fc["inc"], peak_inc) if is_fc else 0.0,
            "exp_fc_solo": pct(fc["exp"], peak_exp) if is_fc else 0.0,
            "selected": s.month == month, "partial": not s.full_month,
        })
    return {
        "cols": cols, "n_avg": n, "avg_income": avg_inc, "avg_expenses": avg_exp,
        "avg_inc_pct": pct(avg_inc, peak_inc), "avg_exp_pct": pct(avg_exp, peak_exp),  # la línea solo sale en esos modos
        "delta_inc": round((sel.income - avg_inc) / avg_inc * 100) if n and sel and avg_inc > 0 else None,
        "delta_exp": round((sel.expenses - avg_exp) / avg_exp * 100) if n and sel and avg_exp > 0 else None,
        "spark_inc": spark([s.income for s in series]), "spark_exp": spark([s.expenses for s in series]),
        "mom_inc": mom(cur_s.income if sel else None, prev_s.income if prev_s else None),
        "mom_exp": mom(cur_s.expenses if sel else None, prev_s.expenses if prev_s else None),
        "spark_inv": spark([s.investment for s in series]) if any(s.investment > 0 for s in series) else "",
        "mom_inv": mom(cur_s.investment if sel else None, prev_s.investment if prev_s else None),
        "prev_label": prev_label, "prev_title": prev_title,
        "range_label": f"{mes(series[0].month)} – {mes(series[-1].month)}",
    }


def curva_saldo(conn: sqlite3.Connection, desde: str, hasta: str, as_of: str | None = None, first: str | None = None) -> dict:
    """La gráfica del saldo y su frase, para la plantilla: de `desde` a `hasta` o, con `as_of`, las seis últimas semanas y los 30 días
    que vienen."""
    # desde el cierre del día anterior, con lo que se empezó; antes del primer dato no se sabe nada
    desde = periods.add_days(max(periods.add_days(as_of, -44) if as_of else desde, first or ""), -1)
    real = forecast_mod.saldos_diarios(conn, desde, as_of or hasta)
    previsto, proximos = (forecast_mod.saldo_previsto(conn, as_of, first=first), forecast_mod.proximos(conn, as_of)) if as_of else ([], [])
    curva = graficos.saldo(real, previsto, proximos)
    if curva is None:
        return {"curva": None}
    bajo = curva["bajo"]
    dia = fecha(bajo["dia"], curva["salto"] > 1)  # en más de un año, de cuál es
    # sin ingresos con los que contar no se inventa ninguno, y se dice
    entra = any(r["flow_type"] == "income" for r in proximos) or (previsto and previsto[-1]["otros"] > 0)
    ritmo = _("Si cobras y gastas como siempre") if entra else _("Si gastas como siempre y no entra nada")
    minimo, falta = eur(bajo["saldo"]), eur(-bajo["saldo"])
    if not previsto:
        frase = (_("Empezaste con {antes} y acabaste con {ahora}. Lo más bajo fueron {mínimo}, el {día}.") if hasta < periods.as_of_date(conn)
                 else _("Empezaste con {antes} y tienes {ahora}. Lo más bajo fueron {mínimo}, el {día}."))
        frase = frase.format(antes=eur(real[0][1]), ahora=eur(real[-1][1]), mínimo=minimo, día=dia)
    elif bajo["hoy"]:
        frase = (_("Estás en negativo: te faltan {falta}. {ritmo}, no irá a más.", falta=falta, ritmo=ritmo) if bajo["saldo"] < 0
                 else _("{ritmo}, en 30 días no bajarás de lo que tienes hoy.", ritmo=ritmo))
    elif bajo["saldo"] < 0 and real[-1][1] < 0:
        frase = _("Estás en negativo. {ritmo}, llegarían a faltarte unos {falta}, hacia el {día}.", ritmo=ritmo, falta=falta, día=dia)
    elif bajo["saldo"] < 0:
        agota = next(p["date"] for p in previsto if p["saldo"] < 0)
        frase = _("{ritmo}, te quedas sin saldo hacia el {día}: llegarían a faltarte unos {falta}.", ritmo=ritmo, día=fecha(agota, False), falta=falta)
    elif bajo["ultimo"]:
        frase = _("{ritmo}, dentro de 30 días te quedarán unos {mínimo}.", ritmo=ritmo, mínimo=minimo)
    else:
        frase = _("{ritmo}, no bajarás de unos {mínimo}, hacia el {día}.", ritmo=ritmo, mínimo=minimo, día=dia)
    return {"curva": curva, "frase_saldo": frase}


def lo_que_viene(conn: sqlite3.Connection, as_of: str, fme, first: str | None) -> dict | None:
    """Bloque «Lo que viene» del Resumen: gasto previsto del mes en curso y de los tres siguientes (con su rango del
    80 %), y lo que más está cambiando. Todo lo calculan analytics/; aquí solo se elige y se escala. Va
    siempre con los datos de hoy, aunque se esté viendo otro mes: no recibe el mes elegido."""
    hoy = periods.month_of(as_of)
    meses = forecast_mod.full_months_before(conn, hoy, 6, as_of=as_of, first=first)  # los de la media de month_bars()
    avg_expenses = sum(s.expenses for s in meses) / len(meses) if meses else 0.0
    tr = queries.trends_analysis(conn, as_of, first)
    total = tr["total"]
    pts = [(fme.month, fme.expenses, fme.expenses, fme.expenses, True)] if fme is not None else []
    pts += [(m, v, lo, hi, False) for m, v, lo, hi in (total.forecast if total else [])]
    # puntos y no barras: lo que importa es si se apartan de tu media, y desde cero saldrían todos iguales
    valores = [v for p in pts for v in p[1:4]] + [avg_expenses] * bool(meses)
    base, ancho = min(valores, default=0.0), (max(valores, default=0.0) - min(valores, default=0.0)) or 1.0

    def pct(v: float) -> float:
        return round((v - base) / ancho * 100, 1)

    cols = [{
        "initial": idioma.nombre_mes(int(m[5:7]), corto=True), "mid": mid, "now": now, "mid_pct": pct(mid), "lo_pct": pct(lo), "hi_pct": pct(hi),
        "aria": _("{mes}: previsto a fin de mes {importe}", mes=mes(m), importe=eur(mid)) if now
                else _("{mes}: previsto {importe}, entre {mínimo} y {máximo}", mes=mes(m), importe=eur(mid), mínimo=eur(lo), máximo=eur(hi)),
    } for m, mid, lo, hi, now in pts]
    cambios = [{"name": con_tildes(nombre_categoria(t.name)), "text": trends_mod.describe(t), "url": f"/trends?category={quote(t.name)}"}
               for t in trends_mod.cambian(tr["trends"])[:2]]
    if not cols and not cambios:
        return None
    return {"cols": cols, "avg_pct": pct(avg_expenses) if avg_expenses else None,
            "avg": avg_expenses, "avg_n": len(meses), "cambios": cambios,
            "total_text": trends_mod.describe(total) if total else None}


def period_bars(conn: sqlite3.Connection, p: Period, as_of: str, first: str) -> dict:
    """Tira de barras de un trimestre, un año o un rango, con el mismo formato que month_bars(): periodos vecinos
    del mismo tipo (8 trimestres, hasta 8 años) o los meses del rango (hasta 12), cada uno enlace a su resumen.
    La media son los periodos completos anteriores al elegido (hasta 4)."""
    if p.kind == "range":
        pts = [periods.month_period(m) for m in p.months][-12:]
        first, as_of = max(first, p.start), min(as_of, p.end)  # los meses del borde cuentan solo su parte del rango
    else:
        last = periods.period_containing(p.kind, as_of)
        n = 8
        tail = [periods.shift_period(last, -i) for i in range(n - 1, -1, -1)]
        end = last if p.key in [x.key for x in tail] else p
        pts = [periods.shift_period(end, -i) for i in range(n - 1, -1, -1)]
        pts = [x for x in pts if x.end >= first] or [p]  # sin columnas vacías antes del primer dato
    rows, completos = [], periods.full_months(conn, periods.as_of_date(conn), periods.first_date(conn))
    for x in pts:
        t = period_totals(conn, max(x.start, first), min(x.end, as_of)) if x.end >= first and x.start <= as_of else None
        rows.append((x, t.income if t else 0.0, t.expenses if t else 0.0, t.net if t else 0.0,
                     x.start >= first and x.end <= as_of and completos.issuperset(x.months)))
    peak_inc = max(r[1] for r in rows) or 1.0
    peak_exp = max(r[2] for r in rows) or 1.0
    peak = max(peak_inc, peak_exp)

    def pct(v: float, top: float) -> float:
        return round(max(v, 0.0) / top * 100, 1)

    prev = [r for r in rows if r[4] and r[0].end < p.start][-4:]
    n_avg = len(prev)
    avg_inc = sum(r[1] for r in prev) / n_avg if n_avg else 0.0
    avg_exp = sum(r[2] for r in prev) / n_avg if n_avg else 0.0
    sel = next((r for r in rows if r[0].key == p.key), None)
    cols = []
    for x, inc, exp, net, full in rows:
        label = (idioma.trimestre(int(x.key[-1])) if x.kind == "quarter" else x.key if x.kind == "year"
                 else idioma.inicial_mes(int(x.key[5:7])))
        cols.append({
            "month": x.key, "initial": label,
            "aria": _("{periodo}: ingresos {ingresos}, gastos {gastos}, ahorro {ahorro}", periodo=periodo(x), ingresos=eur(inc, 2),
                      gastos=eur(exp, 2), ahorro=eur(net, 2)) + ("" if full else _("; a medias")),
            "url": None if x.end < first or x.start > as_of else period_url(x),
            "inc_pct": pct(inc, peak), "exp_pct": pct(exp, peak), "inc_fc_pct": 0.0, "exp_fc_pct": 0.0,
            "inc_solo": pct(inc, peak_inc), "exp_solo": pct(exp, peak_exp), "inc_fc_solo": 0.0, "exp_fc_solo": 0.0,
            "selected": x.key == p.key, "partial": not full,
        })
    # una barra corta puede ser un año barato o un año con cuatro meses: se dice cuál es
    a_medias = [] if p.kind == "range" else [_("{periodo} empieza el {día}", periodo=periodo(x), día=fecha(first, False)) for x in pts if x.start < first <= x.end]
    a_medias += [] if p.kind == "range" else [_("{periodo} va hasta el {día}", periodo=periodo(x), día=fecha(as_of, False)) for x in pts if x.start <= as_of < x.end]
    title = {"quarter": ngettext("Último trimestre", "Últimos {n} trimestres", len(cols)), "year": _("Por año"),
             "range": _("Últimos 12 meses del rango") if len(p.months) > 12 else _("Meses del rango")}[p.kind]
    return {
        "cols": cols, "n_avg": n_avg, "avg_income": avg_inc, "avg_expenses": avg_exp,
        "avg_inc_pct": pct(avg_inc, peak_inc), "avg_exp_pct": pct(avg_exp, peak_exp),
        "delta_inc": round((sel[1] - avg_inc) / avg_inc * 100) if n_avg and sel and avg_inc > 0 else None,
        "delta_exp": round((sel[2] - avg_exp) / avg_exp * 100) if n_avg and sel and avg_exp > 0 else None,
        "range_label": f"{periodo(pts[0])} – {periodo(pts[-1])}", "title": title, "nota": _(" y ").join(a_medias),
        "avg_label": {"quarter": _("trimestres"), "year": _("años"), "range": _("meses")}[p.kind],
    }


def lo_que_mas_sube(report, cambios: dict[str, int]) -> tuple[str, int] | None:
    """(categoría, euros) que más se aparta de lo normal, si pesa: al menos 30 € y un 5 % de lo que se gasta en un mes."""
    normal = sum(c.avg_prev or 0.0 for c in report.categories)
    con_nombre = [(c, v) for c, v in cambios.items() if c not in ("Transferencias", "(sin categoría)")]
    nombre, mas = max(con_nombre, key=lambda x: x[1], default=("", 0))
    return (nombre, mas) if mas >= max(monedas.umbral(30.0), 0.05 * normal) else None


def build_verdict(summary, sube: tuple[str, int] | None = None, *, day: int | None = None, forecast=None) -> str:
    """Una frase que responde a la pregunta del mes y dice por qué: la categoría que más se sale (`sube`). Determinista.

    Con el mes en curso y previsión (`forecast`) dice cómo va a acabar: el día 10, con la nómina
    cobrada y medio mes por pagar, lo ahorrado hasta hoy siempre parece mejor de lo que es."""
    if forecast is not None:
        base = (_("vas camino de ahorrar {importe} este mes", importe=eur(forecast.net)) if forecast.net >= 0
                else _("vas camino de gastar {importe} más de lo que entra este mes", importe=eur(-forecast.net)))
    elif summary.income > 0 and summary.net >= 0:
        base = _("has ahorrado el {porcentaje} de lo que entró", porcentaje=pct(summary.savings_rate))
    elif summary.income > 0:
        base = _("has gastado {importe} más de lo que entró", importe=eur(-summary.net, 2))
    else:
        base = _("sin ingresos, has gastado {importe}", importe=eur(summary.expenses, 2))
    frase = _("A día {n}, {frase}", n=day, frase=base) if day and summary.ongoing and forecast is None else mayuscula(base)
    if sube:
        frase += (_("; llevas {importe} más de lo normal en {categoría}") if summary.ongoing
                  else _("; gastaste {importe} más de lo normal en {categoría}")).format(importe=eur(sube[1]), categoría=nombre_categoria(sube[0]))
    return frase + "."


# Etiquetas enteras (con sus atributos entre comillas, que pueden llevar «>»), y <script>/<style> completos.
_VISIBLES = re.compile(r'(?<=\s)(?:title|label|aria-label)="[^"]*"')  # al pasar el ratón, en los grupos de un desplegable o con un lector de pantalla
_HTML_TAG = re.compile(r"""<script\b.*?</script>|<style\b.*?</style>|<[a-zA-Z/!](?:"[^"]*"|'[^']*'|[^>"'])*>""", re.S)


# Solo en importes y porcentajes: «PARKING -2» es un concepto del banco. El espacio duro lo pone `eur`, en cualquier moneda.
_MENOS = r"""(?<![^\s(«"])-(?=[\d.]+(?:,\d+)?(?:\u00a0|\s?(?:%|UNIDAD))|SIMBOLO\u00a0?\d|[\d.,]+%)"""


def _escribe(texto: str) -> str:
    """Tildes de las categorías, el menos de verdad («−82 €»), tan ancho como el «+», y el «%» pegado a su cifra, que no salte de línea. Solo
    al pintar: los datos llevan guion y espacio."""
    return monedas.con_unidad(_MENOS.replace("SIMBOLO", re.escape(monedas.actual().simbolo))).sub("−", con_tildes(texto)).replace(" %", "\u00a0%")


def html_con_tildes(html_text: str) -> str:
    """Pone las tildes y los menos en lo que se lee de una página (texto, `title`, `label` y `aria-label`) y deja intactos los
    demás atributos (value, href, data-…) y los scripts, que siguen llevando la clave sin tilde."""
    out, pos = [], 0
    for m in _HTML_TAG.finditer(html_text):
        tag = m.group(0)
        out += [_escribe(html_text[pos:m.start()]),
                tag if tag.startswith(("<script", "<style")) else _VISIBLES.sub(lambda a: _escribe(a.group(0)), tag)]
        pos = m.end()
    return "".join(out) + _escribe(html_text[pos:])


class _ConTildes(jinja2.Template):
    def render(self, *args, **kwargs) -> str:
        return html_con_tildes(super().render(*args, **kwargs))


def recordatorio(as_of: str | None, *, demo: bool = False) -> list[dict]:
    """«Exporta el extracto» cuando los datos se han quedado viejos (MOOONEY_REMIND_DAYS, 35 por defecto)."""
    from moooney import automation

    dias = automation.stale_days(as_of)
    if demo or dias is None or dias <= automation.remind_days():
        return []
    return [{"tone": "warn", "title": ngettext("Hace {n} día que no cargas un extracto", "Hace {n} días que no cargas un extracto", dias),
             "detail": _("Exporta el último del banco y súbelo, o déjalo en la carpeta de entrada."),
             "link": "/pipeline", "go": _("Subir extracto")}]


def para_mirar(pending, insights, dudosas: int) -> list[dict]:
    """Lo pendiente del Resumen en una sola lista, lo más serio primero: alertas sin ver, comercios por
    revisar y los hallazgos serios del diagnóstico que no repiten una alerta ni la cifra de cabecera."""
    tone = {"critical": "crit", "warning": "warn"}
    items = [{"tone": tone.get(a["severity"], "info"), "title": legible_al_principio(a["message"]),
              "detail": f"{mayuscula(_(ALERT_TYPE_LABEL.get(a['type'], a['type'])))} · {fecha_aviso(a)}",
              "link": "/alerts", "go": _("Ver en Avisos")} for a in pending]
    if dudosas:
        items.append({"tone": "warn", "title": ngettext("{n} comercio por revisar", "{n} comercios por revisar", dudosas),
                      "detail": ngettext("No está claro a qué categoría va; hasta entonces el reparto del gasto no es exacto.",
                                         "No está claro a qué categoría van; hasta entonces el reparto del gasto no es exacto.", dudosas),
                      "link": "/merchants?mode=dudosas", "go": _("Revisar")})
    con_presupuesto = [a["message"].split(":")[0] for a in pending if a["type"].startswith("budget")]
    for i in insights:
        if i.severity not in ("bad", "warn") or i.kind == "month_end":  # la previsión ya es la cifra de cabecera
            continue
        if i.kind == "category_up" and any(i.title.startswith(c) for c in con_presupuesto):
            continue  # ya lo dice la alerta de presupuesto
        if i.kind == "fees" and any(a["type"] == "bank_fee" for a in pending):
            continue  # ya lo dice la alerta de comisión
        # gastar de más varios meses pesa más que pasarse en una categoría, y la lista solo enseña dos sin desplegar
        items.insert(0 if i.kind == "negative_months" else len(items),
                     {"tone": i.tone, "title": i.title, "detail": i.detail, "link": i.link, "go": _("Ver")})
    return sorted(items, key=lambda x: ("crit", "warn", "info").index(x["tone"]))


def md_html(text: str, extensions: tuple[str, ...] = ()) -> str:
    """Lo que escribe un modelo se pinta como Markdown, nunca como HTML suyo y sin enlaces ni imágenes: un concepto bancario lo
    escribe quien envía el dinero y podría colarle un `javascript:` o una imagen que se llevara tus cifras en la dirección."""
    import markdown

    m = markdown.Markdown(extensions=list(extensions))
    for p in ("reference", "link", "image_link", "image_reference", "short_reference", "short_image_ref"):
        m.inlinePatterns.deregister(p)
    return m.convert(text.replace("&", "&amp;").replace("<", "&lt;"))


# La página solo carga y envía a esta web. Las plantillas llevan guiones y atributos hx-on, que htmx evalúa: de ahí los dos «unsafe».
CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline' 'unsafe-eval'; style-src 'self' 'unsafe-inline'; object-src 'none'; "
       "base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
MONEDA = "moooney_moneda"  # cookie: las cuentas que se están viendo, si hay de varias monedas (clave de espacios.py)
VE_DEMO = "moooney_demo"  # cookie: quien aún no tiene datos ha pedido ver la demo
LOGIN_MAX_FAILS = 5  # intentos fallidos por IP ...
LOGIN_MAX_BYTES = 16 * 1024  # usuario, contraseña, código y a dónde volver
LOGIN_WINDOW = 15 * 60  # ... en esta ventana (segundos); después, a esperar
MAX_PETICION = 5 * MAX_BYTES  # todos los extractos de una subida; más grande se rechaza antes de leerla, que ya ocuparía disco


def _client_ip(request: Request) -> str:
    return auth.origen(request.client.host if request.client else "?", request.headers.get("x-forwarded-for", ""))


def _host_allowed(host: str) -> bool:
    """Sin contraseña solo se sirve por IP o localhost, o por los nombres de MOOONEY_ALLOWED_HOSTS."""
    name = host.lower()
    name = name[1:].split("]")[0] if name.startswith("[") else name.split(":")[0]
    extra = {h.strip().lower() for h in os.environ.get("MOOONEY_ALLOWED_HOSTS", "").split(",") if h.strip()}
    if name in extra or name == "localhost" or name.endswith(".localhost"):
        return True
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return False


try:
    APP_VERSION = importlib.metadata.version("moooney")
except importlib.metadata.PackageNotFoundError:
    APP_VERSION = "dev"

def _same_origin(request: Request) -> bool:
    host = request.headers.get("host", "")
    origin = request.headers.get("origin")
    if origin is not None:
        return origin != "null" and urlsplit(origin).netloc == host
    if request.headers.get("sec-fetch-site") in ("cross-site", "same-site"):
        return False
    referer = request.headers.get("referer")
    return not referer or urlsplit(referer).netloc == host


def _enlace_propio(request: Request) -> bool:
    """Para el único enlace (GET) que cambia algo, «Deshacer»: tiene que constar que se ha pulsado en esta web. Un navegador sin https no
    manda Sec-Fetch-Site, y otro sitio puede callarse el Referer: sin ninguno de los dos, no."""
    if sitio := request.headers.get("sec-fetch-site"):
        return sitio == "same-origin"
    return urlsplit(request.headers.get("referer", "")).netloc == request.headers.get("host")


def direccion_valida(url: str) -> bool:
    """http(s) con nombre de servidor y sin usuario ni contraseña: la clave va aparte y nunca se enseña."""
    try:
        u = urlsplit(url)
        return u.scheme in ("http", "https") and bool(u.hostname) and "@" not in u.netloc and u.port != 0 and not re.search(r"\s", url)
    except ValueError:
        return False


def _html(texto: str, /, **huecos) -> Markup:
    """`_` en las plantillas, solo con el texto escrito ahí mismo: puede llevar etiquetas y lo que va en los huecos se escapa. Para
    traducir lo que trae una variable está `rotula`, que sale escapado: `flow` viene de la dirección y colaba un <script>."""
    return Markup(_(texto)).format(**huecos) if huecos else Markup(_(texto))


def _html_n(uno: str, varios: str, n: int, /, **huecos) -> Markup:
    return Markup(ngettext(uno, varios, n, **{k: escape(v) for k, v in huecos.items()}))


def cabecera(texto: str) -> str:
    """Las cabeceras van en latin-1; el aviso emergente se pinta como HTML, así que lo demás pasa a entidades."""
    return texto.encode("ascii", "xmlcharrefreplace").decode("ascii")


def _undo_toast(key: str, n: int) -> str:
    """El toast de una corrección con su botón «Deshacer»: vuelve a la página de movimientos de la
    clave con `undo=1`, que deshace la corrección y avisa. HTML escapado (el toast se pinta como HTML)."""
    hecho = ngettext("{comercio} corregido para {n} movimiento.", "{comercio} corregido para {n} movimientos.", n, comercio=html.escape(key))
    return cabecera(f'{hecho} <a href="/transactions?key={quote(key)}&amp;undo=1">{_("Deshacer")}</a>')


def create_app(config_path: Path | None = None, *, force_demo: bool = False, snapshot: bool = False) -> FastAPI:
    """App web. `snapshot` marca las páginas para la copia estática de la demo (ver web/snapshot.py)."""
    settings = load_settings(config_path)
    carpeta_config = config_path.parent if config_path else config_dir()
    # Claves: variable de entorno > data/.env (lo que se guarda en Ajustes) > ./.env
    env_path = envfile.data_env_path(settings.paths.db_path.parent)
    env_sources = envfile.load_env_files(settings.paths.db_path.parent)
    if not snapshot and (falta := auth.incompleto()):
        raise auth.AccesoIncompleto(_("El acceso está a medias y cualquiera podría entrar: {motivo}. Corrígelo en {fichero} o en el entorno.", motivo=falta, fichero=env_path.resolve()))
    state = AppState(settings=settings, paths=Paths(carpeta_config), jobs=JobRegistry(settings.paths.db_path), force_demo=force_demo,
                     env_sources=env_sources)

    for s in espacios.todos(settings).values():
        if s.paths.db_path.exists():  # al arrancar y no en la primera visita: si hay que actualizarla, o es más nueva, se sabe ya
            repo.connect(s.paths.db_path).close()

    app = FastAPI(title="moooney", docs_url=None, redoc_url=None)
    app.state.moooney = state
    app.mount("/static", CachedStaticFiles(directory=HERE / "static"), name="static")
    templates = Jinja2Templates(directory=HERE / "templates")
    templates.env.template_class = _ConTildes  # toda página y parcial sale con las tildes de las categorías
    templates.env.filters["tildes"] = con_tildes  # para lo que pinta el JavaScript (rótulos de los gráficos)
    templates.env.filters["categoria"] = nombre_categoria
    templates.env.globals["APP_VERSION"] = APP_VERSION
    templates.env.filters["eur"] = eur
    templates.env.filters["eur_cts"] = eur_cts
    templates.env.globals.update(moneda=monedas.actual, umbral=monedas.umbral)
    templates.env.filters["pct"] = pct
    templates.env.filters["miles"] = miles
    templates.env.filters["por_ciento"] = idioma.por_ciento
    templates.env.filters["numero"] = idioma.numero
    templates.env.globals.update(_=_html, rotula=_, ngettext=_html_n, idioma=idioma, paises=pais, monedas=monedas.MONEDAS, nombre_moneda=monedas.nombre, MOTIVOS_COPIA=MOTIVOS_COPIA)
    templates.env.filters["fecha"] = fecha
    templates.env.globals["redondea"] = redondea  # para restar las cifras tal como se enseñan
    templates.env.filters["fecha_aviso"] = fecha_aviso
    templates.env.filters["fecha_hora"] = fecha_hora
    templates.env.filters["fecha_larga"] = fecha_larga
    templates.env.filters["mes"] = mes
    templates.env.filters["mayuscula"] = mayuscula
    templates.env.filters["nombre"] = legible
    templates.env.globals.update(repite=repite, entre=entre)
    templates.env.filters["periodo"] = periodo
    templates.env.globals.update(
        FLOW_LABEL=FLOW_LABEL, SOURCE_LABEL=SOURCE_LABEL, PURPOSE_LABEL=PURPOSE_LABEL,
        WEB_LABEL=WEB_LABEL, WEB_STATUS_LABEL=WEB_STATUS_LABEL, SEVERITY_LABEL=SEVERITY_LABEL,
        ALERT_TYPE_LABEL=ALERT_TYPE_LABEL, ALERT_EXPLAIN=ALERT_EXPLAIN, snapshot=snapshot,
        SECTIONS=SECTIONS, period_url=period_url, variacion=variacion,
    )

    # Acceso con usuario y contraseña, solo si están configurados (ver web/auth.py). La copia estática no lo lleva.
    creds = [] if snapshot else auth.accounts()
    proxy_auth = not snapshot and auth.proxy_auth_on()  # Authelia/Authentik delante (ver web/auth.py)
    templates.env.globals["auth_on"] = bool(creds)
    templates.env.globals["job_de_aqui"] = lambda job: _clave.get() in job.de

    @app.get("/health", include_in_schema=False)
    def health() -> Response:
        """Para vigilar que la web responde sin sesión: abre la base y hace SELECT 1, sin leer datos."""
        try:
            c = repo.connect(state.settings.paths.db_path)
            try:
                c.execute("SELECT 1").fetchone()
            finally:
                c.close()
        except sqlite3.Error:
            return Response("base de datos no disponible", status_code=503, media_type="text/plain")
        return Response("ok", media_type="text/plain")

    @app.middleware("http")
    async def same_origin_and_headers(request: Request, call_next):
        # CSRF: lo que cambia algo solo se acepta desde la propia web. El navegador manda Origin (o al
        # menos Sec-Fetch-Site) en los POST; sin ninguno es un cliente que no es un navegador.
        if request.method not in ("GET", "HEAD", "OPTIONS") and not _same_origin(request):
            return Response("Petición de otro sitio rechazada", status_code=403, media_type="text/plain")
        largo = request.headers.get("content-length", "0")
        if "transfer-encoding" in request.headers or not largo.isdecimal() or int(largo) > MAX_PETICION:
            return pagina_error(request, 413, _("Es demasiado grande"), _("Entre todos los ficheros pasan de {n} MB: súbelos por partes.", n=MAX_PETICION // 2**20), "demasiado grande")
        if not creds and not snapshot and not _host_allowed(request.headers.get("host", "")):
            # sin contraseña, un nombre de dominio ajeno apuntando a 127.0.0.1 (DNS rebinding) leería todo
            return Response("Host no permitido: pon MOOONEY_ALLOWED_HOSTS o usuario y contraseña",
                            status_code=400, media_type="text/plain")
        if not request.url.path.startswith("/static/"):
            propone_idioma(request)
            if not elige_moneda(request):
                return pagina_error(request, 404, _("Esas cuentas no están"), _("No hay ninguna en esa moneda. Vuelve al Resumen."), "moneda")
            monedas.usa_la_de(active().settings.paths.db_path)  # aquí y no en `get_db`: lo que pone una dependencia no llega a la página
        return await call_next(request)

    def pagina_error(request: Request, status: int, titulo: str, mensaje: str, detail, headers=None) -> Response:
        """El mismo fallo según quién pregunta: aviso emergente (HTMX), página con salida (navegador) o JSON (/api/ y programas)."""
        if request.headers.get("hx-request"):
            return Response(status_code=status, headers={**(headers or {}), "X-Toast": cabecera(html.escape(f"{titulo}. {mensaje}")), "X-Toast-Ms": "8000"})
        if "text/html" in request.headers.get("accept", "") and not request.url.path.startswith("/api/"):
            return templates.TemplateResponse(request, "error.html", {"titulo": titulo, "mensaje": mensaje}, status_code=status, headers=headers)
        return JSONResponse({"detail": detail}, status_code=status, headers=headers)

    @app.exception_handler(StarletteHTTPException)
    async def error_http(request: Request, e: StarletteHTTPException) -> Response:
        propio = "" if e.detail == http.HTTPStatus(e.status_code).phrase else f"{e.detail[:1].upper()}{e.detail[1:]}."  # el de serie va en inglés
        titulo, mensaje = _("No se ha podido completar"), propio or _("Vuelve atrás e inténtalo de nuevo.")
        if e.status_code in (404, 405) and not propio:
            titulo, mensaje = _("Esta página no existe"), _("Puede que la dirección esté mal escrita o que eso ya no esté.")
        return pagina_error(request, e.status_code, titulo, mensaje, e.detail, e.headers)

    @app.exception_handler(RequestValidationError)
    async def error_datos(request: Request, e: RequestValidationError) -> Response:
        return pagina_error(request, 422, _("Algo no es válido"), _("Falta algún dato o no tiene el formato que toca."), jsonable_encoder(e.errors()))

    @app.exception_handler(OverflowError)
    async def error_numero(request: Request, e: OverflowError) -> Response:
        """Un identificador que no cabe en la base (más de 64 bits) no es de nada que exista."""
        if "SQLite" not in str(e):
            raise e
        return await error_http(request, StarletteHTTPException(404))

    @app.exception_handler(Exception)
    async def error_interno(request: Request, e: Exception) -> Response:  # la traza va al registro igual que antes
        return pagina_error(request, 500, _("Algo ha fallado"), _("Es un error de moooney, no tuyo: el detalle está en el registro."), "Internal Server Error")

    if creds or proxy_auth:
        fallos: dict[str, list[float]] = {}
        fallos_lock = threading.Lock()
        cerradas = auth.Cerradas(settings.paths.db_path.parent / auth.CERRADAS)
        usados: dict[str, int] = {}  # {usuario: paso del último código aceptado}

        def bloqueado(ip: str, now: float) -> bool:
            with fallos_lock:
                recientes = [t for t in fallos.get(ip, []) if now - t < LOGIN_WINDOW]
                if recientes:
                    fallos[ip] = recientes
                else:
                    fallos.pop(ip, None)
                return len(recientes) >= LOGIN_MAX_FAILS

        def con_sesion(request: Request) -> bool:
            token = request.cookies.get(auth.COOKIE)
            return token not in cerradas and any(auth.valid_token(c, token) for c in creds)

        @app.middleware("http")
        async def require_login(request: Request, call_next):
            path = request.url.path
            if path == "/login" and request.method == "POST" and not 0 <= int(request.headers.get("content-length", -1)) <= LOGIN_MAX_BYTES:
                # antes de leerlo: sin contraseña, un fichero de varios GB aquí llenaba el disco
                return Response("Petición demasiado grande", status_code=413, media_type="text/plain")
            if (path in ("/login", "/health", "/sw.js") or path.startswith(("/static/", "/api/"))
                    or con_sesion(request)
                    or (proxy_auth and auth.forwarded_user(request.headers,
                                                           request.client.host if request.client else ""))):
                return await call_next(request)  # /api/ exige su propio token en la ruta
            if not creds:
                return Response("Entra por el proxy de inicio de sesión", status_code=401, media_type="text/plain")
            hx = request.headers.get("hx-request")
            # tras entrar se vuelve a la página pedida; si htmx solo pedía un trozo, a la que se estaba viendo
            vuelta = urlsplit(request.headers.get("hx-current-url", "")) if hx and not request.headers.get("hx-boosted") else request.url
            target = "/login"
            if (hx or request.method == "GET") and vuelta.path not in ("", "/"):
                target += "?next=" + quote(vuelta.path + ("?" + vuelta.query if vuelta.query else ""), safe="")
            if hx:  # htmx no sigue un 303 fuera del trozo que pidió: se le manda ir
                return Response(status_code=401, headers={"HX-Redirect": target})
            return RedirectResponse(target, status_code=303)

        @app.get("/login", response_class=HTMLResponse)
        def login_page(request: Request, next: str = "/") -> Response:
            if not creds:
                return Response("Entra por el proxy de inicio de sesión", status_code=401, media_type="text/plain")
            if con_sesion(request):
                return RedirectResponse(auth.safe_next(next), status_code=303)
            return templates.TemplateResponse(request, "login.html", {"next": auth.safe_next(next), "error": False,
                                                                      "totp": auth.totp_secret() is not None})

        @app.post("/login")
        def login(request: Request, user: Annotated[str, Form()], password: Annotated[str, Form()],
                  next: Annotated[str, Form()] = "/", code: Annotated[str, Form()] = "") -> Response:
            totp = auth.totp_secret()
            ip, now = _client_ip(request), time.monotonic()
            cuenta = [c for c in creds if auth.check(c, user, password)]  # se prueban todas: no se filtra cuál existe
            # quien ya sabe la contraseña no puede ir probando códigos desde muchas direcciones: esos fallos cuentan por cuenta
            suya = f"código de {cuenta[0][0]}" if cuenta and totp else ip
            if bloqueado(ip, now) or bloqueado(suya, now):
                return templates.TemplateResponse(request, "login.html", {"next": auth.safe_next(next),
                                                  "error": _("Demasiados intentos. Espera 15 minutos."), "user": user,
                                                  "totp": totp is not None}, status_code=429)
            paso = auth.totp_ok(totp, code) if totp else None
            with fallos_lock:
                vale = bool(cuenta) and (not totp or paso is not None and paso > usados.get(cuenta[0][0], 0))
                if vale and totp:
                    usados[cuenta[0][0]] = paso
                elif not vale:
                    for quien in {ip, suya}:
                        fallos.setdefault(quien, []).append(now)
            if not vale:
                return templates.TemplateResponse(request, "login.html", {"next": auth.safe_next(next), "error": True, "user": user,
                                                                          "totp": totp is not None}, status_code=401)
            with fallos_lock:
                fallos.pop(ip, None)
                fallos.pop(suya, None)
            resp = RedirectResponse(auth.safe_next(next), status_code=303)
            resp.set_cookie(auth.COOKIE, auth.make_token(cuenta[0]), max_age=auth.DAYS * 86400, httponly=True,
                            samesite="lax",
                            secure=request.headers.get("x-forwarded-proto", request.url.scheme) == "https")
            return resp

        @app.post("/logout")
        def logout(request: Request) -> Response:
            if con_sesion(request):
                cerradas.cierra(request.cookies[auth.COOKIE])
            resp = RedirectResponse("/login", status_code=303)
            resp.delete_cookie(auth.COOKIE)
            return resp

    @app.middleware("http")
    async def cabeceras(request: Request, call_next):
        """La última que se añade es la de más afuera: también las lleva lo que contestan las otras sin llegar a la página."""
        resp = await call_next(request)
        resp.headers.setdefault("Content-Security-Policy", CSP)
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        resp.headers["X-Moooney-Version"] = APP_VERSION  # la app abierta en el móvil se recarga sola tras un despliegue
        if not request.url.path.startswith("/static/"):
            resp.headers.setdefault("Cache-Control", "no-store")  # tras «Salir», el botón atrás enseñaba la última página
        return resp

    _demo_cache: dict[str, Active] = {}
    _vacias: dict[Path, tuple[float, bool]] = {}  # {base: (hasta cuándo vale, resultado)}
    _clave: ContextVar[str] = ContextVar("cuentas", default=espacios.PRINCIPAL)

    def elige_moneda(request: Request) -> bool:
        """De qué moneda son las cuentas de esta petición: las de la página desde la que se pide (`X-Moneda`, en base.html) o, sin ella, las
        últimas que se miraron. False si pide unas que no hay: nunca se cambia por otras sin decirlo."""
        if force_demo or snapshot:
            return True
        abiertas = espacios.todos(state.settings)
        if pedida := request.headers.get("x-moneda") or request.query_params.get("moneda"):
            if (clave := espacios.busca(state.settings, pedida)) is None:
                return False
        elif (clave := request.cookies.get(MONEDA)) not in abiertas:
            clave = espacios.PRINCIPAL if len(abiertas) == 1 else next((c for c, s in abiertas.items() if not is_empty(s)), espacios.PRINCIPAL)
        _clave.set(clave)
        return True

    def aqui() -> Settings:
        """Las cuentas del usuario que está viendo, aunque estén vacías y la página enseñe la demo."""
        return state.settings if (clave := _clave.get()) == espacios.PRINCIPAL else espacios.de(state.settings, clave)

    def rutas(s: Settings) -> Paths:
        return Paths(state.paths.config_dir, s)

    def cambia_a(request: Request, clave: str, destino: str) -> Response:
        """Página entera: lo que se pida con la de antes delante iría a sus cuentas."""
        resp = Response(headers={"HX-Redirect": destino}) if request.headers.get("hx-request") else RedirectResponse(destino, status_code=303)
        resp.set_cookie(MONEDA, clave, samesite="lax")  # la escribe también base.html
        return resp

    def is_empty(s: Settings) -> bool:
        # una petición del resumen preguntaba tres veces (abrir la base y contar). «Hay datos» se recuerda 2 s;
        # «vacía» no, para que al importar desaparezca la demo en la siguiente página.
        base = s.paths.db_path
        hasta, vacia = _vacias.get(base, (0.0, True))
        if time.monotonic() >= hasta:
            vacia = _real_is_empty(s)
            _vacias[base] = 0.0 if vacia else time.monotonic() + 2.0, vacia
        return vacia

    def propone_idioma(request: Request) -> None:
        """Una instalación sin estrenar y sin idioma elegido se enseña en el del navegador. Queda guardado al hacer algo en ella, para que
        valga también en los trabajos, o cuando la vigilancia le mete datos."""
        if snapshot or os.environ.get(idioma.VARIABLE):
            return
        if is_empty(state.settings) and _sin_estrenar(state.settings):
            state.propuesto = idioma.del_navegador(request.headers.get("accept-language", "")) or state.propuesto
            guardar = request.method not in ("GET", "HEAD", "OPTIONS")
        else:
            guardar = True
        if state.propuesto:
            if guardar:
                guarda_ajuste(idioma.VARIABLE, state.propuesto)
            idioma.usa(state.propuesto)

    def sin_clave(request: Request) -> bool:
        """Se llega desde otros equipos y no pide contraseña. Por la dirección pedida, porque un contenedor siempre escucha en todas."""
        if creds or proxy_auth or snapshot:
            return False
        nombre = (urlsplit(f"//{request.headers.get('host', '')}").hostname or "").lower()
        try:
            local = ipaddress.ip_address(nombre).is_loopback
        except ValueError:
            local = nombre == "localhost" or nombre.endswith(".localhost")
        return state.en_red or not local

    templates.env.globals["sin_clave"] = sin_clave
    templates.env.globals["fichero_env"] = env_path.resolve()

    def deshacer(conn: sqlite3.Connection, key: str) -> None:
        a = active()
        service.undo_merchant_category(conn, taxonomy(), key, "", paths=a.paths, antes=state.antes.pop((a.settings.paths.db_path, key), None))

    def active() -> Active:
        """Datos del usuario si existen; si la base real está vacía, la demo (marcada como tal)."""
        if not state.force_demo:
            s = aqui()
            if not is_empty(s) or any(not is_empty(o) for o in espacios.todos(state.settings).values()):
                return Active(s, rutas(s), demo=False)
        codigo = idioma.actual()
        if codigo not in _demo_cache:
            sp = demo_settings_path(state.settings, state.paths.config_dir)
            _demo_cache[codigo] = Active(load_settings(sp), Paths(sp.parent), demo=True)
        return _demo_cache[codigo]

    def get_db() -> Iterator[sqlite3.Connection]:
        conn = memoria.abre(active().settings.paths.db_path)
        try:
            yield conn
        finally:
            conn.close()

    DB = Annotated[sqlite3.Connection, Depends(get_db)]

    def render(request: Request, conn: sqlite3.Connection, template: str, **ctx) -> HTMLResponse:
        section, section_tabs = section_of(request.url.path)
        base = {
            "request": request,
            "path": request.url.path,
            "section": section,
            "section_tabs": section_tabs,
            "months": queries.months_available(conn),
            "alerts_counts": queries.alerts_counts(conn),
            "merchants_counts": queries.merchants_summary(conn),
            "as_of": periods.as_of_date(conn),
            "job_running": state.jobs.current(),
            "job_latest": state.jobs.latest(),
            "offline": offline_enabled(),
            "pais": pais.guardado(conn),
            "demo_mode": active().demo,
            "excel_dir": aqui().paths.excel_dir,
            "clave_moneda": _clave.get(), "monedas_abiertas": monedas_abiertas(),
            "misma_pagina": request.url.path if request.url.path in RUTAS else "/",  # al cambiar de moneda
        }
        return templates.TemplateResponse(request, template, {**base, **ctx})

    def monedas_abiertas() -> dict[str, monedas.Moneda]:
        """Entre las que se puede elegir: las que tienen movimientos y la que se está viendo. Vacío si no hay más que una."""
        abiertas = {} if force_demo or snapshot else espacios.todos(state.settings)
        if len(abiertas) < 2:
            return {}
        con_algo = {c: monedas.MONEDAS[espacios.codigo(s)] for c, s in abiertas.items() if c == _clave.get() or not is_empty(s)}
        return con_algo if len(con_algo) > 1 else {}

    @app.get("/moneda/{clave}")
    def moneda_ver(request: Request, clave: str, next: str = "/"):
        if clave not in espacios.todos(state.settings):
            raise HTTPException(status_code=404)
        return cambia_a(request, clave, auth.safe_next(next))

    @app.post("/moneda/{codigo}/abrir/{digest}")
    def moneda_abre(request: Request, codigo: str, digest: str):
        """Un extracto en otra moneda, que espera en estas cuentas, pasa a las de la suya. Si no las hay, se abren."""
        s = aqui()
        if (f := por_revisar(s.paths.excel_dir, digest)) is None:
            raise HTTPException(status_code=404, detail=_("Ese extracto ya no está. Súbelo otra vez."))
        if codigo not in monedas.MONEDAS:
            raise HTTPException(status_code=400)
        nombre, content = f.name.split("_", 1)[1], f.read_bytes()
        clave = espacios.abre(state.settings, codigo)
        d = espacios.todos(state.settings)[clave]
        with closing(repo.connect(d.paths.db_path)) as conn:
            r = save_upload(d.paths.excel_dir, nombre, content, d.profiles, conn)
        if d.paths.excel_dir != s.paths.excel_dir:
            descarta(s.paths.excel_dir, digest)
        if r.revisar and not r.otra:
            return cambia_a(request, clave, f"/pipeline/banco/{r.revisar}")
        aviso = "" if r.ok else f"{r.filename}: {r.message}"
        if r.ok:
            try:
                importa_subidos({clave: [f"{r.filename}: {r.message}"]})
            except RuntimeError as e:
                aviso = _("Extracto guardado, pero {motivo}. Cuando termine, pulsa «Importar».", motivo=e)
        state.compartido = aviso and f'<div class="notice warn">{html.escape(aviso)}</div>'
        return cambia_a(request, clave, "/pipeline")

    def taxonomy():
        return service.taxonomy_for(active().paths)

    def resolve_month(conn: sqlite3.Connection, month: str | None) -> str | None:
        as_of = periods.as_of_date(conn)
        if as_of is None:
            return None
        if not month or not re.fullmatch(r"\d{4}-\d{2}", month):
            return periods.month_of(as_of)
        # solo meses con datos: ni antes del primer movimiento ni después del último
        first = periods.first_date(conn) or as_of
        return min(max(month, periods.month_of(first)), periods.month_of(as_of))

    def month_nav(conn: sqlite3.Connection, month: str) -> dict:
        """Mes anterior y siguiente para las flechas; None donde ya no hay datos."""
        as_of = periods.as_of_date(conn)
        first = periods.first_date(conn) or as_of
        prev, nxt = periods.prev_month(month), periods.next_month(month)
        return {"prev_month": prev if prev >= periods.month_of(first) else None,
                "next_month": nxt if nxt <= periods.month_of(as_of) else None}

    def resolve_period(conn: sqlite3.Connection, *, period: str | None = None, month: str | None = None,
                       start: str | None = None, end: str | None = None) -> Period | None:
        """Periodo pedido en la URL, llevado a donde hay datos. Sin nada (o con basura), el último mes."""
        as_of = periods.as_of_date(conn)
        if as_of is None:
            return None
        first = periods.first_date(conn) or as_of
        p = periods.range_period(start, end) if start and end else periods.parse_period(period or month)
        if p is None or p.kind == "month":
            return periods.month_period(resolve_month(conn, p.key if p else None))
        if p.kind == "range":
            a, b = max(p.start, first), min(p.end, as_of)
            return periods.range_period(a, b) if a <= b else periods.month_period(periods.month_of(as_of))
        if p.end < first:
            return periods.period_containing(p.kind, first)
        return periods.period_containing(p.kind, as_of) if p.start > as_of else p

    def period_nav(conn: sqlite3.Connection, p: Period) -> dict:
        """Lo que pinta el selector de periodo: tipos, anterior y siguiente (None sin datos) y opciones."""
        as_of = periods.as_of_date(conn)
        first = periods.first_date(conn) or as_of

        def con_datos(x: Period) -> Period | None:
            return x if x.start <= as_of and x.end >= first else None

        anchor = min(p.end, as_of)
        months = queries.months_available(conn)
        options: list[Period] = []
        if p.kind != "range":
            keys = dict.fromkeys(periods.period_containing(p.kind, f"{m}-01").key for m in months)
            options = [periods.parse_period(k) for k in keys]
        libre = periods.range_period(max(p.start, first), anchor)
        return {
            "period": p, "kind": p.kind, "options": options, "first": first, "as_of": as_of,
            "prev": con_datos(periods.shift_period(p, -1)), "next": con_datos(periods.shift_period(p, 1)),
            "kinds": [("month", _("Mes"), period_url(periods.period_containing("month", anchor))),
                      ("quarter", _("Trimestre"), period_url(periods.period_containing("quarter", anchor))),
                      ("year", _("Año"), period_url(periods.period_containing("year", anchor))),
                      ("range", _("Rango"), period_url(libre))],
        }

    def today_pct(conn: sqlite3.Connection, month: str) -> float:
        """Porcentaje del mes transcurrido (100 si el mes ya está cerrado)."""
        as_of = periods.as_of_date(conn)
        if not as_of or periods.month_of(as_of) != month:
            return 100.0
        return int(as_of[8:10]) / periods.days_in_month(month) * 100.0

    # ---------- resumen ----------

    def sin_demo() -> dict:
        """Para las páginas del primer extracto: nada de la demo alrededor de lo que sube la persona."""
        return {"demo_mode": False, "as_of": None, "alerts_counts": {}, "merchants_counts": {}} if active().demo else {}

    @app.get("/", response_class=HTMLResponse)
    def dashboard(request: Request, conn: DB, month: str | None = None, period: str | None = None,
                  start: str | None = None, end: str | None = None, demo: int = 0):
        if active().demo and not state.force_demo and not (demo or request.query_params or request.cookies.get(VE_DEMO)):
            return render(request, conn, "bienvenida.html", carpeta=env_path.parent.resolve(),
                          section_tabs=[], **sin_demo())
        if demo:
            resp = RedirectResponse("/", status_code=303)
            resp.set_cookie(VE_DEMO, "1", httponly=True, samesite="lax")  # de sesión: al volver otro día se empieza por el principio
            return resp
        p = resolve_period(conn, period=period, month=month, start=start, end=end)
        if p is None:
            return render(request, conn, "empty.html")
        if p.kind != "month":  # trimestre, año o rango: totales del periodo frente al anterior
            ps = period_mod.period_summary(conn, p)
            pnav = period_nav(conn, p)
            caro = build_report(conn, ps.costliest.month) if ps and ps.costliest else None  # lo mismo que dice el Resumen de ese mes
            return render(request, conn, "period.html", p=p, pnav=pnav, ps=ps, sin_categoria=score_mod.sin_categoria(conn, p.start, p.end),
                          bars=period_bars(conn, p, pnav["as_of"], pnav["first"]) if ps else None,
                          explorer=period_explorer(conn, p, ps) if ps else None,
                          encarece=caro and lo_que_mas_sube(caro, queries.cambio_del_mes(conn, caro)[0]),
                          sin_comparar=ps and any(c.moved for c in ps.categories),
                          flujo=ps and graficos.flujo(
                              queries.income_sources(conn, ps.start, ps.cutoff),
                              [{"nombre": c.category, "importe": c.amount, "antes": c.prev,
                                "cambio": None if c.prev is None else redondea(c.amount) - redondea(c.prev)} for c in ps.categories],
                              ps.totals.investment),
                          **(curva_saldo(conn, ps.start, ps.cutoff) if ps else {}))
        m = p.key
        service.refresh_alerts(conn, active().paths)  # también los recurrentes
        insights, report = insights_mod.build_insights(conn, m)
        first, hoy = periods.first_date(conn), periods.month_of(report.as_of)
        pendientes = alerts_mod.pending_alerts(conn)
        if m != hoy:  # un mes pasado enseña solo lo suyo: lo de ahora va en «Lo que viene» y en Avisos
            insights = [i for i in insights if i.kind not in advice.DE_HOY]
            pendientes = [a for a in pendientes if a["date"][:7] == m]
        fme_bars = forecast_mod.forecast_month_end(conn, report.as_of, first=first)  # en las barras, aunque se esté viendo otro mes
        fme = fme_bars if m == hoy else None
        start, end = periods.month_bounds(m)
        bars = month_bars(conn, m, report, fme_bars, report.as_of, first)
        cambios, frente_a = queries.cambio_del_mes(conn, report)
        return render(
            request, conn, "dashboard.html",
            month=m, pnav=period_nav(conn, p), sin_categoria=score_mod.sin_categoria(conn, start, end),
            viene=lo_que_viene(conn, report.as_of, fme_bars, first),
            report=report,
            explorer={**month_explorer(conn, m, report.as_of),
                      "cats": [c.category for c in report.categories if c.amount > 0]},
            flujo=graficos.flujo(
                queries.income_sources(conn, start, end),
                [{"nombre": c.category, "importe": c.amount, "fijo": redondea(c.fixed_amount), "cambio": cambios.get(c.category)}
                 for c in report.categories],
                report.summary.investment),
            frente_a=frente_a,
            sin_comparar=frente_a and any(c.category not in cambios for c in report.categories),
            mirar=recordatorio(report.as_of, demo=active().demo)
            + para_mirar(pendientes, insights, queries.merchants_summary(conn)["dudosas"]),
            fme=fme, es_actual=m == hoy, balance=forecast_mod.last_balance(conn),
            saldos=[(a["account"], v) for a in repo.accounts(conn)
                    if (v := forecast_mod.account_balance(conn, a["account"])) is not None],  # las tarjetas no traen saldo
            **curva_saldo(conn, start, end, report.as_of if m == hoy else None, first),
            verdict=build_verdict(report.summary, lo_que_mas_sube(report, cambios), day=int(report.as_of[8:10]), forecast=fme),
            day=int(report.as_of[8:10]), days_in_month=periods.days_in_month(m),
            bars=bars,
        )

    # ---------- tendencias y previsión ----------

    @app.get("/year")
    def year_page(conn: DB, year: int | None = None):
        """Dirección antigua de la página «Año»: ahora es un periodo más del resumen."""
        p = resolve_period(conn, period=str(year) if year else (periods.as_of_date(conn) or "")[:4])
        return RedirectResponse(period_url(p) if p else "/", status_code=307)

    @app.get("/trends", response_class=HTMLResponse)
    def trends(request: Request, conn: DB, category: str | None = None):
        as_of = periods.as_of_date(conn)
        if as_of is None:
            return render(request, conn, "empty.html")
        service.refresh_recurring(conn)
        first = periods.first_date(conn)
        month = periods.month_of(as_of)
        months12 = [*periods.last_n_months(month, 11), month]
        series = queries.category_series(conn, months12)
        categories = list(series) or ["Otros"]
        tr = queries.trends_analysis(conn, as_of, first)
        if category not in series:  # sin pedir ninguna, la que más está cambiando: la del titular de la tarjeta
            category = next((t.name for t in trends_mod.cambian(tr["trends"]) if t.name in series), categories[0])
        values = series.get(category, [0.0] * 12)
        # las medias van con los 12 últimos completos (el mes en curso, a medias, las bajaba); el mapa enseña esos y, marcado, el que esté a medias
        meses_mapa = [mm for mm in periods.last_n_months(periods.next_month(month), 13) if mm >= periods.month_of(first)]
        llenos = periods.full_months(conn, as_of, first)
        # media de 3 meses, solo donde los tres están completos: con el mes a medias caía, y los dos primeros eran de uno y de dos
        meses14 = [*periods.last_n_months(month, 13), month]
        v14 = queries.category_series(conn, meses14).get(category, [0.0] * 14)
        avg = [sum(v14[i - 2: i + 1]) / 3 if llenos.issuperset(meses14[i - 2: i + 1]) else None for i in range(2, 14)]
        completos = [mm for mm in meses_mapa if mm in llenos][-12:]
        if month in completos:
            meses_mapa = meses_mapa[-12:]
        table = []
        for c, vals in queries.category_series(conn, meses_mapa).items():
            last3 = [v for mm, v in zip(meses_mapa, vals, strict=True) if mm in completos][-3:]
            table.append((c, vals, sum(last3) / len(last3) if last3 else 0.0))
        max_cell = max((v for _, vals, _ in table for v in vals), default=1.0) or 1.0
        flows = monthly_series(conn, month, 12, as_of=as_of, first=first)
        solv = score_mod.score(conn, as_of, first)
        track = forecast_mod.savings_track(conn, as_of, first=first)
        return render(
            request, conn, "trends.html", as_of=as_of, category=category, categories=categories,
            solv=solv, solv_hist=score_mod.history(conn, as_of, first),
            solv_faltan=None if solv else score_mod.faltan(conn, as_of, first),
            tr=tr, cat_trend=next((t for t in tr["trends"] if t.name == category), None), describe=trends_mod.describe, mini=graficos.mini,
            lectura=md_html(trends_mod.en_markdown(trends_mod.frases(tr["total"], tr["trends"]))) if tr["total"] else "",
            months12=months12, meses_mapa=meses_mapa, completos=completos, cat_values=values, cat_avg=avg, table=table, max_cell=max_cell,
            share=insights_mod.spend_share(conn, completos),
            fme=forecast_mod.forecast_month_end(conn, as_of, first=first),
            flows={"months": [s.month for s in flows], "ingresos": [round(s.income, 2) for s in flows],
                   "gastos": [round(s.expenses, 2) for s in flows], "ahorro": [round(s.net, 2) for s in flows]},
            runway=forecast_mod.runway_months(conn, as_of, first=first),
            balance=forecast_mod.last_balance(conn),
            track=track, frase_ahorro=trends_mod.frase_ahorro(track),
            cat_pedida=bool(request.query_params.get("category")),  # con categoría pedida, su gráfica se abre
        )

    # ---------- inversiones ----------

    @app.get("/investments", response_class=HTMLResponse)
    def investments_page(request: Request, conn: DB, notice: str | None = None, kind: str | None = None):
        as_of = periods.as_of_date(conn)
        inf = inv_mod.informe(conn, inv_mod.dia_valor(conn, as_of)) if as_of else None
        track = forecast_mod.savings_track(conn, as_of, first=periods.first_date(conn), inf=inf) if as_of else None
        return render(request, conn, "investments.html", inf=inf, claves=inv_mod.claves(conn), notice=notice,
                      notice_kind=kind, track=track, balance=forecast_mod.last_balance(conn), sin_ipc=pais.sin_ipc(conn), redondea=redondea)

    def inv_back(texto: str, kind: str = "ok") -> RedirectResponse:
        return RedirectResponse(f"/investments?{urlencode({'notice': texto, 'kind': kind})}", status_code=303)

    def inv_refresh(conn: sqlite3.Connection, hecho: str) -> RedirectResponse:
        with markets.Mercados(conn) as web:
            fallos = inv_mod.refresca(conn, web)
        if fallos:
            return inv_back(_("{hecho} No se han podido bajar {fallos}: prueba más tarde.", hecho=hecho, fallos=_(" ni ").join(fallos)), "warn")
        return inv_back(hecho)

    @app.post("/investments/discover", response_class=HTMLResponse)
    def investments_discover(request: Request):
        db_path = active().settings.paths.db_path

        def busca(log) -> None:
            conn = repo.connect(db_path)
            try:
                with markets.Mercados(conn) as web:
                    n = inv_mod.descubre(conn, log, web)
                if n:
                    log.fin = _("Confirma en la lista cuál es la tuya.")
                elif any(c.state is None and not c.ahorro for c in inv_mod.claves(conn)):
                    log.fin = _("Pero no se ha podido consultar todo: vuelve a intentarlo más tarde.")
                else:
                    log.fin = _("No ha aparecido ninguna por su nombre: pon su código en la lista.")
            finally:
                conn.close()
        try:
            job = state.jobs.start(N_("Buscar qué inversiones son"), busca, seguir=(N_("Ver la lista"), "/investments#inv-list"), de=[_clave.get()])
        except RuntimeError as e:
            return aviso_malo(_("{motivo}. Espera a que termine.", motivo=mayuscula(str(e))))
        return job_panel(request, job, started=True)

    @app.post("/investments/confirm")
    def investments_confirm(conn: DB, key: Annotated[str, Form()], ref: Annotated[str, Form()]):
        if not inv_mod.confirma(conn, key, ref):
            raise HTTPException(status_code=404)
        return inv_refresh(conn, _("Inversión confirmada."))

    @app.post("/investments/code")
    def investments_code(conn: DB, key: Annotated[str, Form()], code: Annotated[str, Form()]):
        if key not in {c.key for c in inv_mod.claves(conn)}:
            raise HTTPException(status_code=404)
        limpio = markets.normaliza_codigo(code)
        if limpio is None:
            return inv_back(_("Eso no parece un código: revisa que no baile ninguna cifra. Un ISIN tiene 12 caracteres"
                              " (ES0123456784) y un plan de pensiones es una N con números (N1234)."), "warn")
        try:
            with markets.Mercados(conn) as web:
                n = inv_mod.propone_codigo(conn, key, limpio, web)
        except ProviderError:  # el detalle queda en web_calls
            return inv_back(_("No se ha podido buscar {código}: la web de fondos no responde. Prueba más tarde.", código=limpio), "warn")
        if not n:
            return inv_back(_("No aparece {código} con precio en {moneda}. Revisa el código.", código=limpio, moneda=monedas.nombre(monedas.actual())), "warn")
        return inv_back(_("Encontrada: confirma abajo que es la tuya."))

    @app.post("/investments/ignore")
    def investments_ignore(conn: DB, key: Annotated[str, Form()]):
        if key not in {c.key for c in inv_mod.claves(conn)}:
            raise HTTPException(status_code=404)
        inv_mod.ignora(conn, key)
        return RedirectResponse("/investments", status_code=303)

    @app.post("/investments/kind")
    def investments_kind(conn: DB, key: Annotated[str, Form()], ahorro: Annotated[bool, Form()]):
        if key not in {c.key for c in inv_mod.claves(conn)}:
            raise HTTPException(status_code=404)
        inv_mod.olvida(conn, key)
        service.set_merchant_category(conn, taxonomy(), key, "Ahorro e inversion", "investment",
                                      inv_mod.AHORRO if ahorro else "fondos")
        return inv_back(_("Apuntado como ahorro: no cuenta como rentabilidad.") if ahorro else _("Vuelve a contar como inversión."))

    @app.post("/investments/today")
    def investments_today(conn: DB, aparte: Annotated[str, Form()] = "", sin_precio: Annotated[str, Form()] = "",
                          ref: Annotated[list[str], Form()] = [], vale: Annotated[list[str], Form()] = []):  # noqa: B006
        """`ref` y `vale` van por parejas: cada fondo y lo que dice el banco que vale."""
        try:
            v = [float(x) if x.strip() else None for x in (aparte, sin_precio, *vale)]
        except ValueError:
            v = [-1.0]
        conocidos = {r[0] for r in conn.execute("SELECT ref FROM investments WHERE state = 'confirmada'")}
        if len(ref) != len(vale) or not conocidos.issuperset(ref):
            raise HTTPException(status_code=400)
        if any(x is not None and not 0 <= x < float("inf") for x in v):
            return inv_back(_("Tiene que ser una cantidad de cero o más."), "warn")
        inv_mod.apunta(conn, "aparte", v[0])
        inv_mod.apunta(conn, "sin_precio", v[1])
        for f, euros in zip(ref, v[2:], strict=True):
            inv_mod.apunta_valor(conn, f, euros)
        return inv_back(_("Apuntado. Lo que se mueva desde mañana suma y resta solo."))

    @app.post("/investments/forget")
    def investments_forget(conn: DB, key: Annotated[str, Form()]):
        inv_mod.olvida(conn, key)
        return RedirectResponse("/investments", status_code=303)

    @app.post("/investments/refresh")
    def investments_refresh(conn: DB):
        return inv_refresh(conn, _("Precios e IPC al día."))

    # ---------- movimientos ----------

    def tx_period(conn: sqlite3.Connection, period: str | None, month: str | None, start: str | None,
                  end: str | None) -> Period | None:
        """Filtro de fechas de Movimientos: un rango (desde, hasta o los dos) o la clave de un mes, trimestre o año.
        `month` admite cualquier clave de periodo: es el nombre que ya llevan los enlaces de toda la web."""
        if start or end:  # con un solo extremo, desde el primer movimiento o hasta hoy
            hoy = date.today().isoformat()
            return periods.range_period(start or min(periods.first_date(conn) or end, end), end or max(hoy, start))
        return periods.parse_period(period or month)

    def tx_dates(p: Period | None) -> tuple[str, str] | None:
        return (p.start, p.end) if p and p.kind != "month" else None

    @app.get("/transactions", response_class=HTMLResponse)
    def transactions(request: Request, conn: DB, month: str | None = None, category: str | None = None,
                     flow: str | None = None, key: str | None = None, q: str | None = None,
                     account: str | None = None, page: int = 1, undo: int = 0, tx: int = 0,
                     period: str | None = None, start: str | None = None, end: str | None = None,
                     group: str | None = None):
        # «Deshacer» del toast de una corrección: vuelve la clasificación de la clave y se avisa.
        # La redirección (303) evita que un F5 del aviso vuelva a deshacer.
        if undo and not _enlace_propio(request):  # una imagen en otra web borraba correcciones
            undo = 0
        if undo and tx:
            repo.clear_override(conn, tx)
            return RedirectResponse(f"/transactions?key={quote(key or '')}&deshecho=uno", status_code=303)
        if undo and key:
            try:
                deshacer(conn, key)
                return RedirectResponse(f"/transactions?key={quote(key)}&deshecho=1", status_code=303)
            except ValueError:
                return RedirectResponse(f"/transactions?key={quote(key)}", status_code=303)
        p = tx_period(conn, period, month, start, end)
        filters = {"month": p.key if p and p.kind == "month" else None, "dates": tx_dates(p),
                   "category": category or None, "flow": flow or None,
                   "key": key or None, "q": q or None, "account": account or None}
        # «por día» (la de siempre, paginada por filas) o «por categoría»: esta agrupa el conjunto
        # entero del filtro, con un avance de filas por grupo y enlace al filtro de cada categoría.
        group_mode = "cat" if group == "cat" and not category else "day"  # con una sola categoría no hay nada que agrupar
        colors = cat_colors(taxonomy())
        if group_mode == "cat":
            pg = None
            groups = group_by_category(queries.transactions_all(conn, desc=True, **filters), colors)
        else:
            pg = queries.transactions_page(conn, page=page, **filters)
            groups = group_by_day(pg.rows, queries.day_totals(conn, pg.rows, **filters))
        visibles = [t for g in groups for t in g["rows"]]
        notas = {t["id"]: repo.clave_nota(t["concept"], t["amount"]) for t in visibles}
        cuantos = repo.misma_nota(conn, {n for n in notas.values() if n})
        months = queries.months_available(conn)
        aqui = request.url.remove_query_params("deshecho")  # al repintar tras otra corrección, ese aviso ya no es verdad
        month_val = p.key if p and p.kind != "range" else ""
        start_val = (start or "") if not p or p.kind == "range" else ""
        end_val = (end or "") if not p or p.kind == "range" else ""
        base_params = {
            "month": month_val, "start": start_val, "end": end_val,
            "category": category or "", "flow": flow or "", "q": q or "",
            "key": key or "", "account": account or "",
            "group": "cat" if group_mode == "cat" else "",
        }

        def tx_url(path: str = "/transactions", **overrides) -> str:
            params = {**base_params, **overrides}
            qs = urlencode([(k, v) for k, v in params.items() if v != ""])
            return f"{path}?{qs}" if qs else path

        return render(
            request, conn, "transactions.html", page=pg, groups=groups, group_mode=group_mode,
            cat_colors=colors, category=category or "", tx_url=tx_url,
            deshecho=request.query_params.get("deshecho", ""),
            month=month_val, period=p,
            start=start_val,
            end=end_val,
            quarters=list(dict.fromkeys(periods.period_containing("quarter", f"{m}-01").key for m in months)),
            years=list(dict.fromkeys(m[:4] for m in months)),
            next_url=aqui.path + ("?" + aqui.query if aqui.query else ""),
            flow=flow or "", key=key or "", q=q or "", account=account or "",
            totals=queries.transactions_totals(conn, **filters), taxonomy=taxonomy(),
            accounts=repo.accounts(conn),
            removed=repo.removed_transactions(conn),
            con_su_nota={i: len(cuantos[n]) for i, n in notas.items() if n},
            dup_groups=queries.duplicados_por_ver(conn),
        )

    # Lo que cambia movimientos avisa con este evento y la página vuelve a pedir su lista y su cabecera (el elemento
    # oculto de transactions.html y duplicates.html). Va al body: la fila que lo pidió puede haberse repintado ya.
    TX_CHANGED = {"HX-Trigger": '{"tx-changed": {"target": "body"}}'}

    def tx_changed(aviso: str) -> Response:
        return Response(status_code=204, headers={**TX_CHANGED, "X-Toast": cabecera(aviso)})

    @app.get("/transactions/duplicates", response_class=HTMLResponse)
    def duplicates_page(request: Request, conn: DB):
        """Posibles duplicados: grupos de movimientos iguales y cercanos, con el veredicto del modelo."""
        groups = duplicates_mod.candidates(conn)
        return render(
            request, conn, "duplicates.html", groups=groups, window=duplicates_mod.WINDOW_DAYS,
            likely=[g for g in groups if g.verdict in ("duplicado", "dudoso")],
            unreviewed=[g for g in groups if g.verdict is None],
            normal=[g for g in groups if g.verdict == "normal"],
            pending=sum(g.verdict is None for g in groups), **chat_ctx())

    @app.post("/transactions/duplicates/dismiss")
    def duplicates_dismiss(conn: DB, ids: Annotated[str, Form()] = ""):
        if not duplicates_mod.dismiss(conn, ids, now=datetime.now().isoformat(timespec="seconds")):
            raise HTTPException(status_code=404, detail=_("grupo no encontrado"))
        return tx_changed(_("Descartado: no es un duplicado."))

    @app.post("/transactions/{tx_id}/category")
    def tx_set_category(conn: DB, tx_id: int, category: Annotated[str, Form()], nota: Annotated[bool, Form()] = False):
        """Corrige un solo movimiento (o los Bizum con su misma nota): el comercio y sus demás movimientos se quedan como están."""
        try:
            n = service.set_transaction_category(conn, taxonomy(), tx_id, category, con_su_nota=nota)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from None
        if not n:
            raise HTTPException(status_code=404, detail=_("movimiento no encontrado"))
        hecho = ngettext("Corregido solo este movimiento.", "Corregidos {n} movimientos con la misma nota.", n)
        clave = conn.execute("SELECT concept_clean FROM transactions WHERE id = ?", (tx_id,)).fetchone()[0] or ""
        return tx_changed(f'{hecho} <a href="/transactions?key={quote(clave)}&amp;tx={tx_id}&amp;undo=1">{_("Deshacer")}</a>')

    @app.post("/transactions/{tx_id}/category/undo")
    def tx_undo_category(conn: DB, tx_id: int):
        n = repo.clear_override(conn, tx_id)
        if not n:
            raise HTTPException(status_code=404, detail=_("movimiento no encontrado"))
        return tx_changed(ngettext("Vuelve a la categoría de su comercio.", "{n} movimientos vuelven a la categoría de su comercio.", n))

    @app.post("/transactions/{tx_id}/remove")
    def tx_remove(conn: DB, tx_id: int, reason: Annotated[str, Form()] = ""):
        """Aparta un movimiento (borrado o duplicado): deja de contar y no vuelve al reimportar."""
        if reason not in repo.REMOVE_REASONS:
            raise HTTPException(status_code=400, detail=_("motivo no válido"))
        if not repo.remove_transaction(conn, tx_id, reason, now=datetime.now().isoformat(timespec="seconds")):
            raise HTTPException(status_code=404, detail=_("movimiento no encontrado"))
        return tx_changed(_("Apartado: ya no cuenta. Se puede restaurar al final de Movimientos."))

    @app.post("/transactions/removed/{removed_id}/restore")
    def tx_restore(conn: DB, removed_id: int):
        if not repo.restore_transaction(conn, removed_id):
            raise HTTPException(status_code=404, detail=_("movimiento no encontrado"))
        return tx_changed(_("Restaurado: vuelve a contar."))

    @app.get("/transactions/firefly-importer.json")
    def firefly_importer():
        """Configuraci\u00f3n del Firefly III Data Importer para el CSV exportado (ver export.py)."""
        import json

        from moooney.export import FIREFLY_IMPORTER

        return Response(json.dumps(FIREFLY_IMPORTER, indent=1), media_type="application/json",
                        headers={"Content-Disposition": 'attachment; filename="moooney-firefly-importer.json"'})

    @app.get("/transactions/export.{fmt}")
    def transactions_export(conn: DB, fmt: str, month: str | None = None, category: str | None = None,
                            flow: str | None = None, key: str | None = None, q: str | None = None,
                            account: str | None = None, period: str | None = None,
                            start: str | None = None, end: str | None = None):
        """Movimientos del filtro actual: CSV (separador ;, UTF-8 con BOM para Excel), QIF u OFX."""
        from moooney.export import transactions_ofx, transactions_qif

        formatos = {"csv": (transactions_csv, "text/csv", "\ufeff"), "qif": (transactions_qif, "application/qif", ""),
                    "ofx": (transactions_ofx, "application/x-ofx", "")}
        if fmt not in formatos:
            raise HTTPException(status_code=404)
        fn, media, bom = formatos[fmt]
        p = tx_period(conn, period, month, start, end)
        texto, _n = fn(
            conn, month=p.key if p and p.kind == "month" else None, dates=tx_dates(p),
            category=category or None, flow=flow or None,
            key=key or None, q=q or None, account=account or None,
        )
        nombre = export_filename(month=p.key.replace("..", "-a-") if p else None, category=category or None, moneda=monedas.actual().codigo if monedas_abiertas() else None)
        return Response(
            content=bom + texto, media_type=f"{media}; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{nombre.removesuffix(".csv")}.{fmt}"'},
        )

    # ---------- comercios ----------

    @app.get("/merchants", response_class=HTMLResponse)
    def merchants(request: Request, conn: DB, mode: str = "dudosas", q: str | None = None,
                  category: str | None = None, page: int = 1, skip: str = "", queue: str = ""):
        pg = queries.merchants_page(conn, mode=mode, q=q or None, category=category or None, page=page)
        skipped = [s for s in skip.split("|") if s]
        todas = queries.merchants_page(conn, mode="dudosas", per_page=500).rows
        # La cola enseña por defecto solo las que importan: ≥ 2 movimientos o ≥ 30 €. La cola larga
        # de claves de un solo cargo pequeño se resume en euros y se puede abrir con ?queue=all.
        importantes, cola_larga = queries.split_queue(todas)
        queue_rows = todas if queue == "all" else importantes
        pending = [r for r in queue_rows if r["key"] not in skipped]
        sin_cat = conn.execute("SELECT COUNT(*) FROM transactions WHERE category IS NULL").fetchone()[0]
        tx = taxonomy()
        current = pending[0] if pending else None
        suggestions: list[str] = []
        if current:
            # la categoría actual (si no es Otros) y después las más frecuentes en tu memoria de comercios
            base = [current["category"]] if current["category"] != "Otros" else []
            frecuentes = [r["category"] for r in queries.frequent_categories(conn, limit=6)]
            if current["category"] is None:  # sin nada que confirmar: las de su signo, con las tuyas delante
                suyas = [c for c, spec in tx.categories.items() if spec.flow_type == current["flow_type"]]
                base, frecuentes = [c for c in frecuentes if c in suyas], suyas
            suggestions = [c for c in [*base, *frecuentes] if c in tx.categories and c != "Otros"]
            suggestions = list(dict.fromkeys(suggestions))[:3]
        return render(
            request, conn, "merchants.html", page=pg, mode=mode, q=q or "", category=category or "",
            summary=queries.merchants_summary(conn), taxonomy=tx, llm=service.llm_settings_or_none(active().paths),
            recent=queries.recent_for_key(conn, current["key"], limit=3) if current else [],
            open_table=bool(mode != "dudosas" or q or category or page > 1 or current is None),
            queue_current=current, queue_pos=len(queue_rows) - len(pending) + 1, queue_total=len(queue_rows),
            queue_suggestions=suggestions, skip=skip, queue_mode=queue,
            sin_cat=sin_cat, tail_n=len(cola_larga), tail_total=sum(abs(float(r["total"])) for r in cola_larga),
            web_rules=[{"rule": r, "how": how, "text": text} for r in web_rules.read(web_rules.path_for(active().paths.rules))
                       for how, text in [web_rules.describe(r.pattern)]],
            rule_msg=request.query_params.get("regla_ok", ""), rule_error=request.query_params.get("regla_error", ""),
        )

    def otras_cuentas() -> Iterator[sqlite3.Connection]:
        """Las reglas son comunes: lo que cambie una, en las cuentas de todas las monedas."""
        if active().demo:
            return
        for clave, s in espacios.todos(state.settings).items():
            if clave != _clave.get():
                with closing(repo.connect(s.paths.db_path)) as conn:
                    yield conn

    @app.get("/merchants/rules/preview", response_class=HTMLResponse)
    def rule_preview(request: Request, conn: DB, text: str = "", mode: str = "empieza"):
        ctx: dict = {"request": request, "text": text}
        try:
            ctx["pv"] = web_rules.preview(conn, web_rules.build_pattern(text, mode))
        except ValueError as e:
            ctx["error"] = mayuscula(str(e)) + "."
        return templates.TemplateResponse(request, "partials/rule_preview.html", ctx)

    @app.post("/merchants/rules")
    def rule_add(conn: DB, text: Annotated[str, Form()], mode: Annotated[str, Form()],
                 target: Annotated[str, Form()]):
        tx = taxonomy()
        category, _sep, sub = target.partition("|")
        try:
            if category not in tx.categories or sub not in tx.categories[category].subcategories:
                raise ValueError(_("elige una categoría de la lista"))
            rule = Rule(pattern=web_rules.build_pattern(text, mode), category=category, subcategory=sub,
                        flow_type=tx.default_flow_type(category))
        except ValueError as e:
            return RedirectResponse(f"/merchants?regla_error={quote(mayuscula(str(e)))}#tus-reglas", status_code=303)
        p = active().paths
        web_rules.add(web_rules.path_for(p.rules), rule)
        n = service.reapply_all_rules(conn, p)
        for otra in otras_cuentas():
            service.reapply_all_rules(otra, p)
        regla = " ".join(web_rules.describe(rule.pattern))
        msg = ngettext("Regla guardada: {regla} → {categoría}. {n} comercio actualizado al repasar todas tus reglas; los nuevos se categorizarán así al importar.",
                       "Regla guardada: {regla} → {categoría}. {n} comercios actualizados al repasar todas tus reglas; los nuevos se categorizarán así al importar.",
                       n, regla=regla, categoría=nombre_categoria(category))
        return RedirectResponse(f"/merchants?regla_ok={quote(msg)}#tus-reglas", status_code=303)

    @app.post("/merchants/rules/delete")
    def rule_delete(conn: DB, pattern: Annotated[str, Form()]):
        ok = web_rules.remove(web_rules.path_for(active().paths.rules), pattern)
        regla = " ".join(web_rules.describe(pattern))
        msg = _("Regla quitada: {regla}.", regla=regla) if ok else _("Esa regla ya no estaba.")
        n = service.unrule(conn, active().paths, pattern) if ok else 0
        for otra in otras_cuentas() if ok else ():
            service.unrule(otra, active().paths, pattern)
        if n:
            msg += ngettext(" {n} comercio que solo categorizaba ella queda sin categoría: para volver a categorizarlo, «Categorizar» en Importar.",
                            " {n} comercios que solo categorizaba ella quedan sin categoría: para volver a categorizarlos, «Categorizar» en Importar.", n)
        return RedirectResponse(f"/merchants?regla_ok={quote(msg)}#tus-reglas", status_code=303)

    @app.post("/merchants/{key:path}/category", response_class=HTMLResponse)
    def merchant_set_category(request: Request, conn: DB, key: str,
                              category: Annotated[list[str], Form()], flow_type: Annotated[str, Form()] = "",
                              subcategory: Annotated[str, Form()] = ""):
        # La cola de dudosas manda un hidden vacío y el botón pulsado: vale el último valor no vacío.
        chosen = next((c for c in reversed(category) if c), "")
        antes = repo.get_merchant(conn, key)
        try:
            n = service.set_merchant_category(conn, taxonomy(), key, chosen, flow_type or None, subcategory or None)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from None
        if antes is not None:
            state.antes[active().settings.paths.db_path, key] = dict(antes)
        row = queries.merchant_row(conn, key)
        resp = templates.TemplateResponse(
            request, "partials/merchant_row.html",
            {"request": request, "m": row, "taxonomy": taxonomy(), "saved": n},
        )
        # El toast ofrece deshacer: la corrección se puede quitar desde el mismo aviso.
        resp.headers.update({**TX_CHANGED, "X-Toast": _undo_toast(key, n)})
        return resp

    @app.post("/merchants/{key:path}/category/undo", response_class=HTMLResponse)
    def merchant_undo_category(request: Request, conn: DB, key: str):
        """Deshace la corrección manual de una clave (el aviso «Deshacer» del toast)."""
        try:
            deshacer(conn, key)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from None
        row = queries.merchant_row(conn, key)
        resp = templates.TemplateResponse(
            request, "partials/merchant_row.html",
            {"request": request, "m": row, "taxonomy": taxonomy(), "saved": 0},
        )
        resp.headers["X-Toast"] = cabecera(_("{comercio}: corrección deshecha", comercio=html.escape(key)))
        return resp

    # ---------- asistente ----------

    def chat_html(text: str) -> str:
        """Markdown del modelo a HTML, sin dejar pasar HTML propio de la respuesta."""
        # el modelo pega las listas al párrafo anterior y Markdown exige una línea en blanco antes
        text = re.sub(r"(?m)^(?!\s*(?:[-*+]|\d+\.) )(\S.*)\n(?=\s*(?:[-*+]|\d+\.) )", r"\1\n\n", visible(text))
        return md_html(text)

    def chat_ctx() -> dict:
        llm = service.llm_settings_or_none(active().paths)
        return {"has_llm": llm is not None and not offline_enabled(),
                "model_name": llm.models.get("redaccion", "—") if llm else "—"}

    @app.get("/chat", response_class=HTMLResponse)
    def chat_page(request: Request, conn: DB):
        msgs = [{"role": r["role"], "html": chat_html(r["content"]) if r["role"] == "assistant" and not r["error"]
                 else "", "text": r["content"], "error": bool(r["error"]),
                 "tools": (r["tools"] or "").split(",") if r["tools"] else []}
                for r in chat_agent.history(conn)]
        return render(request, conn, "chat.html", messages=msgs, suggestions=chat_agent.sugerencias(),
                      followups=chat_next_for(conn, ask=False), **chat_ctx())

    def chat_next(conn: sqlite3.Connection) -> list[str]:
        rows = chat_agent.history(conn)
        asked = [r["content"] for r in rows if r["role"] == "user"]
        # si la última respuesta no consultó nada, sigue valiendo el hilo de la última que sí
        tools = next((r["tools"].split(",") for r in reversed(rows) if r["role"] == "assistant" and r["tools"]), [])
        return chat_followups.followups(conn, tools, asked)

    # Sugerencias del modelo ligero para la última respuesta: se guardan para que recargar la página o
    # borrar lo escrito las recupere sin volver a llamar al modelo. Solo la última: la clave la identifica.
    next_cache: dict[tuple, list[str]] = {}

    def chat_next_for(conn: sqlite3.Connection, *, ask: bool) -> list[str]:
        rows = chat_agent.history(conn)
        last = rows[-1] if rows else None
        if last is None or last["role"] != "assistant" or last["error"]:
            return []
        key = (active().settings.paths.db_path, last["id"], last["created_at"])
        if key not in next_cache and ask:
            got = service.chat_suggest(conn, active().paths)
            if got:  # un fallo no se guarda: la próxima vez se vuelve a intentar
                next_cache.clear()
                next_cache[key] = got
        return next_cache.get(key) or chat_next(conn)

    @app.post("/chat/next", response_class=HTMLResponse)
    def chat_next_model(request: Request, conn: DB):
        """Las sugerencias del modelo ligero; si no responde, se quedan las deterministas. POST: otra web podía gastar el modelo con un enlace."""
        return templates.TemplateResponse(request, "partials/chat_next.html", {
            "followups": chat_next_for(conn, ask=True), **chat_ctx()})

    @app.post("/chat/complete", response_class=HTMLResponse)
    def chat_complete(request: Request, conn: DB, question: Annotated[str, Form()] = ""):
        """Formas de terminar lo que se está escribiendo, como botones bajo el chat. Sin propuestas (o con el
        campo vacío) vuelven las sugerencias para seguir la conversación."""
        opts = service.chat_complete(conn, active().paths, question)
        return templates.TemplateResponse(request, "partials/chat_next.html", {
            "followups": opts or chat_next_for(conn, ask=False), "typing": bool(opts), **chat_ctx()})

    @app.post("/chat", response_class=HTMLResponse)
    def chat_post(request: Request, conn: DB, question: Annotated[str, Form()] = ""):
        try:
            answer = service.chat_ask(conn, active().paths, question)
        except ValueError as e:
            return templates.TemplateResponse(request, "partials/chat_turn.html", {
                "question": None, "reply": {"error": True, "text": mayuscula(str(e)) + ".", "tools": []}})
        # si el modelo falla, se dejan las sugerencias que había: sirven para reintentar
        reply = {"error": bool(answer.error), "text": answer.error or answer.content,
                 "html": "" if answer.error else chat_html(answer.content),
                 "tools": list(dict.fromkeys(answer.tools_used))}
        return templates.TemplateResponse(request, "partials/chat_turn.html", {
            "question": " ".join(question.split()), "reply": reply, "oob": not answer.error,
            "followups": [] if answer.error else chat_next(conn), **chat_ctx()})

    @app.post("/chat/clear")
    def chat_clear(conn: DB):
        chat_agent.clear(conn)
        return RedirectResponse("/chat", status_code=303)

    # ---------- metas ----------

    def goals_context(request: Request, conn: sqlite3.Connection) -> dict:
        """Metas y simulador, la segunda mitad de la página Plan."""
        service.refresh_recurring(conn)
        base = goals_mod.baseline(conn)
        today = periods.as_of_date(conn) or date.today().isoformat()  # desde los datos, como el resto de la página
        goals = goals_mod.list_goals(conn)
        net = base.net if base else 0.0
        planned = [(g, goals_mod.plan(g, net, today)) for g in goals]
        sim = {"net": round(net, 2), "month": today[:7],
               "goals": [{"name": g.name, "missing": round(g.missing, 2)} for g in goals]}
        cut = [c for c in (base.categories if base else []) if c.category != trends_mod.SIN_CATEGORIA and c.variable >= monedas.umbral(5)]
        return dict(base=base, base_net=net, goals=planned, sim=sim, cut_categories=cut, this_month=f"{date.today():%Y-%m}", max_amount=monedas.umbral(goals_mod.MAX_AMOUNT),
                    goal_error=request.query_params.get("error", ""))

    @app.get("/goals")
    def goals_page():
        return RedirectResponse("/budgets#metas", status_code=303)

    def _goal_error(e: ValueError) -> RedirectResponse:
        return RedirectResponse(f"/budgets?error={quote(mayuscula(str(e)) + '.')}#metas", status_code=303)

    @app.post("/goals")
    def goal_add(conn: DB, name: Annotated[str, Form()], target: Annotated[float, Form()],
                 saved: Annotated[float, Form()] = 0.0, deadline: Annotated[str, Form()] = ""):
        try:
            goals_mod.add_goal(conn, name, target, saved, deadline or None)
        except ValueError as e:
            return _goal_error(e)
        return RedirectResponse("/budgets#metas", status_code=303)

    @app.post("/goals/{goal_id}/saved")
    def goal_saved(conn: DB, goal_id: int, saved: Annotated[float, Form()]):
        try:
            goals_mod.set_saved(conn, goal_id, saved)
        except ValueError as e:
            return _goal_error(e)
        return RedirectResponse("/budgets#metas", status_code=303)

    @app.post("/goals/{goal_id}/delete")
    def goal_delete(conn: DB, goal_id: int):
        goals_mod.delete_goal(conn, goal_id)
        return RedirectResponse("/budgets#metas", status_code=303)

    # ---------- recurrentes ----------

    @app.get("/api/summary")
    def api_summary(request: Request, conn: DB):
        """Agregados del mes para Home Assistant u otro panel, con `Authorization: Bearer MOOONEY_API_TOKEN`.
        Sin token configurado no existe. Solo totales: nada de movimientos, comercios ni saldo."""
        if not os.environ.get("MOOONEY_API_TOKEN"):
            raise HTTPException(status_code=404)
        if not auth.api_token_ok(request.headers.get("authorization")):
            return Response(status_code=401, headers={"WWW-Authenticate": "Bearer"})
        as_of = periods.as_of_date(conn)
        if as_of is None:
            return {"datos": False}
        m, first = periods.month_of(as_of), periods.first_date(conn)
        s = monthly_summary(conn, m, as_of=as_of, first=first)
        f = forecast_mod.forecast_month_end(conn, as_of, first=first)
        return {**({"moneda": monedas.actual().codigo} if monedas_abiertas() else {}), "datos": True, "mes": m, "datos_hasta": as_of, "ingresos": round(s.income, 2),
                "gastos": round(s.expenses, 2), "ahorro": round(s.net, 2),
                "prevision_gastos_fin_de_mes": round(f.expenses, 2) if f else round(s.expenses, 2) if s.full_month else None,
                "avisos_pendientes": len(alerts_mod.pending_alerts(conn))}

    @app.get("/sw.js", include_in_schema=False)
    def service_worker():
        # en la raíz para que su alcance sea toda la web (instalable en el móvil); no guarda nada en caché
        return Response((HERE / "static" / "sw.js").read_text(encoding="utf-8"), media_type="text/javascript")

    @app.post("/share")
    async def share_target(request: Request, files: Annotated[list[UploadFile] | None, File()] = None):
        """«Compartir» desde el móvil con moooney instalado: el Excel va a la carpeta y se importa."""
        for f in files or []:
            f.filename = excel_name(f.filename or "", await f.read(8))
            await f.seek(0)
        # lo que contestaría la subida normal (el trabajo en marcha o por qué no vale) se enseña al abrir Importar
        state.compartido = bytes((await pipeline_upload(request, files)).body).decode()
        return RedirectResponse("/pipeline", status_code=303)

    @app.get("/recurring.ics")
    def recurring_ics(conn: DB):
        """Próximos cargos e ingresos recurrentes como calendario: solo clave, importe y fecha prevista."""
        service.refresh_recurring(conn)
        body = service.recurring_calendar(load_recurring(conn, active_only=True), periods.as_of_date(conn),
                                         de=f" ({monedas.actual().codigo})" if monedas_abiertas() else "")
        return Response(body, media_type="text/calendar; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="moooney-recurrentes.ics"'})

    @app.get("/recurring")
    def recurring(all: int = 0):
        """Dirección antigua de «Recurrentes»: ahora es la segunda mitad de Avisos."""
        return RedirectResponse(f"/alerts{'?inactive=1' if all else ''}#recurrentes", status_code=303)

    def recurring_context(conn: sqlite3.Connection, inactive: int) -> dict:
        rows = load_recurring(conn, active_only=not inactive)
        as_of = periods.as_of_date(conn)
        calendar = forecast_mod.proximos(conn, as_of) if as_of else []
        balance = forecast_mod.last_balance(conn)  # None si el banco no exporta el saldo
        cargos = [r for r in calendar if r["flow_type"] != "income"]
        charges_total = -sum(r["amount_avg"] for r in cargos)
        return dict(rows_rec=rows, inactive=inactive, calendar=calendar, horizon=periods.add_days(as_of, 30) if as_of else None,
                    charges_total=charges_total, charges_n=sum(r.get("faltan", 1) for r in cargos), ya_tocaban=sum(r.get("faltan", 0) for r in cargos),
                    balance=balance, fijos=gastos_fijos(conn), as_of=as_of, price_up={p.key: p for p in detect_price_changes(conn)})

    # ---------- presupuestos ----------

    def budget_context(conn: sqlite3.Connection, m: str) -> dict:
        """Lo que pinta `partials/budgets.html`: cifras, tabla y formularios de los límites de un mes."""
        as_of = periods.as_of_date(conn)
        limits_cfg = budgets_mod.load_budgets_config(active().paths.budgets)
        rows = budgets_mod.budget_status(conn, m, budgets_mod.limits_for_month(conn, m, limits_cfg), as_of=as_of)
        return dict(
            month=m, rows=rows, has_config=bool(limits_cfg), open_month=periods.month_of(as_of), is_current=periods.month_of(as_of) == m,
            own_limits=bool(budgets_mod.limits_for_month(conn, m, {})),
            sin_limite=[c for c, spec in taxonomy().categories.items()
                        if spec.flow_type in ("expense", "card_settlement") and c not in limits_cfg],
            total_limit=sum(r.limit for r in rows), total_spent=sum(r.spent for r in rows),
            total_projected=sum(r.projected for r in rows) if rows and rows[0].projected is not None else None,  # todas o ninguna
            hay_meses=bool(periods.full_months(conn, as_of, periods.first_date(conn))),
            over_count=sum(1 for r in rows if (r.over_by or 0) > 0),
            today_pct=today_pct(conn, m), day=int(as_of[8:10]), days_in_month=periods.days_in_month(m),
        )

    @app.get("/budgets", response_class=HTMLResponse)
    def budgets(request: Request, conn: DB, month: str | None = None):
        m = resolve_month(conn, month)
        if m is None:
            return render(request, conn, "empty.html")
        return render(request, conn, "plan.html", **goals_context(request, conn), **month_nav(conn, m), **budget_context(conn, m))

    @app.post("/budgets/propose")
    def budgets_propose(conn: DB, months: Annotated[int, Form()] = 6, cut: Annotated[float, Form()] = 10.0):
        # el formulario pide el recorte en % (10); la analítica lo quiere en tanto por uno (0.10)
        hay = service.propose_and_save_budgets(conn, active().paths, months=months, cut=cut / 100.0)
        return RedirectResponse("/budgets" if hay else "/budgets?sin_propuesta=1", status_code=303)

    @app.post("/budgets/{category}", response_class=HTMLResponse)
    def budget_set(request: Request, conn: DB, category: str, amount: Annotated[str, Form()] = "", month: Annotated[str, Form()] = ""):
        """Devuelve el bloque entero: un límite cambia también las cifras de arriba, el orden y la lista de «Añadir»."""
        m = resolve_month(conn, None)
        try:
            valor = float(amount)
        except ValueError:
            valor = float("nan")  # vacío no es 0: set_budget lo rechaza con su mensaje
        try:
            if m is None or (month and month != m):
                raise ValueError(_("ese mes ya está cerrado: solo se cambian los límites del mes en curso"))
            service.set_budget(conn, active().paths, category, valor)
        except ValueError as e:
            error = f"{mayuscula(str(e))}."
            return HTMLResponse(html.escape(error), status_code=400,
                                headers={"X-Toast": cabecera(error)})
        return templates.TemplateResponse(request, "partials/budgets.html", {"saved": category, **budget_context(conn, m)})

    # ---------- alertas ----------

    @app.get("/alerts", response_class=HTMLResponse)
    def alerts(request: Request, conn: DB, all: int = 0, severity: str = "", inactive: int = 0):
        service.refresh_alerts(conn, active().paths)  # también los recurrentes
        if all:
            rows = conn.execute(
                "SELECT * FROM alerts ORDER BY acknowledged, CASE severity WHEN 'critical' THEN 0"
                " WHEN 'warning' THEN 1 ELSE 2 END, date DESC"
            ).fetchall()
        else:
            rows = alerts_mod.pending_alerts(conn)
        counts = {s: sum(1 for a in rows if a["severity"] == s) for s in ("critical", "warning", "info")}
        if severity:
            rows = [a for a in rows if a["severity"] == severity]
        groups: dict[str, list] = {}
        for a in rows:
            groups.setdefault(a["type"], []).append(a)
        return render(request, conn, "avisos.html", rows=rows, groups=groups, all=all, severity=severity,
                      counts=counts, total=sum(counts.values()), **recurring_context(conn, inactive))

    @app.post("/alerts/ack-all")
    def alerts_ack_all(conn: DB):
        alerts_mod.acknowledge(conn)
        return RedirectResponse("/alerts", status_code=303)

    @app.post("/alerts/{alert_id}/ack")
    def alert_ack(conn: DB, alert_id: int, all: int = 0, severity: str = "", inactive: int = 0):
        """Vuelve a la misma vista entera: cambian la lista, los contadores del menú y el «Nada pendiente»."""
        alerts_mod.acknowledge(conn, alert_id)
        return RedirectResponse("/alerts?" + urlencode({"all": all, "severity": severity, "inactive": inactive}), status_code=303)

    # ---------- informe ----------

    @app.get("/report", response_class=HTMLResponse)
    def report_page(request: Request, conn: DB, month: str | None = None):
        m = resolve_month(conn, month)
        if m is None:
            return render(request, conn, "empty.html")
        service.refresh_recurring(conn)
        return render(request, conn, "report.html", month=m, **month_nav(conn, m), informe=md_html(advice.informe(conn, m)))

    # ---------- pipeline ----------

    def pipeline_ctx(conn: sqlite3.Connection) -> dict:
        a = active()
        enr = service.enrichment_settings_or_none(a.paths)
        llm = service.llm_settings_or_none(a.paths)
        status = repo.get_status(conn)
        files = queries.excel_files(conn, aqui().paths.excel_dir)
        merchants = queries.merchants_summary(conn)
        return {
            "status": status, "files": files, "merchants": merchants, "enrichment": enr, "llm": llm,
            # importaciones y trabajos en una sola lista, lo último primero
            "historial": sorted([*((hora_local(i["imported_at"]), i, None) for i in queries.imports_history(conn)),
                                 *((j.started_at, None, j) for j in state.jobs.recent(_clave.get()))], key=lambda h: h[0], reverse=True),
            "demo": a.demo, "reset_word": _(CONFIRM_WORD),
            "backups": (copias := list_backups(aqui().paths.backups_dir)),
            "antes_de_actualizar": next((c for c in copias if c.reason == ANTES_DE_ACTUALIZAR), None),
            "bancos": [(h, p.banco or _("Banco sin nombre"), perfiles.compartible(p)) for h, p in (
                (r[0], perfiles.Perfil.model_validate_json(r[1])) for r in conn.execute("SELECT header, profile FROM bank_profiles"))],
            "repetidos": len(find_overlap_duplicates(conn)), "huecos": balance_gaps(conn),
        }

    @app.get("/pipeline", response_class=HTMLResponse)
    def pipeline(request: Request, conn: DB):
        compartido, state.compartido = state.compartido, ""
        return render(request, conn, "pipeline.html", compartido=compartido, **pipeline_ctx(conn))

    def aviso_malo(texto: str, antes: str = "") -> HTMLResponse:
        return HTMLResponse(f'{antes}<div class="notice warn">{html.escape(texto)}</div>')

    JOB_NAMES = {
        "ingest": N_("Importar extractos nuevos"),
        "categorize": N_("Categorizar pendientes"),
        "categorize-refresh": N_("Reaplicar reglas"),
        "categorize-rebuild": N_("Reconstruir claves"),
        "categorize-retry": N_("Reintentar dudosos con el modelo de decisión"),
        "second-opinion": N_("Segunda opinión del modelo de texto"),
        "fill-subcategories": N_("Rellenar subcategorías"),
        "review-duplicates": N_("Revisar posibles duplicados"),
        "enrich": N_("Consultar dudosos en Internet"),
        "alerts": N_("Recalcular recurrentes y avisos"),
        "repair": N_("Revisar extractos solapados"),
        "reset": N_("Empezar de cero"),
        "backup": N_("Copia de seguridad"),
    }

    DUDOSOS = (N_("Revisar comercios"), "/merchants?mode=dudosas")  # a dónde seguir tras un trabajo que clasifica comercios
    CLASIFICAN = {"categorize", "categorize-refresh", "categorize-rebuild", "categorize-retry", "second-opinion", "enrich"}

    def job_panel(request: Request, job, *, started: bool = False) -> HTMLResponse:
        """Tarjeta del trabajo. Avisa a la página por HX-Trigger: `job-started` al lanzarlo
        (aparece el indicador de la barra lateral) y `job-finished` en cuanto termina (la página
        recarga sus cifras sola, sin pulsar F5)."""
        resp = templates.TemplateResponse(request, "partials/job.html", {"request": request, "job": job})
        # uno muy corto puede haber terminado ya al lanzarlo: si no se dice aquí, la página no se entera
        if avisos := ["job-started"] * started + ["job-finished"] * (not job.running):
            resp.headers["HX-Trigger"] = ", ".join(avisos)
        return resp

    @app.post("/pipeline/jobs/{name}", response_class=HTMLResponse)
    def job_start(request: Request, name: str):
        if name not in JOB_NAMES:
            raise HTTPException(status_code=404)
        a = active()
        s, p = a.settings, a.paths
        real = aqui()  # la ingesta siempre carga los Excel del usuario en SU base
        fns = {
            "ingest": lambda log: service.job_ingest(real, log),
            "categorize": lambda log: service.job_categorize(s, p, log),
            "categorize-refresh": lambda log: service.job_categorize(s, p, log, refresh=True),
            "categorize-rebuild": lambda log: service.job_categorize(s, p, log, rebuild=True, refresh=True),
            "categorize-retry": lambda log: service.job_categorize(s, p, log, retry=True),
            "second-opinion": lambda log: service.job_categorize(s, p, log, second_opinion=True),
            "fill-subcategories": lambda log: service.job_categorize(s, p, log, fill_subs=True),
            "review-duplicates": lambda log: service.job_duplicates(s, p, log),
            "enrich": lambda log: service.job_enrich(s, p, log),
            "alerts": lambda log: service.job_alerts(s, p, log),
            "repair": lambda log: service.job_repair(real, s, p, log),
            "reset": lambda log: (service.job_reset(real, log), _vacias.pop(real.paths.db_path, None)),  # que salga la demo ya
            "backup": lambda log: service.job_backup(real, log),
        }
        if name == "reset" and request.headers.get("HX-Prompt", "").strip().upper() not in (CONFIRM_WORD, _(CONFIRM_WORD)):
            # Borrado sin vuelta atrás: hay que escribir la palabra, no basta con un clic.
            return aviso_malo(_("No se ha borrado nada: para confirmarlo hay que escribir {palabra}.", palabra=_(CONFIRM_WORD)))
        try:
            job = state.jobs.start(JOB_NAMES[name], fns[name], seguir=DUDOSOS if name in CLASIFICAN else None, de=[_clave.get()])
        except RuntimeError as e:
            return aviso_malo(_("{motivo}. Espera a que termine.", motivo=mayuscula(str(e))))
        return job_panel(request, job, started=True)

    @app.post("/pipeline/upload", response_class=HTMLResponse)
    async def pipeline_upload(request: Request, files: Annotated[list[UploadFile] | None, File()] = None):
        """Extractos subidos desde el navegador: van a la carpeta de entrada y se importan en el acto. Los de un banco nuevo esperan a
        que se confirme cómo se leen."""
        results: list[tuple[str, UploadResult]] = []  # con las cuentas a las que va cada uno
        for f in files or []:
            content = await f.read(MAX_BYTES + 1)
            # leer y validar el extracto es trabajo de CPU: en un hilo, para no parar el resto de la web
            results.append(await run_in_threadpool(guarda_subida, f.filename or "", content))
        if not results:
            return aviso_malo(_("No ha llegado ningún fichero."))
        def revisar(clave: str, digest: str) -> str:
            pagina = f"/pipeline/banco/{digest}"
            return pagina if clave == _clave.get() else f"/moneda/{clave}?next={pagina}"

        nuevos = [revisar(c, r.revisar) for c, r in results if r.revisar and not r.otra]
        rechazados = [f"{r.filename}: {r.message}" for _c, r in results if not r.ok and not r.revisar]
        guardados: dict[str, list[str]] = {}
        for c, r in results:
            if r.ok:
                guardados.setdefault(c, []).append(f"{r.filename}: {r.message}")
        aviso = "".join(
            f'<div class="notice">{_html(N_("<strong>{fichero}</strong> es de un banco que aún no conozco."), fichero=r.filename)} '
            f'<a class="btn small" href="{revisar(c, r.revisar)}">{_("Ver cómo lo leo")}</a></div>' for c, r in results if r.revisar and not r.otra)
        aviso += "".join(templates.get_template("partials/otra_moneda.html").render(fichero=r.filename, digest=r.revisar, otra=monedas.MONEDAS[r.otra], abierta=False, suelto=True)
                         for _c, r in results if r.otra)
        for c in guardados:
            if c != _clave.get():
                en = monedas.nombre(monedas.MONEDAS[espacios.codigo(espacios.todos(state.settings)[c])])
                aviso += f'<div class="notice">{escape(_("En {moneda}: va con tus cuentas en esa moneda.", moneda=en))}</div>'
        if rechazados:
            titulo = (_("No se ha guardado nada.") if len(rechazados) == len(results) else
                      ngettext("Un fichero no se ha guardado:", "{n} ficheros no se han guardado:", len(rechazados)))
            aviso += (f'<div class="notice crit"><strong>{titulo}</strong><ul>'
                      + "".join(f"<li>{html.escape(line)}</li>" for line in rechazados) + "</ul></div>")
        if not guardados:
            # uno solo y nuevo: directo a su página, sin un clic de más
            return HTMLResponse(aviso, headers={"HX-Redirect": nuevos[0]} if len(results) == len(nuevos) == 1 else {})
        try:
            job = importa_subidos(guardados, rechazados)
            job.aviso = aviso
        except RuntimeError as e:
            return aviso_malo(_("Ficheros guardados en la carpeta, pero {motivo}. Cuando termine, pulsa «Importar».", motivo=e), aviso)
        return job_panel(request, job, started=True)

    def guarda_subida(nombre: str, content: bytes) -> tuple[str, UploadResult]:
        """Como la ingesta, siempre a la carpeta y la base del usuario. Si es de otra moneda que ya tiene abierta, a las suyas."""
        def en(s: Settings) -> UploadResult:
            with closing(repo.connect(s.paths.db_path)) as conn:
                return save_upload(s.paths.excel_dir, nombre, content, s.profiles, conn)

        r = en(s := aqui())
        if r.otra and (clave := espacios.busca(s, r.otra)) is not None:
            descarta(s.paths.excel_dir, r.revisar)
            return clave, en(espacios.todos(s)[clave])
        return _clave.get(), r

    def importa_subidos(guardados: dict[str, list[str]], rechazados: Sequence[str] = ()):
        # siempre los del usuario: con su base aún vacía, los activos son los de la demo
        cuentas = [(s := espacios.todos(state.settings)[clave], rutas(s)) for clave in guardados]
        stages = [_("Subir"), _("Importar movimientos"), _("Categorizar"), _("Recalcular avisos")]

        def run(log):
            for line in [*(x for lineas in guardados.values() for x in lineas), *rechazados]:
                log(line)
            stage(log, stages[1])
            for s, _p in cuentas:
                service.job_ingest(s, log)
            stage(log, stages[2])
            for s, p in cuentas:
                service.job_categorize(s, p, log)
            stage(log, stages[3])
            for s, p in cuentas:
                service.job_alerts(s, p, log)

        return state.jobs.start(N_("Importar extractos subidos"), run, stages=stages, seguir=DUDOSOS, de=list(guardados))

    # ---------- un banco nuevo ----------

    COLUMNAS = {"fecha": N_("Fecha"), "concepto": N_("Concepto"), "nombre": N_("Comercio o persona"), "tipo": N_("Tipo de movimiento"),
                "importe": N_("Importe"), "cargo": N_("Cargos (si van aparte)"), "abono": N_("Abonos (si van aparte)"), "saldo": N_("Saldo"),
                "sentido": N_("Suma o resta"), "comision": N_("Comisión aparte"), "fecha_valor": N_("Fecha valor"), "moneda": N_("Moneda"),
                "estado": N_("Estado")}

    def extracto_nuevo(digest: str, form=None) -> dict:
        """Cómo se leería un extracto que espera confirmación: lo propuesto o lo que diga el formulario."""
        real = aqui()
        f = por_revisar(real.paths.excel_dir, digest)
        if f is None:
            raise HTTPException(status_code=404, detail=_("Ese extracto ya no está. Súbelo otra vez."))
        hoja, filas = lee_tabla(f.read_bytes())
        perfil, dudas = perfiles.propone(filas)
        varias = []  # si el extracto trae varias, entre cuáles se elige
        with closing(repo.connect(real.paths.db_path)) as conn:
            if sabido := perfiles.conocido(conn, filas):
                perfil, dudas = sabido, []
            cuentas = [c for (c,) in conn.execute("SELECT DISTINCT account FROM transactions ORDER BY 1")]
            suya = monedas.guardada(conn)
        if form is not None:
            columnas = {c: int(v) for c in COLUMNAS if (v := str(form.get(f"col_{c}", ""))).isdigit()}
            if "importe" in columnas:
                columnas.pop("cargo", None)
                columnas.pop("abono", None)
            try:
                perfil = perfiles.Perfil(
                    banco=str(form.get("banco", "")).strip(), cabecera=perfil.cabecera, columnas=columnas, fecha=str(form.get("fecha", "dmy")),
                    decimal=str(form.get("decimal", ",")), invertir=form.get("invertir") == "1", tarjeta=form.get("tarjeta") == "1",
                    moneda=str(form.get("moneda", "")), anio=form.get("anio") or None,
                    cuenta=str(form.get("cuenta", "")).strip())
            except ValueError:
                raise HTTPException(status_code=400, detail=_("Hay un dato que no vale en el formulario.")) from None
            dudas = []
        dicha = str(form.get("moneda", "")) if form is not None else ""  # si al cambiar de columnas aparece la pregunta, aún no la ha contestado
        try:
            perfiles.aplica(filas, perfil.model_copy(update={"moneda": ""}), "x")
        except perfiles.Mezcla as e:
            varias = e.monedas
            if perfil.moneda not in varias:
                una = suya if suya in varias else varias[0]
                otro, otras_dudas = perfiles.propone(filas, una)
                if form is None and not sabido:
                    perfil, dudas = otro, otras_dudas
                perfil.moneda = una
        except ParseError:
            pass  # lo dice la vista previa
        inicio = perfiles.localiza(filas, perfil)
        cuerpo = [r for r in filas[inicio:] if any(not perfiles.vacia(c) for c in r)]
        detectada = perfiles.cuenta_del_fichero(filas[:inicio], cuerpo, perfil.tarjeta)
        cuenta = perfil.cuenta or detectada
        if len(re.sub(r"\D", "", cuenta)) >= 8:  # un número de cuenta o de tarjeta entero no se guarda nunca
            cuenta = etiqueta(cuenta)
        if perfil.tarjeta and cuenta and not cuenta.startswith(repo.CARD_ACCOUNT_PREFIX):
            cuenta = f"{repo.CARD_ACCOUNT_PREFIX} {cuenta}"  # así se reconocen las tarjetas en toda la aplicación
        elif not perfil.tarjeta and cuenta.lower().startswith(repo.CARD_ACCOUNT_PREFIX):
            cuenta = cuenta[len(repo.CARD_ACCOUNT_PREFIX):].strip()
        ancho = max(len(r) for r in cuerpo[:200])
        opciones = []
        for i in range(ancho):
            ejemplo = next((str(r[i]).strip() for r in cuerpo if i < len(r) and not perfiles.vacia(r[i])), _("vacía"))
            titulo = perfil.cabecera[i] if i < len(perfil.cabecera) else ""
            opciones.append((i, f"{titulo or _('columna {n}', n=i + 1)} · {ejemplo[:28]}"))
        ctx = {"digest": digest, "fichero": f.name.split("_", 1)[1], "perfil": perfil, "cuenta": cuenta, "detectada": detectada, "dudas": dudas,
               "cuentas": cuentas, "opciones": opciones, "columnas": COLUMNAS, "ordenes": ORDENES,
               "monedas": sorted(monedas.MONEDAS.values(), key=lambda m: normalize_name(monedas.nombre(m))), "varias": varias, "moneda_leida": perfil.moneda or suya, "pide_moneda": True, "anio": getattr(filas, "anio", 0), "dicha": dicha, "error": "", "r": None, "filas": [], "vale": False}
        if varias:
            ctx["monedas"] = [m for m in ctx["monedas"] if m.codigo in varias]
        try:
            leido = perfiles.aplica(filas, perfil, cuenta or _("sin nombre"), hoja)
        except ParseError as e:
            return {**ctx, "error": str(e)}
        ctx["pide_moneda"] = bool(varias) or leido.moneda_escrita not in monedas.MONEDAS
        if not varias and (posibles := monedas.AMBIGUOS.get(leido.moneda_escrita)):
            ctx["monedas"] = [m for m in ctx["monedas"] if m.codigo in posibles]
        if leido.moneda not in monedas.MONEDAS:  # nadie lo ha dicho aún: se propone la de tus cuentas o la más usada con ese símbolo
            propuesta = next(m for m in (suya, *monedas.MONEDAS) if m in monedas.AMBIGUOS.get(leido.moneda, (suya,)))
            if perfil.moneda:
                return {**ctx, "error": _("el fichero pone «{símbolo}» y eso no son {moneda}", símbolo=leido.moneda, moneda=monedas.nombre(monedas.MONEDAS[perfil.moneda])), "leido": leido}
            if leido.moneda or not cuentas or len(espacios.todos(real)) > 1:
                dudas.append("moneda")
            perfil.moneda = leido.moneda = propuesta
        ctx["moneda_leida"] = leido.moneda
        try:
            with closing(repo.connect(real.paths.db_path)) as conn:
                moneda_para(conn, leido.moneda)
        except OtraMoneda as e:
            return {**ctx, "leido": leido, "otra": monedas.MONEDAS[e.codigo], "abierta": espacios.busca(real, e.codigo) is not None}
        except ParseError as e:
            return {**ctx, "error": str(e), "leido": leido}
        pdf = f.suffix == ".pdf"
        r = perfiles.comprueba_pdf(leido) if pdf else perfiles.comprueba(leido.movs)
        # si no encadena ni la mitad, no es que falte algún movimiento: es que se está leyendo mal. En un PDF, con uno que falle: la tabla se
        # deduce de dónde cae cada palabra y lo que no cuadra puede ser una línea perdida
        mal_leido = r["con_saldo"] > 1 and (r["descuadres"] > 0 if pdf else r["descuadres"] * 2 > r["con_saldo"])
        return {**ctx, "r": r, "leido": leido, "mal_leido": mal_leido, "filas": leido.movs[:8], "columna_saldo": any(m["balance"] is not None for m in leido.movs), "vale": not mal_leido}

    @app.get("/pipeline/banco/{digest}", response_class=HTMLResponse)
    def banco_nuevo(request: Request, conn: DB, digest: str):
        return render(request, conn, "banco.html", **sin_demo(), **extracto_nuevo(digest))

    @app.post("/pipeline/banco/{digest}/vista", response_class=HTMLResponse)
    async def banco_vista(request: Request, digest: str):
        form = await request.form()
        ctx = await run_in_threadpool(extracto_nuevo, digest, form)
        return templates.TemplateResponse(request, "partials/banco_vista.html", {"request": request, "suelta": True, **ctx})

    @app.post("/pipeline/banco/{digest}", response_class=HTMLResponse)
    async def banco_importa(request: Request, digest: str):
        form = await request.form()

        def confirma():
            ctx = extracto_nuevo(digest, form)
            if ctx.get("otra"):
                return ctx
            if not ctx["vale"] or not ctx["cuenta"]:
                return {**ctx, "error": ctx["error"] or ("" if ctx["cuenta"] else _("Falta el nombre de la cuenta"))}
            if ctx["pide_moneda"] and ctx["dicha"] != ctx["perfil"].moneda:
                return {**ctx, "error": _("Falta decir qué moneda es")}
            if ctx["leido"].falta_anio:
                return {**ctx, "error": _("Falta decir de qué año es")}
            real = aqui()
            propia = ctx["cuenta"] != ctx["detectada"]
            with closing(repo.connect(real.paths.db_path)) as conn:
                perfiles.guarda(conn, digest, ctx["perfil"].model_copy(update={"cuenta": ctx["cuenta"] if propia else ""}), ctx["cuenta"])
            r = acepta(real.paths.excel_dir, digest)
            try:
                importa_subidos({_clave.get(): [f"{r.filename}: {r.message}"]})
            except RuntimeError as e:
                aviso = _html(N_("Extracto guardado, pero {motivo}. Cuando termine, pulsa «Importar»."), motivo=e)
                state.compartido = f'<div class="notice warn">{aviso}</div>'
            return None

        if (ctx := await run_in_threadpool(confirma)) is None:
            return RedirectResponse("/pipeline", status_code=303)
        with closing(repo.connect(active().settings.paths.db_path)) as conn:
            return render(request, conn, "banco.html", **sin_demo(), **ctx)

    @app.post("/pipeline/banco/{digest}/descartar")
    def banco_descarta(digest: str):
        descarta(aqui().paths.excel_dir, digest)
        return RedirectResponse("/pipeline", status_code=303)

    @app.post("/pipeline/bancos/olvidar")
    def banco_olvida(header: Annotated[str, Form()]):
        with closing(repo.connect(aqui().paths.db_path)) as conn, conn:
            conn.execute("DELETE FROM bank_profiles WHERE header = ?", (header,))
        return RedirectResponse("/pipeline", status_code=303)

    @app.post("/pipeline/imports/{import_id}/undo", response_class=HTMLResponse)
    def import_undo(request: Request, import_id: int):
        a = active()
        if a.demo:
            raise HTTPException(status_code=400, detail=_("La demo no tiene importaciones que deshacer."))
        try:
            job = state.jobs.start(N_("Deshacer una importación"), lambda log: service.job_undo(a.settings, a.paths, import_id, log), de=[_clave.get()])
        except RuntimeError as e:
            return aviso_malo(_("{motivo}. Espera a que termine.", motivo=mayuscula(str(e))))
        return job_panel(request, job, started=True)

    @app.get("/pipeline/jobs/current", response_class=HTMLResponse)
    def job_indicator(request: Request, was: str | None = None):
        """Indicador de la barra lateral: se ve en todas las páginas mientras hay un trabajo. Si
        termina mientras miras otra página, avisa con un toast que lleva a Importar."""
        job = state.jobs.latest()
        resp = templates.TemplateResponse(request, "partials/job_indicator.html", {"request": request, "job": job})
        on_pipeline = "/pipeline" in request.headers.get("HX-Current-URL", "")
        if was == "running" and job is not None and not job.running and not on_pipeline:
            msg = _("{trabajo}: terminado.") if job.status == "done" else _("{trabajo}: con error.")
            msg = f'{msg.format(trabajo=html.escape(_(job.name)))} <a href="/pipeline">{_("Ver resultado")}</a>'
            resp.headers["X-Toast"] = cabecera(msg)
            resp.headers["X-Toast-Ms"] = "8000"
        return resp

    @app.get("/pipeline/jobs/{job_id}", response_class=HTMLResponse)
    def job_status(request: Request, job_id: str):
        job = state.jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404)
        return job_panel(request, job)

    @app.get("/pipeline/enrich/preview", response_class=HTMLResponse)
    def enrich_preview(request: Request, conn: DB):
        items = service.enrich_preview(conn, active().paths)
        return templates.TemplateResponse(
            request, "partials/enrich_preview.html", {"request": request, "items": items}
        )

    @app.post("/pipeline/enrichment/toggle")
    def enrichment_toggle(enabled: Annotated[int, Form()] = 0):
        service.set_enrichment_enabled(active().paths, bool(enabled))
        return RedirectResponse("/pipeline", status_code=303)

    # ---------- ajustes (claves y modo offline) ----------

    def source_label(name: str) -> str:
        src = (state.env_sources or {}).get(name)
        if src is None:
            return "—"
        if src == envfile.SOURCE_ENV:
            return _("variable de entorno (Windows o docker compose): se cambia donde está definida")
        return _("fichero {ruta}", ruta=src)

    def key_info(name: str) -> dict:
        value = os.environ.get(name)
        src = (state.env_sources or {}).get(name)
        return {"set": bool(value), "hint": envfile.hint(value), "source_label": source_label(name),
                "removable": src is not None and src != envfile.SOURCE_ENV}

    def desde_entorno(name: str) -> bool:
        return (state.env_sources or {}).get(name) == envfile.SOURCE_ENV

    def llm_actual() -> LLMSettings:
        """Lo configurado, aunque esté a medias."""
        try:
            return load_llm_settings(state.paths.llm)
        except FileNotFoundError:
            return LLMSettings()

    def a_ajustes(texto: str, clase: str = "ok", parte: str = "") -> RedirectResponse:
        return RedirectResponse(f"/settings?{urlencode({'notice': texto, 'kind': clase})}{parte}", status_code=303)

    def guarda_ajuste(name: str, valor: str) -> None:
        envfile.save_env_value(env_path, name, valor)
        os.environ[name] = valor
        state.env_sources = {**(state.env_sources or {}), name: str(env_path)}

    @app.get("/settings", response_class=HTMLResponse)
    def settings_page(request: Request, conn: DB, notice: str | None = None, kind: str | None = None):
        return render(
            request, conn, "settings.html",
            llm=llm_actual(), env_path=env_path, propuestos=service.PROPUESTOS,
            llm_fijos={n for n in (BASE_URL_ENV, *MODEL_ENV.values()) if desde_entorno(n)},
            keys={n: key_info(n) for n in envfile.SECRET_NAMES},
            offline_source_label=source_label("MOOONEY_OFFLINE"),
            debts_complete=score_mod.deuda_declarada(conn)[0], card_limit=score_mod.deuda_declarada(conn)[1],
            idioma_fijo=desde_entorno(idioma.VARIABLE), egress=queries.egress_stats(conn), notice=notice, notice_kind=kind,
        )

    @app.post("/settings/llm")
    def settings_llm(url: Annotated[str, Form()] = "", key: Annotated[str, Form()] = "",
                     redaccion: Annotated[str, Form()] = "", embeddings: Annotated[str, Form()] = "",
                     sugerencias: Annotated[str, Form()] = "", clef: Annotated[str, Form()] = ""):
        """Servidor de modelos. Lo que fija una variable de entorno no se toca: se cambia donde está."""
        key_env = "LITELLM_API_KEY"
        antes, key = llm_actual().base_url, key.strip()
        url = antes if desde_entorno(BASE_URL_ENV) else url.strip().rstrip("/")
        elegidos = {env: v.strip() or NINGUNO for env, v in zip(
            MODEL_ENV.values(), (redaccion, embeddings, sugerencias, clef), strict=True) if not desde_entorno(env)}
        if any(not c.isprintable() for v in (url, key, *elegidos.values()) for c in v):
            return a_ajustes(_("Hay un carácter que no vale. Escríbelo sin saltos de línea"), "warn")
        if url and url != antes and not direccion_valida(url):
            return a_ajustes(_("La dirección tiene que ser como http://localhost:11434/v1"), "warn")
        # la clave es de un servidor: al cambiar de servidor no se manda al nuevo la del anterior, tampoco si antes se deja vacío
        otro = bool(antes) and urlsplit(antes)[:2] != urlsplit(url)[:2]
        if (otro and url or key) and desde_entorno(key_env) and os.environ.get(key_env):
            return a_ajustes(_("La clave viene de una variable de entorno: cámbiala o quítala donde está definida"), "warn")
        quitada = otro and not key and bool(os.environ.get(key_env))
        if quitada:
            guarda_ajuste(key_env, "")
        if key:
            guarda_ajuste(key_env, key)
        if not desde_entorno(BASE_URL_ENV):
            guarda_ajuste(BASE_URL_ENV, url or NINGUNO)
        for env, valor in elegidos.items():
            guarda_ajuste(env, valor)
        if quitada:
            return a_ajustes(_("Guardado. La clave era del servidor anterior y se ha quitado: pon la del nuevo si la pide"), "warn")
        if url and not llm_actual().listo:
            return a_ajustes(_("Servidor guardado. Falta elegir el modelo principal"), "warn")
        return a_ajustes(_("Modelos guardados"))

    @app.post("/settings/key")
    def settings_key_save(name: Annotated[str, Form()], value: Annotated[str, Form()] = ""):
        if name not in envfile.SECRET_NAMES:
            raise HTTPException(status_code=404)
        value = value.strip()
        if not value:
            return a_ajustes(_("La clave estaba vacía"), "warn")
        try:
            envfile.save_env_value(env_path, name, value)
        except ValueError:
            return a_ajustes(_("La clave no puede llevar saltos de línea"), "warn")
        if (state.env_sources or {}).get(name) == envfile.SOURCE_ENV:
            # La variable del sistema seguirá mandando en el próximo arranque; se avisa.
            return a_ajustes(_("Guardado en el fichero, pero la variable de entorno sigue mandando"), "warn")
        os.environ[name] = value
        state.env_sources = {**(state.env_sources or {}), name: str(env_path)}
        return a_ajustes(_("Clave guardada"))

    @app.post("/settings/key/remove")
    def settings_key_remove(name: Annotated[str, Form()]):
        if name not in envfile.SECRET_NAMES:
            raise HTTPException(status_code=404)
        envfile.remove_env_value(env_path, name)
        if (state.env_sources or {}).get(name) != envfile.SOURCE_ENV:
            os.environ.pop(name, None)
            state.env_sources = {k: v for k, v in (state.env_sources or {}).items() if k != name}
        return a_ajustes(_("Clave quitada"))

    @app.post("/settings/idioma")
    def settings_idioma(request: Request, codigo: Annotated[str, Form()]):
        if codigo not in idioma.disponibles():
            raise HTTPException(status_code=400)
        if not desde_entorno(idioma.VARIABLE):
            guarda_ajuste(idioma.VARIABLE, codigo)
        return RedirectResponse(auth.safe_next(urlsplit(request.headers.get("referer", "")).path or "/"), status_code=303)

    @app.post("/settings/pais")
    def settings_pais(request: Request, conn: DB, codigo: Annotated[str, Form()]):
        if codigo not in pais.PAISES and codigo != pais.OTRO:
            raise HTTPException(status_code=400)
        n = 0
        if codigo != pais.guardado(conn):  # con el mismo no se repasa nada: nadie espera que cambie una categoría
            with conn:
                pais.pon(conn, codigo)
            n = service.reapply_all_rules(conn, active().paths)
        volver = auth.safe_next(urlsplit(request.headers.get("referer", "")).path or "/settings")
        return RedirectResponse(f"{volver}?{urlencode({'notice': ngettext('País guardado. {n} comercio cambia de categoría.', 'País guardado. {n} comercios cambian de categoría.', n) if n else _('País guardado.')})}", status_code=303)

    @app.post("/settings/offline")
    def settings_offline(enabled: Annotated[int, Form()] = 0):
        valor = "1" if enabled else "0"
        envfile.save_env_value(env_path, "MOOONEY_OFFLINE", valor)
        os.environ["MOOONEY_OFFLINE"] = valor
        state.env_sources = {**(state.env_sources or {}), "MOOONEY_OFFLINE": str(env_path)}
        return RedirectResponse("/settings", status_code=303)

    @app.post("/settings/debt")
    def settings_debt(conn: DB, complete: Annotated[int, Form()] = 0, limit: Annotated[str, Form()] = ""):
        limit = limit.strip()
        if limit and score_mod.leer_limite(limit) is None:
            return a_ajustes(_("El límite tiene que ser un número mayor que cero"), "warn", "#deuda")
        if active().settings.principal:
            with conn:
                conn.executemany("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                                 [("deudas_completas", "1" if complete else "0"), ("limite_tarjeta", limit)])
            return a_ajustes(_("Deuda y tarjeta guardadas"), parte="#deuda")
        manda_entorno = False
        # vacío se guarda como 0 (sin límite): quitar la línea dejaría pasar la del .env de la raíz
        for name, valor in (("MOOONEY_DEBTS_COMPLETE", "1" if complete else "0"), ("MOOONEY_CARD_LIMIT", limit or "0")):
            envfile.save_env_value(env_path, name, valor)
            if (state.env_sources or {}).get(name) == envfile.SOURCE_ENV:
                manda_entorno = True
                continue
            os.environ[name] = valor
            state.env_sources = {**(state.env_sources or {}), name: str(env_path)}
        if manda_entorno:
            return a_ajustes(_("Guardado en el fichero, pero la variable de entorno sigue mandando"), "warn", "#deuda")
        return a_ajustes(_("Deuda y tarjeta guardadas"), parte="#deuda")

    @app.post("/settings/test", response_class=HTMLResponse)
    def settings_test(request: Request, conn: DB, url: Annotated[str, Form()] = "", key: Annotated[str, Form()] = "",
                      redaccion: Annotated[str, Form()] = "", clef: Annotated[str, Form()] = "", formulario: Annotated[bool, Form()] = False):
        """Prueba lo guardado o, con `formulario`, lo que hay escrito sin guardarlo."""
        antes, escrito = llm_actual(), None
        if formulario:
            nueva = antes.base_url if desde_entorno(BASE_URL_ENV) else url.strip().rstrip("/")
            if nueva and nueva != antes.base_url and not direccion_valida(nueva):
                return templates.TemplateResponse(request, "partials/llm_test.html", {"request": request, "result": {
                    "ok": False, "message": _("La dirección tiene que ser como http://localhost:11434/v1")}})
            mismo = urlsplit(antes.base_url)[:2] == urlsplit(nueva)[:2]  # la clave guardada no se manda a otro servidor
            escrito = {"url": nueva, "clave": key.strip() or (None if mismo else ""),
                       **{p: antes.models.get(p, "") if desde_entorno(MODEL_ENV[p]) else v.strip() for p, v in (("redaccion", redaccion), ("clef", clef))}}
        result = service.test_llm_connection(state.paths, conn=conn, escrito=escrito)
        return templates.TemplateResponse(request, "partials/llm_test.html", {"request": request, "result": result})

    return app


def app_from_env() -> FastAPI:
    """Fábrica para `uvicorn --factory` (modo --reload): lee MOOONEY_CONFIG si existe."""
    import os

    cfg = os.environ.get("MOOONEY_CONFIG")
    return create_app(Path(cfg) if cfg else None, force_demo=os.environ.get("MOOONEY_FORCE_DEMO") == "1")
