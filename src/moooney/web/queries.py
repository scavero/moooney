"""Consultas de solo lectura para la web. Todo SQL plano sobre la misma base que la CLI."""

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from moooney.analytics import periods
from moooney.analytics import trends as trends_mod
from moooney.analytics.metrics import EXPENSE_FLOWS
from moooney.analytics.period_summary import top_merchants_between
from moooney.db import repo
from moooney.ingest.detect import list_excel_files, sha256_file

PER_PAGE = 50


def months_available(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute(
        "SELECT DISTINCT substr(date, 1, 7) AS m FROM transactions ORDER BY m DESC"
    ).fetchall()
    return [r["m"] for r in rows]


@dataclass
class Page:
    rows: list[sqlite3.Row]
    total: int
    page: int
    per_page: int = PER_PAGE

    @property
    def pages(self) -> int:
        return max(1, -(-self.total // self.per_page))

    @property
    def has_prev(self) -> bool:
        return self.page > 1

    @property
    def has_next(self) -> bool:
        return self.page < self.pages


def transactions_page(
    conn: sqlite3.Connection,
    *,
    month: str | None = None,
    category: str | None = None,
    flow: str | None = None,
    key: str | None = None,
    q: str | None = None,
    account: str | None = None,
    dates: tuple[str, str] | None = None,
    page: int = 1,
    per_page: int = PER_PAGE,
) -> Page:
    sql_where, params = _transactions_where(month, category, flow, key, q, account, dates)
    total = conn.execute(
        f"SELECT COUNT(*) AS n FROM transactions t {sql_where}", params
    ).fetchone()["n"]
    page = max(1, min(page, max(1, -(-total // per_page))))
    rows = conn.execute(
        f"""
        SELECT t.id, t.date, t.concept, t.concept_clean, t.amount, t.balance, t.category,
               t.subcategory, t.flow_type, t.confidence, t.account, m.source
        FROM transactions t LEFT JOIN merchants m ON m.key = t.concept_clean
        {sql_where}
        ORDER BY t.date DESC, t.id DESC
        LIMIT ? OFFSET ?
        """,
        [*params, per_page, (page - 1) * per_page],
    ).fetchall()
    return Page(rows=rows, total=int(total), page=page, per_page=per_page)


def top_merchants(conn: sqlite3.Connection, month: str, *, limit: int = 12) -> list[sqlite3.Row]:
    first, last = periods.month_bounds(month)
    return top_merchants_between(conn, first, last, limit=limit)


def category_series(conn: sqlite3.Connection, months: list[str]) -> dict[str, list[float]]:
    """{categoría: [gasto por mes]} para los meses indicados (en el mismo orden)."""
    if not months:
        return {}
    first, _ = periods.month_bounds(months[0])
    _, last = periods.month_bounds(months[-1])
    ph = ",".join("?" for _ in EXPENSE_FLOWS)
    rows = conn.execute(
        f"""
        SELECT substr(date, 1, 7) AS m, COALESCE(category, '(sin categoría)') AS c, -SUM(amount) AS g
        FROM transactions
        WHERE date BETWEEN ? AND ? AND flow_type IN ({ph})
        GROUP BY m, c
        """,
        (first, last, *EXPENSE_FLOWS),
    ).fetchall()
    idx = {m: i for i, m in enumerate(months)}
    out: dict[str, list[float]] = {}
    for r in rows:
        if r["m"] not in idx:
            continue
        out.setdefault(r["c"], [0.0] * len(months))[idx[r["m"]]] = max(float(r["g"]), 0.0)
    totals = {c: sum(v) for c, v in out.items()}
    return dict(sorted(out.items(), key=lambda kv: -totals[kv[0]]))


def core_share(conn: sqlite3.Connection, months: list[str]) -> dict[str, float]:
    """{categoría: parte de su gasto que es «de fondo»} en esos meses (completos y seguidos), y la del total
    en la clave "". De fondo: comercios con gasto en al menos la mitad de los meses (mínimo 3); el resto son
    compras puntuales."""
    if not months:
        return {}
    ph = ",".join("?" for _ in EXPENSE_FLOWS)
    rows = conn.execute(
        f"""
        SELECT COALESCE(category, '(sin categoría)') AS c, COUNT(DISTINCT substr(date, 1, 7)) AS nm, -SUM(amount) AS g
        FROM transactions WHERE date BETWEEN ? AND ? AND flow_type IN ({ph})
        GROUP BY concept_clean, c
        """,
        (periods.month_bounds(months[0])[0], periods.month_bounds(months[-1])[1], *EXPENSE_FLOWS),
    ).fetchall()
    need = max(3, (len(months) + 1) // 2)
    core: dict[str, float] = {}
    total: dict[str, float] = {}
    for r in rows:
        g = max(float(r["g"]), 0.0)
        for c in (r["c"], ""):
            total[c] = total.get(c, 0.0) + g
            core[c] = core.get(c, 0.0) + (g if r["nm"] >= need else 0.0)
    return {c: core[c] / t for c, t in total.items() if t > 0}


def trends_analysis(conn: sqlite3.Connection, as_of: str, first: str | None) -> dict:
    """Tendencia y previsión (analytics/trends.py) del gasto total y de cada categoría, sobre todos los
    meses completos. Prevé los tres meses siguientes al mes en curso. Las categorías van por euros de cambio."""
    cur = periods.month_of(as_of)
    months, m = [], periods.month_of(first or as_of)
    while m <= cur:
        if periods.is_full_month(m, as_of, first):
            months.append(m)
        m = periods.next_month(m)
    start = periods.next_month(cur)  # el mes en curso ya tiene su previsión con lo gastado hasta hoy (forecast.py)
    ahead = [start, periods.next_month(start), periods.next_month(periods.next_month(start))]
    series = category_series(conn, months)
    rows = [t for c, xs in series.items() if (t := trends_mod.analyze(c, xs, months, ahead)) is not None]
    total = trends_mod.analyze("Gasto total", [sum(v) for v in zip(*series.values(), strict=True)], months, ahead)
    share = core_share(conn, months[-12:])
    for t in rows:
        t.core = share.get(t.name)
    if total:
        total.core = share.get("")
    return {"total": total, "trends": sorted(rows, key=lambda t: -abs(t.change_eur)), "ahead": ahead, "n": len(months)}


def gasto_proximos_meses(conn: sqlite3.Connection, as_of: str, first: str | None) -> list[dict]:
    """Gasto total previsto de los tres meses siguientes, con su rango: la misma cifra que enseña Tendencias,
    para el asistente y el informe. Vacío si aún no hay meses suficientes."""
    total = trends_analysis(conn, as_of, first)["total"]
    return [{"mes": m, "gasto_previsto": round(v), "entre": [round(lo), round(hi)]}
            for m, v, lo, hi in (total.forecast if total else [])]


def merchants_page(
    conn: sqlite3.Connection,
    *,
    mode: str = "all",
    q: str | None = None,
    category: str | None = None,
    threshold: float = 0.7,
    page: int = 1,
    per_page: int = PER_PAGE,
) -> Page:
    where: list[str] = []
    params: list = []
    if mode == "dudosas":
        where.append("(m.confidence < ? OR m.category = 'Otros') AND m.source != 'user'")
        params.append(threshold)
    elif mode == "otros":
        where.append("m.category = 'Otros'")
    elif mode == "user":
        where.append("m.source = 'user'")
    if category:
        where.append("m.category = ?")
        params.append(category)
    if q:
        where.append("m.key LIKE ?")
        params.append(f"%{q.upper()}%")
    sql_where = ("WHERE " + " AND ".join(where)) if where else ""
    base = f"""
        FROM merchants m LEFT JOIN transactions t ON t.concept_clean = m.key
        {sql_where}
        GROUP BY m.key
    """
    total = conn.execute(f"SELECT COUNT(*) AS n FROM (SELECT m.key {base})", params).fetchone()["n"]
    page = max(1, min(page, max(1, -(-total // per_page))))
    rows = conn.execute(
        f"""
        SELECT m.key, m.category, m.subcategory, m.flow_type, m.source, m.confidence,
               COUNT(t.id) AS n, COALESCE(SUM(t.amount), 0) AS total, MAX(t.date) AS last_date,
               e.summary AS web_summary, e.provider AS web_provider
        {base.replace("FROM merchants m", "FROM merchants m LEFT JOIN merchant_enrichment e ON e.key = m.key")}
        ORDER BY ABS(COALESCE(SUM(t.amount), 0)) DESC
        LIMIT ? OFFSET ?
        """,
        [*params, per_page, (page - 1) * per_page],
    ).fetchall()
    return Page(rows=rows, total=int(total), page=page, per_page=per_page)


QUEUE_MIN_TX = 2
QUEUE_MIN_EUR = 30.0


def split_queue(rows: list[sqlite3.Row]) -> tuple[list[sqlite3.Row], list[sqlite3.Row]]:
    """(las que importan, cola larga): una clave importa si tiene ≥ 2 movimientos o ≥ 30 €."""
    importantes = [r for r in rows if r["n"] >= QUEUE_MIN_TX or abs(float(r["total"])) >= QUEUE_MIN_EUR]
    resto = [r for r in rows if r["n"] < QUEUE_MIN_TX and abs(float(r["total"])) < QUEUE_MIN_EUR]
    return importantes, resto


def recent_for_key(conn: sqlite3.Connection, key: str, *, limit: int = 3) -> list[sqlite3.Row]:
    """Últimos movimientos de una clave (evidencia en la cola de revisión)."""
    return conn.execute(
        "SELECT date, concept, amount FROM transactions WHERE concept_clean = ? ORDER BY date DESC, id DESC LIMIT ?",
        (key, limit),
    ).fetchall()


def merchant_row(conn: sqlite3.Connection, key: str) -> sqlite3.Row | None:
    return conn.execute(
        """
        SELECT m.key, m.category, m.subcategory, m.flow_type, m.source, m.confidence,
               COUNT(t.id) AS n, COALESCE(SUM(t.amount), 0) AS total, MAX(t.date) AS last_date,
               e.summary AS web_summary, e.provider AS web_provider
        FROM merchants m
        LEFT JOIN transactions t ON t.concept_clean = m.key
        LEFT JOIN merchant_enrichment e ON e.key = m.key
        WHERE m.key = ?
        GROUP BY m.key
        """,
        (key,),
    ).fetchone()


def merchants_summary(conn: sqlite3.Connection, threshold: float = 0.7) -> dict:
    row = conn.execute(
        """
        SELECT COUNT(*) AS total,
               COALESCE(SUM(CASE WHEN (confidence < ? OR category = 'Otros') AND source != 'user' THEN 1 ELSE 0 END), 0) AS dudosas,
               COALESCE(SUM(CASE WHEN category = 'Otros' THEN 1 ELSE 0 END), 0) AS otros,
               COALESCE(SUM(CASE WHEN source = 'user' THEN 1 ELSE 0 END), 0) AS user
        FROM merchants
        """,
        (threshold,),
    ).fetchone()
    by_source = conn.execute(
        "SELECT source, COUNT(*) AS n FROM merchants GROUP BY source ORDER BY n DESC"
    ).fetchall()
    return {**dict(row), "by_source": [(r["source"], r["n"]) for r in by_source]}


def frequent_categories(conn: sqlite3.Connection, *, limit: int = 6) -> list[sqlite3.Row]:
    """Categorías más usadas en la memoria de comercios (para sugerir en la cola de revisión)."""
    return conn.execute(
        "SELECT category, COUNT(*) AS n FROM merchants WHERE category IS NOT NULL AND category != 'Otros'"
        " GROUP BY category ORDER BY n DESC LIMIT ?",
        (limit,),
    ).fetchall()


def egress_stats(conn: sqlite3.Connection) -> dict:
    llm = conn.execute(
        "SELECT model, purpose, COUNT(*) AS n, COALESCE(SUM(input_tokens), 0) AS tokens,"
        " MAX(ts) AS last FROM llm_calls GROUP BY model, purpose ORDER BY n DESC"
    ).fetchall()
    web = conn.execute(
        "SELECT provider, status, COUNT(*) AS n, MAX(ts) AS last FROM web_calls"
        " GROUP BY provider, status ORDER BY provider, status"
    ).fetchall()
    return {"llm": [dict(r) for r in llm], "web": [dict(r) for r in web]}


@dataclass
class ExcelFile:
    name: str
    size_kb: int
    imported: bool
    imported_at: str | None = None
    rows_total: int | None = None
    rows_new: int | None = None
    date_min: str | None = None
    date_max: str | None = None


def excel_files(conn: sqlite3.Connection, excel_dir: Path) -> list[ExcelFile]:
    out: list[ExcelFile] = []
    if not excel_dir.exists():
        return out
    for path in list_excel_files(excel_dir):
        imp = repo.get_import_by_hash(conn, sha256_file(path))
        out.append(
            ExcelFile(
                name=path.name,
                size_kb=max(1, path.stat().st_size // 1024),
                imported=imp is not None,
                imported_at=imp["imported_at"] if imp else None,
                rows_total=imp["rows_total"] if imp else None,
                rows_new=imp["rows_new"] if imp else None,
                date_min=imp["date_min"] if imp else None,
                date_max=imp["date_max"] if imp else None,
            )
        )
    return out


def imports_history(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM imports ORDER BY imported_at DESC").fetchall()


def alerts_counts(conn: sqlite3.Connection) -> dict[str, int]:
    rows = conn.execute(
        "SELECT severity, COUNT(*) AS n FROM alerts WHERE acknowledged = 0 GROUP BY severity"
    ).fetchall()
    out = {"critical": 0, "warning": 0, "info": 0}
    for r in rows:
        out[r["severity"]] = int(r["n"])
    out["total"] = sum(out.values())
    return out


def _transactions_where(month, category, flow, key, q, account=None, dates=None):
    """`dates` es un tramo (desde, hasta) de un trimestre, año o rango; `month`, un mes suelto."""
    where: list[str] = []
    params: list = []
    if account:
        where.append("t.account = ?")
        params.append(account)
    if dates:
        where.append("t.date BETWEEN ? AND ?")
        params += list(dates)
    elif month:
        first, last = periods.month_bounds(month)
        where.append("t.date BETWEEN ? AND ?")
        params += [first, last]
    if category:
        if category == "(sin categoría)":
            where.append("t.category IS NULL")
        else:
            where.append("t.category = ?")
            params.append(category)
    if flow:
        where.append("t.flow_type = ?")
        params.append(flow)
    if key:
        where.append("t.concept_clean = ?")
        params.append(key)
    if q:
        where.append("(t.concept LIKE ? OR t.concept_clean LIKE ?)")
        params += [f"%{q.upper()}%", f"%{q.upper()}%"]
    return (("WHERE " + " AND ".join(where)) if where else ""), params


def transactions_all(conn: sqlite3.Connection, *, month=None, category=None, flow=None, key=None,
                     q=None, account=None, dates=None, desc=False) -> list[sqlite3.Row]:
    """Todas las filas del filtro, sin paginar (para exportar y para la vista «por categoría»,
    que agrupa el conjunto entero del filtro, no por página). Cronológicas; con `desc`, como la
    tabla de movimientos."""
    sql_where, params = _transactions_where(month, category, flow, key, q, account, dates)
    order = "t.date DESC, t.id DESC" if desc else "t.date, t.id"
    return conn.execute(
        f"""
        SELECT t.id, t.date, t.concept, t.concept_clean, t.amount, t.balance, t.category, t.subcategory,
               t.flow_type, t.confidence, t.account, m.source
        FROM transactions t LEFT JOIN merchants m ON m.key = t.concept_clean
        {sql_where}
        ORDER BY {order}
        """,
        params,
    ).fetchall()


def transactions_totals(conn: sqlite3.Connection, *, month=None, category=None, flow=None, key=None, q=None,
                        account=None, dates=None) -> dict:
    """Ingresos, gastos y neto de TODO el filtro (no solo de la página visible)."""
    sql_where, params = _transactions_where(month, category, flow, key, q, account, dates)
    ph = ",".join("?" for _ in EXPENSE_FLOWS)
    row = conn.execute(
        f"""
        SELECT COALESCE(SUM(CASE WHEN t.flow_type = 'income' THEN t.amount END), 0) AS income,
               COALESCE(-SUM(CASE WHEN t.flow_type IN ({ph}) THEN t.amount END), 0) AS expenses,
               COUNT(*) AS n
        FROM transactions t {sql_where}
        """,
        [*EXPENSE_FLOWS, *params],
    ).fetchone()
    return {"income": float(row["income"]), "expenses": float(row["expenses"]),
            "net": float(row["income"]) - float(row["expenses"]), "n": int(row["n"])}


def spend_by_day(conn: sqlite3.Connection, first: str, last: str) -> dict[str, dict[str, float]]:
    """{categoría: {fecha: gasto}} entre dos fechas. Una devolución resta, como en las métricas."""
    ph = ",".join("?" for _ in EXPENSE_FLOWS)
    rows = conn.execute(
        f"""
        SELECT COALESCE(category, '(sin categoría)') AS c, date AS d, -SUM(amount) AS g
        FROM transactions
        WHERE date BETWEEN ? AND ? AND flow_type IN ({ph})
        GROUP BY c, d
        """,
        (first, last, *EXPENSE_FLOWS),
    ).fetchall()
    out: dict[str, dict[str, float]] = {}
    for r in rows:
        out.setdefault(r["c"], {})[r["d"]] = round(float(r["g"]), 2)
    return out


def subcategories_by_category(conn: sqlite3.Connection, first: str, last: str) -> dict[str, list[dict]]:
    """{categoría: gasto por subcategoría} entre dos fechas, de mayor a menor."""
    ph = ",".join("?" for _ in EXPENSE_FLOWS)
    rows = conn.execute(
        f"""
        SELECT COALESCE(category, '(sin categoría)') AS c, COALESCE(subcategory, 'sin detalle') AS s, -SUM(amount) AS total
        FROM transactions
        WHERE date BETWEEN ? AND ? AND flow_type IN ({ph}) AND amount < 0
        GROUP BY c, s
        ORDER BY total DESC
        """,
        (first, last, *EXPENSE_FLOWS),
    ).fetchall()
    out: dict[str, list[dict]] = {}
    for r in rows:
        out.setdefault(r["c"], []).append({"sub": r["s"], "total": float(r["total"])})
    return out


def income_sources(conn: sqlite3.Connection, first: str, last: str) -> list[dict]:
    """Ingresos entre dos fechas por categoría y subcategoría, de mayor a menor, con su % del total."""
    rows = conn.execute(
        """
        SELECT COALESCE(category, '(sin categoría)') AS c, COALESCE(subcategory, 'sin detalle') AS s,
               COUNT(*) AS n, SUM(amount) AS total
        FROM transactions
        WHERE date BETWEEN ? AND ? AND flow_type = 'income'
        GROUP BY c, s HAVING ROUND(total, 2) != 0
        ORDER BY total DESC
        """,
        (first, last),
    ).fetchall()
    suma = sum(float(r["total"]) for r in rows)
    return [{"category": r["c"], "sub": r["s"], "n": r["n"], "total": float(r["total"]),
             "pct": max(0.0, float(r["total"]) / suma * 100) if suma > 0 else 0.0} for r in rows]


def income_by_subcategory(rows: list[dict]) -> dict:
    """Reparto de los ingresos por subcategoría (la fuente: nómina, otros…), de mayor a menor:
    los datos de la dona de «De dónde viene». La categoría de los ingresos es un paraguas
    («Ingresos»), así que quien responde a «de dónde viene» es la subcategoría."""
    tot: dict[str, float] = {}
    for r in rows:
        tot[r["sub"]] = tot.get(r["sub"], 0.0) + float(r["total"])
    cats = sorted(tot, key=lambda c: tot[c], reverse=True)
    return {"cats": cats, "amounts": {c: round(tot[c], 2) for c in cats}}


def merchants_by_category(conn: sqlite3.Connection, first: str, last: str, *, per: int = 6) -> dict[str, list[dict]]:
    """{categoría: comercios donde más se gasta} entre dos fechas, los `per` primeros de cada una."""
    ph = ",".join("?" for _ in EXPENSE_FLOWS)
    rows = conn.execute(
        f"""
        SELECT COALESCE(category, '(sin categoría)') AS c, concept_clean AS key, COUNT(*) AS n, -SUM(amount) AS total
        FROM transactions
        WHERE date BETWEEN ? AND ? AND flow_type IN ({ph}) AND amount < 0
        GROUP BY c, concept_clean
        ORDER BY total DESC
        """,
        (first, last, *EXPENSE_FLOWS),
    ).fetchall()
    out: dict[str, list[dict]] = {}
    for r in rows:
        group = out.setdefault(r["c"], [])
        if len(group) < per:
            group.append({"key": r["key"], "n": r["n"], "total": float(r["total"])})
    return out
