"""Informe mensual con consejos.

Lo escribe la app, sin ningún modelo, con los agregados del mes: resumen, categorías con su variación y el comercio que más pesa,
hallazgos, alertas y previsión. No se guarda: se escribe al pedirlo, siempre con los datos de ese momento.
"""

import sqlite3
from functools import partial

from moooney.analytics import alerts as alerts_mod
from moooney.analytics import forecast as forecast_mod
from moooney.analytics import periods
from moooney.analytics.insights import build_insights
from moooney.analytics.metrics import ahorro_movido
from moooney.analytics.period_summary import top_merchants_between
from moooney.analytics.trends import en_markdown, nombre_mes
from moooney.categorize.taxonomy import nombre_categoria
from moooney.dinero import eur, redondea
from moooney.idioma import _, por_ciento
from moooney.nombres import legible, legible_al_principio
from moooney.web.queries import cambio_del_mes, gasto_proximos_meses

DE_HOY = {"runway", "small_recurring", "subscriptions", "fixed_total"}  # hallazgos con el saldo y los recurrentes de hoy


def build_payload(conn: sqlite3.Connection, month: str | None = None) -> dict:
    """Los datos del informe, con las mismas cifras que enseña la app."""
    insights, report = build_insights(conn, month)
    m, as_of = report.month, report.as_of
    first = periods.first_date(conn)
    # lo que se calcula a día de hoy solo va en el informe del mes en curso y en el del anterior
    reciente = m >= periods.prev_month(periods.month_of(as_of))
    s, (cambios, frente_a) = report.summary, cambio_del_mes(conn, report)  # la misma comparación que el Resumen
    principal: dict[str, dict] = {}
    for r in top_merchants_between(conn, *periods.month_bounds(m), limit=-1):  # -1: sin límite
        principal.setdefault(r["category"] or "(sin categoría)", {"comercio": legible(r["key"]), "importe": redondea(r["total"])})
    payload: dict = {
        "mes": m,
        "datos_hasta": as_of,
        "mes_completo": s.full_month, "en_curso": s.ongoing, "frente_a": frente_a,
        "resumen": {
            "ingresos": redondea(s.income, 2), "gastos": redondea(s.expenses, 2),
            "ahorro_neto": redondea(s.net, 2), **ahorro_movido(s.investment),
        },
        "categorias": [
            {"categoria": c.category, "importe": redondea(c.amount), "pct": redondea(c.pct),
             "vs_media": cambios.get(c.category),
             "comercio_principal": principal.get(c.category)}
            for c in report.categories
        ],
        "hallazgos": [
            {"nivel": i.severity, "titulo": i.title, "detalle": i.detail,
             "impacto_eur_mes": redondea(i.impact)}
            for i in [i for i in insights if reciente or i.kind not in DE_HOY][:10]
        ],
        "alertas_pendientes": [
            {"nivel": a["severity"], "mensaje": legible_al_principio(a["message"])}
            for a in [a for a in alerts_mod.pending_alerts(conn) if a["date"][:7] == m][:10]
        ],
    }
    if periods.month_of(as_of) == m and (f := forecast_mod.forecast_month_end(conn, as_of, first=first)):
        payload["prevision_fin_de_mes"] = {
            "gastos": redondea(f.expenses), "ingresos": redondea(f.income), "ahorro": redondea(f.net),
        }
    payload["gasto_proximos_meses"] = gasto_proximos_meses(conn, as_of, first) if reciente else []
    return payload


def colchon_tramo(runway: float | None) -> str | None:
    if runway is None:
        return None
    return next(label for top, label in ((1, "menos de 1"), (3, "1 a 3"), (6, "3 a 6"), (12, "6 a 12"),
                                         (float("inf"), "más de 12")) if runway < top)


def frases(p: dict) -> dict[str, list[str]]:
    """El informe: cada frase, con sus cifras puestas."""
    r, entero = p["resumen"], p["mes_completo"]
    net = r["ahorro_neto"]
    exacto = partial(eur, decimales=2)  # ingresos, gastos y ahorro van juntos: con céntimos, la resta cuadra a la vista
    if not p["en_curso"]:
        saldo = _("ahorraste {importe}", importe=exacto(net)) if net >= 0 else _("gastaste {importe} más de lo que entró", importe=exacto(-net))
        mes = _("En {mes} ingresaste {ingresos} y gastaste {gastos}: {saldo}.",
                mes=nombre_mes(p["mes"]), ingresos=exacto(r["ingresos"]), gastos=exacto(r["gastos"]), saldo=saldo)
    else:  # se dice hasta qué día, para no leerlo como un mes entero
        saldo = _("llevas ahorrados {importe}", importe=exacto(net)) if net >= 0 else _("llevas gastados {importe} más de lo que entró", importe=exacto(-net))
        mes = _("En {mes}, hasta el día {día}, has ingresado {ingresos} y gastado {gastos}: {saldo}.", mes=nombre_mes(p["mes"]),
                día=int(p["datos_hasta"][8:10]), ingresos=exacto(r["ingresos"]), gastos=exacto(r["gastos"]), saldo=saldo)
    if v := r.get("sacado_de_ahorro_o_inversion"):
        mes += _(" Además, sacaste {importe} de tus ahorros o inversiones.", importe=exacto(v))
    elif v := r.get("apartado_a_ahorro_o_inversion"):
        mes += _(" Además, apartaste {importe} a ahorro o inversión.", importe=exacto(v))
    if not entero and not p["en_curso"]:
        mes += _(" Puede que falten movimientos de ese mes en tus datos.")

    def gasto(c: dict) -> str:
        if c["importe"] < 0:
            return _("**{categoría}**: te han devuelto {importe} más de lo que has gastado.", categoría=nombre_categoria(c["categoria"]), importe=eur(-c["importe"]))
        vs, top = c["vs_media"], c["comercio_principal"]
        datos = {"importe": eur(abs(vs or 0)), "referencia": p["frente_a"]}
        return (_("**{categoría}**: {importe}, el {pct} del gasto", categoría=nombre_categoria(c["categoria"]), importe=eur(c["importe"]), pct=por_ciento(c["pct"]))
                + ("" if vs is None else _("; igual que su {referencia}", referencia=p["frente_a"]) if vs == 0
                   else _("; {importe} más que su {referencia}", **datos) if vs > 0 else _("; {importe} menos que su {referencia}", **datos))
                + (_(". Lo que más pesa es {comercio}, con {importe}.", comercio=top["comercio"], importe=eur(top["importe"])) if top else "."))

    def hallazgo(h: dict) -> str:
        return f"**{h['titulo']}.** {h['detalle']}" + ("" if h["detalle"].endswith((".", "…")) else ".")

    mejorables = [h for h in p["hallazgos"] if h["nivel"] != "good"]
    acciones = sorted((h for h in mejorables if h["impacto_eur_mes"] > 0), key=lambda h: -h["impacto_eur_mes"])
    vigilar = [f"**{ {'critical': _('Importante'), 'warning': _('Aviso')}.get(a['nivel'], _('Dato')) }**: {a['mensaje'].rstrip('.')}."
               for a in p["alertas_pendientes"][:3]] or [_("Sin avisos pendientes.")]
    if f := p.get("prevision_fin_de_mes"):
        fin = _("ahorrarías {importe}", importe=eur(f["ahorro"])) if f["ahorro"] >= 0 else _("gastarías {importe} más de lo que entra", importe=eur(-f["ahorro"]))
        vigilar.append(_("**Previsión a fin de mes**: {gastos} de gasto y {ingresos} de ingresos; {saldo}.",
                         gastos=eur(f["gastos"]), ingresos=eur(f["ingresos"]), saldo=fin))
    if f := next(iter(p["gasto_proximos_meses"]), None):
        vigilar.append(_("**Gasto previsto en {mes}**: {importe}, entre {mínimo} y {máximo}.", mes=nombre_mes(f["mes"]),
                         importe=eur(f["gasto_previsto"]), mínimo=eur(f["entre"][0]), máximo=eur(f["entre"][1])))
    return {_("En una frase"): [mes], _("Dónde se va el dinero"): [gasto(c) for c in p["categorias"][:5]] or [_("Sin gastos este mes.")],
            _("Qué haría yo"): [hallazgo(h) for h in acciones[:5] or mejorables[:3]] or [_("Nada que recortar a la vista.")], _("Vigilar"): vigilar}


def informe(conn: sqlite3.Connection, month: str | None = None) -> str:
    """El informe del mes, en Markdown."""
    return en_markdown(frases(build_payload(conn, month)))
