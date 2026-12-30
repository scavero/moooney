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
from moooney.categorize.taxonomy import nombre_categoria
from moooney.dinero import eur as _eur
from moooney.dinero import redondea
from moooney.idioma import _, dia_y_mes, mes_y_anio, ngettext, nombre_mes, numero, por_ciento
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
    return por_ciento(v * 100)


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
            datos = {"categoría": nombre_categoria(c.category), "importe": _eur(c.amount), "media": _eur(base)}
            if not en_curso:
                title = (_("{categoría} se dispara: {importe} frente a {media} habituales", **datos) if redondea(base)
                         else _("{categoría} se dispara: {importe}, cuando de media no gastas en eso", **datos))
                partes = [_("Comparado con los últimos {n} meses completos.", n=c.n_prev_months)]
                if comercios:
                    partes.append(_("Sobre todo por {comercios} ({importe}), que no es un gasto de todos los meses.",
                                    comercios=_(" y ").join(legible(k) for k in comercios), importe=_eur(puntual)))
                    if redondea(delta - puntual) > 0:
                        partes.append(_("Quitando eso, volver a la media libera {importe} al mes.", importe=_eur(delta - puntual)))
                else:
                    partes.append(_("Volver a la media libera {importe} al mes.", importe=_eur(delta)))
                detail = " ".join(partes)
            else:
                title = (_("{categoría} ya supera un mes normal: {importe} frente a {media} de media", **datos) if redondea(base)
                         else _("{categoría} ya supera un mes normal: {importe}, cuando de media no gastas en eso", **datos))
                detail = _("A día {día} llevas {importe} más que la media de los últimos {n} meses completos, y el mes no ha terminado.",
                           día=int(report.as_of[8:10]), importe=_eur(delta), n=c.n_prev_months)
            out.append(Insight(kind="category_up", severity="warn", title=title, detail=detail,
                               impact=max(0.0, delta - puntual), link=link))
        elif full and delta < -umbral(MIN_IMPACT_EUR) and pct < -MIN_PCT_CHANGE and base > 0:
            out.append(Insight(
                kind="category_down", severity="good",
                title=_("{categoría} baja: {importe} frente a {media} habituales", categoría=nombre_categoria(c.category), importe=_eur(c.amount), media=_eur(base)),
                detail=_("{pct} respecto a los últimos {n} meses. Si se mantiene, son {importe} menos al mes.",
                         pct=_pct(pct), n=c.n_prev_months, importe=_eur(-delta))
                if c.amount >= 0 else _("Te han devuelto más de lo que has gastado ese mes: no es un ahorro que se repita."),
                impact=-delta if c.amount >= 0 else 0.0, link=link,
            ))
    return out


def recurring_insights(conn: sqlite3.Connection) -> list[Insight]:
    out: list[Insight] = []
    monthly = gastos_fijos(conn)[::-1]
    total_fixed = sum(m for *_resto, m in monthly)
    small = [(k, c, m) for k, c, m in monthly if m <= umbral(SMALL_RECURRING_EUR)]
    if len(small) >= 3:
        s = sum(m for *_resto, m in small)
        out.append(Insight(
            kind="small_recurring", severity="info",
            title=_("{n} cargos pequeños recurrentes suman {importe} al mes", n=len(small), importe=_eur(s)),
            detail=_("Son {importe} al año:", importe=_eur(s * 12)) + " " + ", ".join(legible(k) for k, *_resto in small[:6]) + ("…" if len(small) > 6 else "."),
            impact=s, link="/recurring",
        ))
    subs = [(k, m) for k, c, m in monthly if c == "Suscripciones"]
    if subs:
        s = sum(m for _k, m in subs)
        out.append(Insight(
            kind="subscriptions", severity="info",
            title=_("Suscripciones: {mes} al mes, {año} al año", mes=_eur(s), año=_eur(s * 12)),
            detail=", ".join(legible(k) for k, _m in subs[:6]) + ("…" if len(subs) > 6 else ""),
            impact=s, link="/transactions?category=Suscripciones",
        ))
    if total_fixed > 0:
        out.append(Insight(
            kind="fixed_total", severity="info",
            title=_("Tus gastos fijos rondan {importe} al mes", importe=_eur(total_fixed)),
            detail=ngettext("{n} cargo recurrente activo. Es el suelo de gasto antes de decidir nada.",
                            "{n} cargos recurrentes activos. Es el suelo de gasto antes de decidir nada.", len(monthly)),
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
        title=ngettext("El banco te ha cobrado {importe} en comisiones en un mes", "El banco te ha cobrado {importe} en comisiones en {n} meses",
                       n, importe=_eur(float(row["s"]))),
        detail=ngettext("{n} cargo. Casi siempre se pueden evitar cambiando de cuenta o de condiciones.",
                        "{n} cargos. Casi siempre se pueden evitar cambiando de cuenta o de condiciones.", row["n"]),
        impact=float(row["s"]) / n, link="/transactions?category=Comisiones%20bancarias",
    )


def otros_insight(conn: sqlite3.Connection, report: MetricsReport, month: str) -> Insight | None:
    otros = next((c for c in report.categories if c.category == "Otros"), None)
    if otros is None or otros.pct < 8:
        return None
    return Insight(
        kind="otros", severity="info",
        title=_("{pct} del gasto del mes está en Otros ({importe})", pct=por_ciento(otros.pct), importe=_eur(otros.amount)),
        detail=_("No se puede decidir sobre lo que no se identifica. Revisa esos comercios y corrígelos: "
                 "tus correcciones se recuerdan para siempre."),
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
        title=_("Comer fuera es el {pct} de tu gasto en alimentación ({importe})", pct=_pct(fuera / total), importe=_eur(fuera)),
        detail=_("Reducirlo a la mitad serían {importe} al mes.", importe=_eur(fuera / 2)),
        impact=fuera / 2, link=f"/transactions?month={month}&category=Alimentacion",
    )


def _lista_meses(months: list[str]) -> str:
    """«septiembre, octubre y noviembre de 2026»: el año solo va en el último mes de cada año."""
    names = [nombre_mes(int(m[5:7])) if m[:4] == sig[:4] else mes_y_anio(m, de=True)
             for m, sig in zip(months, [*months[1:], ""], strict=True)]
    return _(" y ").join([", ".join(names[:-1]), names[-1]] if len(names) > 1 else names)


def savings_insights(conn: sqlite3.Connection, month: str, as_of: str, first: str | None) -> list[Insight]:
    out: list[Insight] = []
    # el propio mes también cuenta si ya está completo: sin él, «los últimos 6 meses» se dejaba el más reciente
    history = full_months_before(conn, periods.next_month(month), 6, as_of=as_of, first=first)
    if len(history) >= 3:
        # en un mes antiguo, «los últimos 6 meses» se leía como los de ahora
        antiguo = month < periods.prev_month(periods.month_of(as_of))
        hasta = _lista_meses([history[-1].month])
        ingresos, tasa = sum(h.income for h in history), history[-1].savings_rate
        negative = [h.month for h in history if h.net < 0]
        if ingresos > 0:  # la del conjunto: con la media de las tasas, un mes sin ingresos no contaba
            avg_rate = sum(h.net for h in history) / ingresos
            if avg_rate >= 0.2:
                sev, txt = "good", _("Buen ritmo: por encima del 20 % recomendado.")
            elif avg_rate >= 0.1:
                sev, txt = "info", _("Aceptable; el objetivo habitual es el 20 %.")
            else:
                sev, txt = "warn", _("Por debajo del 10 %: poco margen ante un imprevisto.")
            out.append(Insight(
                kind="savings_rate", severity=sev,
                title=_("Tasa de ahorro media de {pct} en los {n} meses completos hasta {mes}", pct=_pct(avg_rate), n=len(history), mes=hasta) if antiguo
                else _("Tasa de ahorro media de {pct} en los últimos {n} meses completos", pct=_pct(avg_rate), n=len(history)),
                detail=txt + " " + (_("Último mes completo: {pct}.", pct=_pct(tasa)) if tasa is not None else _("Último mes completo: sin ingresos.")),
                impact=0.0,
            ))
        if negative:
            out.append(Insight(
                kind="negative_months", severity="bad",
                title=_("En {n} de los {total} meses hasta {mes} gastaste más de lo que ingresaste", n=len(negative), total=len(history), mes=hasta) if antiguo
                else _("En {n} de los últimos {total} meses gastaste más de lo que ingresaste", n=len(negative), total=len(history)),
                detail=ngettext("Mes en rojo: {meses}.", "Meses en rojo: {meses}.", len(negative), meses=_lista_meses(negative)),
                impact=0.0,
            ))
        variable = [h.variable_expenses for h in history]
        if len(variable) >= 4:
            older, newer = variable[: len(variable) // 2], variable[len(variable) // 2:]
            a, b = sum(older) / len(older), sum(newer) / len(newer)
            if a > 0 and (b - a) / a > MIN_PCT_CHANGE and b - a > umbral(MIN_IMPACT_EUR):
                out.append(Insight(
                    kind="variable_trend", severity="warn",
                    title=_("En los últimos meses el gasto variable va a más: {ahora} al mes frente a {antes} hace unos meses", ahora=_eur(b), antes=_eur(a)),
                    detail=_("Tendencia de los últimos meses completos, sin contar recurrentes."),
                    impact=b - a, link="/trends",
                ))
    runway = runway_months(conn, as_of, first=first)
    if runway is not None:
        if runway < 1:
            sev, txt = "bad", _("Menos de un mes de colchón: cualquier imprevisto te deja en negativo.")
        elif runway < 3:
            sev, txt = "warn", _("Lo habitual es tener de 3 a 6 meses de gastos ahorrados.")
        else:
            sev, txt = "good", _("Colchón razonable.")
        out.append(Insight(
            kind="runway", severity=sev,
            title=_("Tu saldo cubre {n} meses de gasto", n=numero(runway, 1)),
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
        title=ngettext("{comercio} se lleva el {pct} de tu gasto del mes ({importe}, una vez)", "{comercio} se lleva el {pct} de tu gasto del mes ({importe}, {n} veces)",
                       row["n"], comercio=legible(row["k"]), pct=_pct(share), importe=_eur(float(row["t"]))),
        detail=_("Fuera de vivienda y tarjeta, es donde más se te va."),
        impact=0.0, link=f"/transactions?month={month}&key={quote(row['k'], safe='')}",
    )


def forecast_insight(conn: sqlite3.Connection, as_of: str, first: str | None, month: str) -> Insight | None:
    if periods.month_of(as_of) != month:
        return None
    f = forecast_month_end(conn, as_of, first=first)
    if f is None:
        return None
    sev = "good" if f.net >= 0 else "bad"
    detalle = [ngettext("Llevas {gastado} el día {día} de {días}; quedan {fijo} en recurrentes y unos {variable} de gasto variable, al ritmo del último mes completo.",
                        "Llevas {gastado} el día {día} de {días}; quedan {fijo} en recurrentes y unos {variable} de gasto variable, al ritmo de los últimos {n} meses.",
                        f.history_months, gastado=_eur(f.spent), día=f.day, días=f.days_in_month, fijo=_eur(f.fixed_pending),
                        variable=_eur(f.variable_expected_rest))]
    if f.sin_extracto:
        cuentas = "; ".join(_("{cuenta} (extracto hasta el {día})", cuenta=c, día=dia_y_mes(d, corto=False)) for c, d in f.sin_extracto.items())
        detalle.append(_("Incluye lo que falta por ver de {cuentas}.", cuentas=cuentas))
    return Insight(
        kind="month_end", severity=sev,
        title=_("Previsión a fin de mes: {gasto} de gasto y {ahorro} de ahorro", gasto=_eur(f.expenses), ahorro=_eur(f.net)),
        detail=" ".join(detalle),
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
