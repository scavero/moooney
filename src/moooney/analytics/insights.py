"""Diagnóstico y recomendaciones deterministas a partir de métricas, recurrentes y previsión.

Cada hallazgo lleva un impacto estimado en €/mes para poder ordenarlos por lo
que de verdad importa. Nada aquí usa modelos: cada frase se puede reproducir
con una consulta. La redacción con modelo (fase 5) parte de esta misma lista.
"""

import sqlite3
from dataclasses import dataclass
from urllib.parse import quote

from moooney.analytics import periods
from moooney.analytics.forecast import (
    forecast_month_end,
    full_months_before,
    runway_months,
)
from moooney.analytics.metrics import (
    COMERCIO,
    EXPENSE_FLOWS,
    MetricsReport,
    _spend_by_category,
    build_report,
)
from moooney.analytics.recurring import gastos_fijos
from moooney.analytics.trends import MESES
from moooney.dinero import cuantos, redondea
from moooney.dinero import eur as _eur
from moooney.monedas import umbral
from moooney.nombres import legible

MIN_IMPACT_EUR = 15.0  # por debajo de esto una variación por categoría no merece una frase
MIN_PCT_CHANGE = 0.15
SMALL_RECURRING_EUR = 25.0


@dataclass
class Insight:
    kind: str
    severity: str  # good | info | warn | bad
    title: str
    detail: str
    impact: float = 0.0  # €/mes que están en juego (positivo = ahorro potencial o mejora)
    link: str | None = None

    @property
    def tone(self) -> str:
        return {"good": "ok", "info": "info", "warn": "warn", "bad": "crit"}[self.severity]


def _pct(v: float) -> str:
    return f"{v * 100:z.0f}\u00a0%"


def _puntuales(conn: sqlite3.Connection, category: str, month: str, meses: list[str], delta: float) -> tuple[list[str], float]:
    """Comercios que explican por sí solos al menos media subida y no salen en la mayoría de los meses comparados (un
    hotel, un vuelo, una cuota anual), y cuánto suman: eso no es un ahorro que se repita cada mes.

    shortcut: una subida repartida en muchos comercios nuevos pequeños cuenta como repetible; afinar si da consejos raros."""
    first, last = periods.month_bounds(month)
    ph = ",".join("?" for _ in EXPENSE_FLOWS)
    rows = conn.execute(
        f"SELECT {COMERCIO} AS k, -SUM(CASE WHEN date >= ? THEN amount ELSE 0 END) AS t,"
        f" COUNT(DISTINCT CASE WHEN amount < 0 AND substr(date, 1, 7) IN ({','.join('?' for _ in meses)}) THEN substr(date, 1, 7) END) AS meses"
        f" FROM transactions"
        f" WHERE date BETWEEN ? AND ? AND category = ? AND flow_type IN ({ph})"
        f" GROUP BY k HAVING t >= ? AND meses * 2 < ? ORDER BY t DESC",
        (first, *meses, f"{meses[0]}-01", last, category, *EXPENSE_FLOWS, delta / 2, len(meses)),
    ).fetchall()
    return [r["k"] for r in rows], sum(float(r["t"]) for r in rows)


def category_insights(conn: sqlite3.Connection, report: MetricsReport, month: str) -> list[Insight]:
    """Categorías muy por encima o por debajo de su media de meses completos.

    Con el mes en curso no se extrapola (un cargo grande el día 6 no predice el resto del
    mes): solo se avisa de la categoría que ya ha gastado más que en un mes entero normal,
    y se omiten las dominadas por cargos fijos."""
    out: list[Insight] = []
    full, en_curso = report.summary.full_month, report.summary.ongoing
    for c in report.categories:
        if c.category in ("Transferencias", "(sin categoría)") or c.avg_prev is None or c.n_prev_months < 2:
            continue
        if en_curso and c.amount > 0 and c.fixed_amount / c.amount > 0.5:
            continue
        base = max(c.avg_prev, 0.0)  # si de media te han devuelto dinero, no se puede ahorrar más de lo gastado
        delta = c.amount - base
        pct = delta / base if base > 0 else (1.0 if delta > 0 else 0.0)
        link = f"/transactions?month={month}&category={quote(c.category, safe='')}"
        if delta > umbral(MIN_IMPACT_EUR) and pct > MIN_PCT_CHANGE:
            comercios, puntual = _puntuales(conn, c.category, month, c.prev_months, delta)
            # sin porcentaje: ya están las dos cifras, y con una media de casi nada salía «+68.000 %»
            normal = f" frente a {_eur(base)} {'de media' if en_curso else 'habituales'}" if redondea(base) else ", cuando de media no gastas en eso"
            if not en_curso:
                title = f"{c.category} se dispara: {_eur(c.amount)}{normal}"
                detail = (f"Comparado con los últimos {c.n_prev_months} meses completos. "
                          + (f"Sobre todo por {' y '.join(legible(c) for c in comercios)} ({_eur(puntual)}), que no es un gasto de todos los meses."
                             + (f" Quitando eso, volver a la media libera {_eur(delta - puntual)} al mes." if redondea(delta - puntual) > 0 else "")
                             if comercios else f"Volver a la media libera {_eur(delta)} al mes."))
            else:
                title = f"{c.category} ya supera un mes normal: {_eur(c.amount)}{normal}"
                detail = (f"A día {int(report.as_of[8:10])} llevas {_eur(delta)} más que la media de los últimos "
                          f"{c.n_prev_months} meses completos, y el mes no ha terminado.")
            out.append(Insight(kind="category_up", severity="warn", title=title, detail=detail,
                               impact=max(0.0, delta - puntual), link=link))
        elif full and delta < -umbral(MIN_IMPACT_EUR) and pct < -MIN_PCT_CHANGE and base > 0:
            out.append(Insight(
                kind="category_down", severity="good",
                title=f"{c.category} baja: {_eur(c.amount)} frente a {_eur(base)} habituales",
                detail=f"{_pct(pct)} respecto a los últimos {c.n_prev_months} meses. Si se mantiene, son {_eur(-delta)} menos al mes."
                if c.amount >= 0 else "Te han devuelto más de lo que has gastado ese mes: no es un ahorro que se repita.",
                impact=-delta if c.amount >= 0 else 0.0, link=link,
            ))
    return out


def recurring_insights(conn: sqlite3.Connection) -> list[Insight]:
    out: list[Insight] = []
    monthly = gastos_fijos(conn)[::-1]
    total_fixed = sum(m for _, _, m in monthly)
    small = [(k, c, m) for k, c, m in monthly if m <= umbral(SMALL_RECURRING_EUR)]
    if len(small) >= 3:
        s = sum(m for _, _, m in small)
        out.append(Insight(
            kind="small_recurring", severity="info",
            title=f"{len(small)} cargos pequeños recurrentes suman {_eur(s)} al mes",
            detail=f"Son {_eur(s * 12)} al año: " + ", ".join(legible(k) for k, _, _ in small[:6]) + ("…" if len(small) > 6 else "."),
            impact=s, link="/recurring",
        ))
    subs = [(k, m) for k, c, m in monthly if c == "Suscripciones"]
    if subs:
        s = sum(m for _, m in subs)
        out.append(Insight(
            kind="subscriptions", severity="info",
            title=f"Suscripciones: {_eur(s)} al mes, {_eur(s * 12)} al año",
            detail=", ".join(legible(k) for k, _ in subs[:6]) + ("…" if len(subs) > 6 else ""),
            impact=s, link="/transactions?category=Suscripciones",
        ))
    if total_fixed > 0:
        out.append(Insight(
            kind="fixed_total", severity="info",
            title=f"Tus gastos fijos rondan {_eur(total_fixed)} al mes",
            detail=f"{cuantos(len(monthly), 'cargo recurrente activo', 'cargos recurrentes activos')}. Es el suelo de gasto antes de decidir nada.",
            impact=0.0, link="/recurring",
        ))
    return out


def fees_insight(conn: sqlite3.Connection, month: str) -> Insight | None:
    """Las comisiones del año que acaba en `month`, o en el último día con datos: con un mes a medias saldrían once cobros mensuales, no doce."""
    end = min(periods.month_bounds(month)[1], periods.as_of_date(conn) or "9999")
    start = periods.add_days(periods.add_months(end, -12), 1)
    first = periods.first_date(conn) or start
    n = 12 if first <= start else max(1, round(periods.dias_entre(first, end) / 30.4))
    row = conn.execute(
        "SELECT COALESCE(-SUM(amount), 0) AS s, SUM(amount < 0) AS n FROM transactions"
        " WHERE category = 'Comisiones bancarias' AND flow_type = 'expense' AND date BETWEEN ? AND ?",
        (start, end),
    ).fetchone()
    if float(row["s"]) <= 0:
        return None
    return Insight(
        kind="fees", severity="warn",
        title=f"El banco te ha cobrado {_eur(float(row['s']))} en comisiones en {'un mes' if n == 1 else f'{n} meses'}",
        detail=f"{row['n']} {'cargo' if row['n'] == 1 else 'cargos'}. Casi siempre se pueden evitar cambiando de cuenta o de condiciones.",
        impact=float(row["s"]) / n, link="/transactions?category=Comisiones%20bancarias",
    )


def otros_insight(conn: sqlite3.Connection, report: MetricsReport, month: str) -> Insight | None:
    otros = next((c for c in report.categories if c.category == "Otros"), None)
    if otros is None or otros.pct < 8:
        return None
    return Insight(
        kind="otros", severity="info",
        title=f"{otros.pct:.0f} % del gasto del mes está en Otros ({_eur(otros.amount)})",
        detail="No se puede decidir sobre lo que no se identifica. Revisa esos comercios y corrígelos: "
               "tus correcciones se recuerdan para siempre.",
        impact=0.0, link="/merchants?mode=otros",
    )


def restaurants_insight(conn: sqlite3.Connection, month: str) -> Insight | None:
    first, last = periods.month_bounds(month)
    row = conn.execute(
        "SELECT COALESCE(-SUM(CASE WHEN subcategory = 'restaurantes' THEN amount END), 0) AS fuera,"
        " COALESCE(-SUM(amount), 0) AS total FROM transactions"
        " WHERE category = 'Alimentacion' AND flow_type = 'expense' AND date BETWEEN ? AND ?",
        (first, last),
    ).fetchone()
    fuera, total = float(row["fuera"]), float(row["total"])
    if total <= 0 or fuera / total < 0.35 or fuera < umbral(60):
        return None
    return Insight(
        kind="eating_out", severity="info",
        title=f"Comer fuera es el {_pct(fuera / total)} de tu gasto en alimentación ({_eur(fuera)})",
        detail="Reducirlo a la mitad serían " + _eur(fuera / 2) + " al mes.",
        impact=fuera / 2, link=f"/transactions?month={month}&category=Alimentacion",
    )


def _lista_meses(months: list[str]) -> str:
    """«septiembre, octubre y noviembre de 2026»: el año solo va en el último mes de cada año."""
    names = [MESES[int(m[5:7]) - 1] + ("" if m[:4] == sig[:4] else f" de {m[:4]}")
             for m, sig in zip(months, [*months[1:], ""], strict=True)]
    return " y ".join([", ".join(names[:-1]), names[-1]] if len(names) > 1 else names)


def savings_insights(conn: sqlite3.Connection, month: str, as_of: str, first: str | None) -> list[Insight]:
    out: list[Insight] = []
    # el propio mes también cuenta si ya está completo: sin él, «los últimos 6 meses» se dejaba el más reciente
    history = full_months_before(conn, periods.next_month(month), 6, as_of=as_of, first=first)
    if len(history) >= 3:
        # en un mes antiguo, «los últimos 6 meses» se leía como los de ahora
        antiguo = month < periods.prev_month(periods.month_of(as_of))
        hasta = f" hasta {_lista_meses([history[-1].month])}" if antiguo else ""
        ingresos, tasa = sum(h.income for h in history), history[-1].savings_rate
        negative = [h.month for h in history if h.net < 0]
        if ingresos > 0:  # la del conjunto: con la media de las tasas, un mes sin ingresos no contaba
            avg_rate = sum(h.net for h in history) / ingresos
            if avg_rate >= 0.2:
                sev, txt = "good", "Buen ritmo: por encima del 20 % recomendado."
            elif avg_rate >= 0.1:
                sev, txt = "info", "Aceptable; el objetivo habitual es el 20 %."
            else:
                sev, txt = "warn", "Por debajo del 10 %: poco margen ante un imprevisto."
            out.append(Insight(
                kind="savings_rate", severity=sev,
                title=f"Tasa de ahorro media de {_pct(avg_rate)} en los {'' if antiguo else 'últimos '}{len(history)} meses completos{hasta}",
                detail=f"{txt} Último mes completo: {_pct(tasa) if tasa is not None else 'sin ingresos'}.",
                impact=0.0,
            ))
        if negative:
            out.append(Insight(
                kind="negative_months", severity="bad",
                title=f"En {len(negative)} de los {'' if antiguo else 'últimos '}{len(history)} meses{hasta} gastaste más de lo que ingresaste",
                detail=f"{'Mes' if len(negative) == 1 else 'Meses'} en rojo: {_lista_meses(negative)}.",
                impact=0.0,
            ))
        variable = [h.variable_expenses for h in history]
        if len(variable) >= 4:
            older, newer = variable[: len(variable) // 2], variable[len(variable) // 2:]
            a, b = sum(older) / len(older), sum(newer) / len(newer)
            if a > 0 and (b - a) / a > MIN_PCT_CHANGE and b - a > umbral(MIN_IMPACT_EUR):
                out.append(Insight(
                    kind="variable_trend", severity="warn",
                    title=f"En los últimos meses el gasto variable va a más: {_eur(b)} al mes frente a {_eur(a)} hace unos meses",
                    detail="Tendencia de los últimos meses completos, sin contar recurrentes.",
                    impact=b - a, link="/trends",
                ))
    runway = runway_months(conn, as_of, first=first)
    if runway is not None:
        if runway < 1:
            sev, txt = "bad", "Menos de un mes de colchón: cualquier imprevisto te deja en negativo."
        elif runway < 3:
            sev, txt = "warn", "Lo habitual es tener de 3 a 6 meses de gastos ahorrados."
        else:
            sev, txt = "good", "Colchón razonable."
        out.append(Insight(
            kind="runway", severity=sev,
            title=f"Tu saldo cubre {f'{runway:.1f}'.replace('.', ',')} meses de gasto",
            detail=txt, impact=0.0,
        ))
    return out


def top_merchant_insight(conn: sqlite3.Connection, month: str, report: MetricsReport) -> Insight | None:
    first, last = periods.month_bounds(month)
    ph = ",".join("?" for _ in EXPENSE_FLOWS)
    row = conn.execute(
        f"SELECT {COMERCIO} AS k, SUM(amount < 0) AS n, -SUM(amount) AS t FROM transactions"
        f" WHERE date BETWEEN ? AND ? AND flow_type IN ({ph})"
        f" AND COALESCE(category, '') NOT IN ('Vivienda', 'Tarjeta de credito', 'Transferencias')"
        f" GROUP BY {COMERCIO} HAVING SUM(amount) < 0 ORDER BY t DESC LIMIT 1",
        (first, last, *EXPENSE_FLOWS),
    ).fetchone()
    if row is None or report.summary.expenses <= 0:
        return None
    share = float(row["t"]) / report.summary.expenses
    if share < 0.08:
        return None
    return Insight(
        kind="top_merchant", severity="info",
        title=f"{legible(row['k'])} se lleva el {_pct(share)} de tu gasto del mes ({_eur(float(row['t']))}, {'una vez' if row['n'] == 1 else str(row['n']) + ' veces'})",
        detail="Fuera de vivienda y tarjeta, es donde más se te va.",
        impact=0.0, link=f"/transactions?month={month}&key={quote(row['k'], safe='')}",
    )


def forecast_insight(conn: sqlite3.Connection, as_of: str, first: str | None, month: str) -> Insight | None:
    if periods.month_of(as_of) != month:
        return None
    f = forecast_month_end(conn, as_of, first=first)
    if f is None:
        return None
    sev = "good" if f.net >= 0 else "bad"
    return Insight(
        kind="month_end", severity=sev,
        title=f"Previsión a fin de mes: {_eur(f.expenses)} de gasto y {_eur(f.net)} de ahorro",
        detail=f"Llevas {_eur(f.spent)} el día {f.day} de {f.days_in_month}; quedan {_eur(f.fixed_pending)} en recurrentes "
               f"y unos {_eur(f.variable_expected_rest)} de gasto variable, al ritmo de {'el último mes completo' if f.history_months == 1 else f'los últimos {f.history_months} meses'}."
               + (f" Incluye lo que falta por ver de {'; '.join(f'{c} (extracto hasta el {int(d[8:])} de {MESES[int(d[5:7]) - 1]})' for c, d in f.sin_extracto.items())}."
                  if f.sin_extracto else ""),
        impact=0.0, link="/trends",
    )


def build_insights(conn: sqlite3.Connection, month: str | None = None) -> tuple[list[Insight], MetricsReport]:
    report = build_report(conn, month, n_months=12)
    as_of, m, first = report.as_of, report.month, periods.first_date(conn)
    items: list[Insight] = []
    fi = forecast_insight(conn, as_of, first, m)
    if fi:
        items.append(fi)
    items += category_insights(conn, report, m)
    for maybe in (top_merchant_insight(conn, m, report), restaurants_insight(conn, m),
                  otros_insight(conn, report, m), fees_insight(conn, m)):
        if maybe:
            items.append(maybe)
    items += recurring_insights(conn)
    items += savings_insights(conn, m, as_of, first)
    order = {"bad": 0, "warn": 1, "good": 2, "info": 3}
    items.sort(key=lambda i: (order[i.severity], -i.impact))
    return items, report


def spend_share(conn: sqlite3.Connection, months: list[str]) -> list[tuple[str, float, float]]:
    """(categoría, total, %) ordenado: dónde se ha ido el dinero en esos meses."""
    totals: dict[str, float] = {}
    for mth in months:
        for c, v in _spend_by_category(conn, mth).items():
            totals[c] = totals.get(c, 0.0) + v
    grand = sum(totals.values())
    return sorted(((c, v, v / grand * 100 if grand > 0 else 0.0) for c, v in totals.items() if round(v, 2)), key=lambda t: -t[1])
