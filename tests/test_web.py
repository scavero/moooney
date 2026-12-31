"""Fase 4: la web sobre la base de demostración (sintética). Sin red: offline forzado."""

import html
import json
import os
import re
import sqlite3
import time
from datetime import date
from pathlib import Path
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient

from moooney.db import repo
from moooney.demo import build_demo, generate_transactions
from moooney.nombres import legible
from moooney.web import auth
from moooney.web.app import create_app, eur, eur_cts

REPO_CONFIG = Path(__file__).resolve().parent.parent / "config"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    settings_path = build_demo(tmp_path / "demo", source_config=REPO_CONFIG, months=8)
    app = create_app(settings_path)
    with TestClient(app) as c:
        yield c


def test_demo_es_determinista_y_coherente():
    a = generate_transactions(months=3)
    b = generate_transactions(months=3)
    assert a == b
    assert all(r["balance"] is not None for r in a)
    assert any(r["flow_type"] == "income" for r in a)


def test_formato_euro():
    assert eur(1234.6) == "1.235\u00a0€"
    assert eur(-42.1, 2) == "-42,10\u00a0€"
    assert eur(None) == "—"
    assert str(eur_cts(-4708.09)) == '−4.708<small class="cts">,09</small>\u00a0€'  # sin etiquetas, la misma cifra que eur(…, 2)


def test_paginas_principales_responden(client):
    for path in ("/", "/trends", "/trends?category=Alimentacion", "/transactions", "/merchants", "/merchants?mode=all", "/recurring",
                 "/recurring?all=1", "/budgets", "/alerts", "/alerts?all=1", "/pipeline"):
        r = client.get(path)
        assert r.status_code == 200, path
        assert "moooney" in r.text
    r = client.get("/?month=2026-09")
    assert r.status_code == 200 and "2026-09" in r.text and "Para mirar" in r.text
    assert 'class="verdict-figure' in r.text and ("has ahorrado" in r.text or "Has ahorrado" in r.text or "gastado" in r.text)
    r = client.get("/trends")
    assert "Gasto previsto fin de mes" in r.text and "Dónde se ha ido" in r.text
    assert "Qué está cambiando" in r.text and "Lo que está cambiando" in r.text and "rango probable" in r.text
    assert 'id="jump-panel"' in r.text  # el panel donde summary.js abre el detalle de la tarjeta elegida
    r = client.get("/transactions?month=2026-09&category=Alimentacion&q=MERCADONA")
    assert r.status_code == 200 and "MERCADONA" in r.text


def test_las_medias_de_tendencias_no_cuentan_el_mes_a_medias(client, tmp_path):
    """«Dónde se ha ido» y «Mapa mes a mes» dividen lo gastado en los meses completos entre cuántos son (la demo tiene menos de 12)."""
    def tarjetas():
        html = client.get("/trends").text
        reparto = html[html.index("Dónde se ha ido"):html.index("Entra y sale")]
        media, n = re.search(r'<strong class="jvalue">([^<]+)</strong>\s*<span class="concept">al mes, en (\d+) meses completos', html).groups()
        return reparto, media, int(n)

    db = sqlite3.connect(tmp_path / "demo" / "moooney.db")
    antes = tarjetas()
    db.execute("UPDATE transactions SET amount = amount * 10 WHERE date >= '2026-10-01' AND flow_type = 'expense'")
    db.commit()
    assert tarjetas() == antes
    primero, = db.execute("SELECT MIN(date) FROM transactions").fetchone()
    desde = primero if primero.endswith("-01") else f"{primero[:8]}99"  # el primer mes, si empieza a medias, tampoco cuenta
    gasto, meses = db.execute("SELECT -SUM(amount), COUNT(DISTINCT substr(date, 1, 7)) FROM transactions WHERE date >= ? AND date < '2026-10-01'"
                              " AND flow_type IN ('expense', 'card_settlement')", (desde,)).fetchone()
    assert (antes[1], antes[2]) == (eur(gasto / meses), meses) and meses < 12


def test_el_mapa_ensena_los_meses_de_la_media_y_marca_el_que_esta_a_medias(tmp_path, monkeypatch):
    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    settings_path = build_demo(tmp_path / "demo", source_config=REPO_CONFIG, months=16)
    db = sqlite3.connect(tmp_path / "demo" / "moooney.db")

    def cabecera(c):
        html = c.get("/trends").text
        mapa = html[html.index('class="heat-table"'):]
        return [m + (" a medias" if marca else "") for m, marca in re.findall(r'<th class="num">([^<]+)(<br><span[^>]*>a medias)?', mapa[:mapa.index("</tr>")])]

    with TestClient(create_app(settings_path)) as c:
        meses = ["oct 25", "nov 25", "dic 25", "ene 26", "feb 26", "mar 26", "abr 26", "may 26", "jun 26", "jul 26", "ago 26", "sep 26"]
        assert cabecera(c) == [*meses, "oct 26 a medias", "Media 3m"]
        db.execute("DELETE FROM transactions WHERE date >= '2026-10-01'")
        db.execute("UPDATE transactions SET date = '2026-09-30' WHERE id = (SELECT id FROM transactions ORDER BY date DESC LIMIT 1)")
        db.commit()
        assert cabecera(c) == [*meses, "Media 3m"]  # con el último mes completo, los 12 de la media y ninguno más


def test_movimientos_con_color_por_categoria_y_agrupables(client):
    """Cada movimiento lleva un punto del color de su categoría y la lista se agrupa por categoría."""
    r = client.get("/transactions?month=2026-09")
    assert r.status_code == 200 and 'class="cat-dot"' in r.text  # el color también en la vista por día
    assert "Por día" in r.text and "Por categoría" in r.text and 'class="pager"' not in r.text  # una sola página
    assert 'class="pager"' in client.get("/transactions").text
    r = client.get("/transactions?month=2026-09&group=cat")
    assert r.status_code == 200
    assert "Ver los" in r.text and "--cat-" in r.text  # cada categoría enlaza a sus movimientos, con color
    assert 'class="pager"' not in r.text  # en «por categoría» no hay páginas: agrupa el filtro entero


def test_no_se_navega_a_meses_sin_datos(client):
    """Las flechas se paran en el primer y el último mes con datos, y una URL fuera de rango vuelve dentro."""
    for page in ("/", "/budgets", "/report"):
        r = client.get(page)
        assert "es el último mes con datos" in r.text and 'aria-label="mes siguiente"' not in r.text, page
        assert 'aria-label="mes anterior"' in r.text
        futuro = client.get(page, params={"month": "2031-01"})
        assert futuro.status_code == 200 and "es el último mes con datos" in futuro.text, page
        pasado = client.get(page, params={"month": "1999-01"})
        assert "no hay datos anteriores" in pasado.text and 'aria-label="mes siguiente"' in pasado.text, page
    assert client.get("/", params={"month": "basura"}).status_code == 200


def test_navegacion_movil(client):
    """Barra inferior con cuatro accesos y «Más», que controla el menú completo y se marca fuera de ellos."""
    r = client.get("/")
    assert 'class="tabbar"' in r.text and 'aria-controls="side-nav"' in r.text and "viewport-fit=cover" in r.text
    assert 'id="more-btn" class=""' in r.text
    assert 'id="more-btn" class="active"' in client.get("/budgets").text
    assert 'id="more-btn" class=""' in client.get("/transactions").text


def test_correccion_de_categoria_aplica_a_movimientos(client):
    r = client.post("/merchants/TIENDA RARA XYZ/category", data={"category": "Compras", "flow_type": ""})
    assert r.status_code == 200
    assert "corregido por ti" in r.text and "✓ " in r.text and "mov." in r.text
    r = client.get("/transactions?key=TIENDA%20RARA%20XYZ")
    # cada fila lleva un select con todas las categorías; la seleccionada debe ser la corregida
    assert 'value="Compras" selected' in r.text and 'value="Otros" selected' not in r.text
    r = client.post("/merchants/TIENDA RARA XYZ/category", data={"category": "NoExiste"})
    assert r.status_code == 400
    # categoría y subcategoría van juntas en un solo desplegable, en Comercios y en Movimientos
    r = client.post("/merchants/TIENDA RARA XYZ/category", data={"category": "Compras|online"})
    assert 'value="Compras|online" selected' in r.text and 'name="subcategory"' not in r.text
    assert 'value="Compras|online" selected' in client.get("/transactions?key=TIENDA%20RARA%20XYZ").text


def test_correccion_se_puede_deshacer(client, tmp_path):
    """El toast de la corrección ofrece «Deshacer» y la ruta undo=1 devuelve la clasificación previa."""
    r = client.post("/merchants/MERCADONA/category", data={"category": "Compras|online"})
    toast = r.headers.get("X-Toast", "")
    assert "Deshacer" in toast and "undo=1" in toast
    r = client.get("/transactions", params={"key": "MERCADONA", "undo": "1"}, headers={"Referer": "http://testserver/merchants"}, follow_redirects=True)
    assert r.status_code == 200 and "Corrección deshecha" in r.text
    assert 'hx-get="/transactions?key=MERCADONA" hx-trigger="tx-changed' in r.text  # otra corrección aquí se lleva el aviso
    # la clave vuelve a la clasificación de la cascada determinista (regla), no a la manual
    conn = sqlite3.connect(tmp_path / "demo" / "moooney.db")
    row = conn.execute("SELECT category, source FROM merchants WHERE key = 'MERCADONA'").fetchone()
    conn.close()
    assert row == ("Alimentacion", "rule")


def _dudoso(html):
    """La clave del comercio que toca revisar: en la página se lee su nombre, y la clave va en el formulario."""
    return unquote(re.search(r'hx-post="/merchants/([^/"]+)/category"', html[html.index('<h2 class="key">'):])[1])


def test_deshacer_devuelve_lo_que_dijo_el_modelo(client, tmp_path):
    """En la cola de dudosos no hay regla que lo recupere: sin guardar lo anterior se quedaba sin categoría."""
    def estado():
        conn = sqlite3.connect(tmp_path / "demo" / "moooney.db")
        try:
            return (conn.execute("SELECT category, subcategory, flow_type, source, confidence FROM merchants WHERE key = ?", (key,)).fetchall(),
                    conn.execute("SELECT DISTINCT category, subcategory, flow_type FROM transactions WHERE concept_clean = ?", (key,)).fetchall())
        finally:
            conn.close()
    key = _dudoso(client.get("/merchants").text)
    antes = estado()
    assert antes[0][0][3] not in ("user", "rule") and antes[1][0][0]
    client.post(f"/merchants/{key}/category", data={"category": "Compras|online"})
    assert estado() != antes
    client.get("/transactions", params={"key": key, "undo": "1"}, headers={"Referer": "http://testserver/merchants"})
    assert estado() == antes
    client.get("/transactions", params={"key": key, "undo": "1"}, headers={"Referer": "http://testserver/merchants"})  # repetirlo no cambia nada
    assert estado() == antes
    # corregir dos veces: se vuelve a la primera corrección, no más atrás
    client.post(f"/merchants/{key}/category", data={"category": "Compras|online"})
    primera = estado()
    client.post(f"/merchants/{key}/category", data={"category": "Ocio|cultura"})
    client.get("/transactions", params={"key": key, "undo": "1"}, headers={"Referer": "http://testserver/merchants"})
    assert estado() == primera


def _sin_limites(client):
    """La demo trae límites puestos; estas pruebas empiezan sin ninguno."""
    for c in ("Alimentacion", "Transporte", "Compras", "Ocio"):
        client.post(f"/budgets/{c}", data={"amount": 0, "month": "2026-10"})


def test_presupuestos_proponer_y_fijar(client):
    _sin_limites(client)
    r = client.get("/budgets")
    assert "Proponer presupuesto" in r.text
    r = client.post("/budgets/propose", data={"months": 6, "cut": 10}, follow_redirects=True)  # recorte en %
    assert r.status_code == 200 and "Proyección fin de mes" in r.text and "Mes transcurrido" in r.text
    assert "Alimentacion" in r.text
    r = client.post("/budgets/Ocio", data={"amount": 50, "month": "2026-10"})
    assert r.status_code == 200 and "Ocio" in r.text and 'value="50"' in r.text
    r = client.post("/budgets/Ocio", data={"amount": 0, "month": "2026-10"})
    assert r.status_code == 200 and "Límite de Ocio" not in r.text and '<option value="Ocio">' in r.text  # vuelve a «Añadir»


def test_guardar_un_limite_repinta_todo_el_bloque(client):
    """Las cifras de arriba, la tabla y la lista de «Añadir» salen de los límites: si solo volviera la fila, se quedarían viejas."""
    _sin_limites(client)
    assert "Todavía no hay presupuestos" in client.get("/budgets").text
    r = client.post("/budgets/Compras", data={"amount": 50, "month": "2026-10"})
    assert 'id="budgets"' in r.text and "de 50\u00a0€ de límite" in r.text and "Todavía no hay" not in r.text
    assert '<option value="Compras">' not in r.text and r.text.count("Límite de Compras") == 1
    r = client.post("/budgets/Compras", data={"amount": 0, "month": "2026-10"})
    assert "Todavía no hay presupuestos" in r.text and "Sin límites definidos" in r.text


def test_un_limite_vacio_negativo_o_de_un_mes_cerrado_no_se_guarda(client):
    client.post("/budgets/Compras", data={"amount": 50, "month": "2026-10"})
    for datos in ({"amount": "", "month": "2026-10"}, {"month": "2026-10"}, {"amount": "-20", "month": "2026-10"}, {"amount": "nan"},
                  {"amount": "1e300"}, {"amount": "doce"}, {"amount": "100", "month": "2026-09"}, {"amount": "0", "month": "2026-09"}):
        r = client.post("/budgets/Compras", data=datos)
        assert r.status_code == 400 and r.headers["X-Toast"], datos
        assert "con 0 se quita" in r.text or "ya está cerrado" in r.text, datos
        assert 'value="50"' in client.get("/budgets").text, datos
    cerrado = client.get("/budgets?month=2026-09").text
    assert "50\u00a0€" in cerrado and 'name="amount"' not in cerrado and "/budgets/propose" not in cerrado
    assert "Límite de Compras" not in client.post("/budgets/Compras", data={"amount": "0.4"}).text  # menos de 1 € es 0: se quita
    assert "Todavía no hay presupuestos" not in client.get("/budgets?month=2026-09").text  # de un mes cerrado no se propone nada


def test_mas_devoluciones_que_gasto_se_dice_con_palabras(client):
    from moooney.db import repo

    _sin_limites(client)
    conn = repo.connect(client.app.state.moooney.settings.paths.db_path)
    with conn:
        conn.execute("INSERT INTO transactions (fingerprint, date, concept, concept_clean, amount, account, created_at, category, flow_type)"
                     " SELECT 'dev', MAX(date), 'X', 'DEVOLUCION FALSA', 5000, 'c', 't', 'Compras', 'expense' FROM transactions")
    r = client.post("/budgets/Compras", data={"amount": 25})
    fila = r.text.split('id="budget-rows"')[1].split("</tr>")[0]
    assert "Te han devuelto" in fila and "de 25\u00a0€" not in fila and "%</span>" not in fila


def test_cambiar_el_limite_retira_su_aviso(client):
    from moooney.db import repo

    conn = repo.connect(client.app.state.moooney.settings.paths.db_path)

    def avisos():
        client.get("/alerts")
        return conn.execute("SELECT COUNT(*) FROM alerts WHERE dedup_key LIKE 'budget_%|Alimentacion|' ||"
                            " (SELECT substr(MAX(date), 1, 7) FROM transactions)").fetchone()[0]

    client.post("/budgets/Alimentacion", data={"amount": 1})
    assert avisos() == 1
    client.post("/budgets/Alimentacion", data={"amount": 99999})
    assert avisos() == 0
    client.post("/budgets/Alimentacion", data={"amount": 2})
    assert avisos() == 1  # el límite nuevo también se supera: vuelve


def test_presupuestos_dice_si_vas_ritmo(client):
    """El desvío a fecha de hoy se dice en palabras (color + texto, no solo color de marca)."""
    client.post("/budgets/propose", data={"months": 6, "cut": 10})
    r = client.get("/budgets")
    assert 'class="pace' in r.text
    assert "Con tu gasto habitual te pasas" in r.text and "Con tu gasto habitual te sobran" in r.text


def test_el_resumen_lleva_la_tendencia_mes_a_mes(client):
    """Sparkline de los últimos meses y delta frente al mes anterior en los KPI de flujo."""
    r = client.get("/")
    assert '<svg class="spark"' in r.text
    assert re.search(r'class="mom (pos|neg)"', r.text)
    assert "vs " in r.text


def test_controles_de_accesibilidad(client):
    """Paleta Okabe–Ito opcional en Ajustes, botón de actualizar y barra de carga de navegaciones."""
    r = client.get("/settings")
    assert 'data-palette-btn="okabe"' in r.text and "Okabe–Ito" in r.text
    assert "moooney-palette" in r.text  # la preferencia se guarda en el navegador
    r = client.get("/")
    assert "Actualizar" in r.text and 'id="nav-progress"' in r.text
    r = client.get("/transactions")
    assert "tx-wrap" in r.text  # la cabecera del día se fija en escritorio ancho


def test_elegir_periodo_aterriza_arriba(client):
    """Al elegir periodo la vista cambia por completo de alto; conservando el scroll, todo el contenido
    se reacomodaba bajo el lector («la página se mueve sola»). Toda elección de periodo (selector de
    tipo, desplegable, tira de barras, tabla «Mes a mes», gráficas) aterriza arriba del nuevo resumen
    (show:window:top, como el selector móvil de siempre)."""
    css = (Path(__file__).resolve().parents[1] / "src" / "moooney" / "web" / "static" / "app.css").read_text(encoding="utf-8")
    assert "period-busy" not in css  # el experimento de fijar la tira con sticky se retiró
    for path in ("/", "/?period=2026-Q4", "/?period=2026"):
        r = client.get(path)
        assert r.status_code == 200
        assert "app.css?v=129" in r.text
        assert "resumen-top" in r.text  # el selector queda en la fila del título en todas las vistas
        for nodo in ('<div class="period-nav"', '<nav class="mbars"'):
            attrs = re.search(re.escape(nodo) + r"([^>]*)>", r.text)
            assert attrs and "show:window:top" in attrs.group(1), (path, nodo)
    assert "show:window:top" in client.get("/").text  # el default de window.go (gráficas) también
    r = client.get("/")
    assert "beforeSwap" in r.text and "scrollTo(0, 0)" in r.text  # sube antes de insertar: nada se reacomoda bajo el lector


def test_abrir_resumen_o_avisos_retira_lo_que_ya_no_es_verdad(client):
    from moooney.db import repo

    conn = repo.connect(client.app.state.moooney.settings.paths.db_path)
    for ruta in ("/", "/alerts"):
        with conn:
            conn.execute("INSERT INTO alerts (type, severity, date, message, dedup_key) SELECT 'new_recurring', 'critical', MAX(date),"
                         " 'NUBE FALSA: nuevo cargo', 'new_recurring|NUBE FALSA' FROM transactions")
        assert "NUBE FALSA" not in client.get(ruta).text


def test_alertas_y_marcar_vistas(client):
    r = client.get("/alerts")
    assert r.status_code == 200
    # una sola lista, con el tipo en palabras y nunca el identificador interno
    assert ("Importe anómalo" in r.text or "Cargo duplicado" in r.text) and "anomalous_amount" not in r.text
    assert r.text.count('class="alert-table"') == 1 and "Qué significa cada aviso" in r.text
    first_id = r.text.split('hx-post="/alerts/')[1].split("/")[0]
    r = client.post(f"/alerts/{first_id}/ack?all=1&severity=&inactive=1")
    assert r.status_code == 200 and "<h1>Avisos</h1>" in r.text  # la página entera: también cambian los contadores del menú
    assert r.url.params["all"] == "1" and r.url.params["inactive"] == "1" and ">visto</span>" in r.text
    r = client.post("/alerts/ack-all", follow_redirects=True)
    assert "Nada pendiente" in r.text


def test_lo_que_necesita_quien_navega_con_teclado_o_lector(client):
    """Salto al contenido, sección actual marcada en los dos menús y cabeceras de tabla con nombre."""
    for url in ("/", "/transactions", "/trends", "/alerts", "/budgets", "/merchants?mode=all", "/settings", "/pipeline", "/chat"):
        html = client.get(url).text
        assert 'href="#contenido"' in html and 'id="contenido"' in html, url
        assert "&#34;page&#34;" not in html and "<th></th>" not in html, url
        assert '<div class="segmented" aria-label' not in html and '<div class="segmented">' not in html, url
    movil = client.get("/transactions").text.split('class="tabbar"')[1].split("</nav>")[0]
    assert movil.count('aria-current="page"') == 1


def test_cola_de_dudosas_y_saltar(client):
    r = client.get("/merchants")
    assert r.status_code == 200 and "Por revisar" in r.text and "Últimos movimientos" in r.text
    assert 'id="todos" >' in r.text  # la tabla, plegada
    assert 'id="todos" open>' in client.get("/merchants?mode=all").text
    first = _dudoso(r.text)
    r = client.get(f"/merchants?skip={first}")
    assert r.status_code == 200 and "2 de" in r.text
    assert _dudoso(r.text) != first
    # está dentro del formulario de la cola: con hx-boost heredaba su hx-swap="none" y no pintaba nada
    assert 'class="btn ghost skip" hx-boost="false"' in r.text
    # al saltarlos todos se dice y se puede volver a empezar
    skip = first
    for _ in range(50):
        r = client.get("/merchants", params={"skip": skip})
        if '<h2 class="key">' not in r.text:
            break
        skip += "|" + _dudoso(r.text)
    assert "Has saltado" in r.text and "Empezar otra vez" in r.text and "Nada por revisar" not in r.text
    # etiquetas humanas, nunca identificadores internos
    r = client.get("/transactions")
    # (solo pueden aparecer como value= de un formulario, nunca como texto visible)
    for ident in ("card_settlement", "transfer_internal", "clef_web", "anomalous_amount"):
        assert f">{ident}<" not in r.text and f"{ident} ·" not in r.text
    assert "ingresos" in r.text and "gastos" in r.text


def test_alertas_filtro_por_nivel(client):
    r = client.get("/alerts?severity=info")
    assert r.status_code == 200
    tabla = r.text.split('class="alert-table"')[1].split("</table>")[0] if 'class="alert-table"' in r.text else ""
    assert 'class="tag crit"' not in tabla and 'class="tag warn"' not in tabla


def test_exportar_csv_respeta_el_filtro(client, tmp_path):
    r = client.get("/transactions/export.csv?month=2026-09&category=Alimentacion")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert 'filename="moooney-movimientos-2026-09-alimentacion.csv"' in r.headers["content-disposition"]
    lineas = r.text.lstrip("\ufeff").splitlines()
    assert lineas[0].startswith("fecha;concepto;comercio;categoria")
    n = client.get("/transactions?month=2026-09&category=Alimentacion").text.split(" movimientos")[0].rsplit(">", 1)[-1]
    assert len(lineas) == int(n) + 1
    assert all(";Alimentacion;" in ln for ln in lineas[1:]) and all(ln.startswith("2026-09-") for ln in lineas[1:])
    # misma función desde la CLI, a fichero con BOM para Excel
    from moooney.db import repo
    from moooney.export import write_csv

    conn = repo.connect(client.app.state.moooney.settings.paths.db_path)
    try:
        n_fich = write_csv(conn, tmp_path / "out" / "m.csv", month="2026-09", category="Alimentacion")
    finally:
        conn.close()
    assert n_fich == int(n) and (tmp_path / "out" / "m.csv").read_bytes().startswith(b"\xef\xbb\xbf")


def test_las_funciones_borradas_ya_no_existen(client):
    r = client.get("/transactions?month=2026-09")
    tx_id = int(r.text.split('id="tx-')[1].split('"')[0])
    assert client.post(f"/transactions/{tx_id}/tags", data={"tag": "x"}).status_code == 404
    assert client.get("/shared", follow_redirects=False).status_code == 404
    assert "etiquetas" not in client.get("/transactions/export.csv?month=2026-09").text.splitlines()[0]


def test_pipeline_trabajos_en_segundo_plano(client):
    r = client.post("/pipeline/jobs/ingest")
    assert r.status_code == 200 and "Importar extractos nuevos" in r.text
    job_id = r.text.split('id="job-')[1].split('"')[0]
    for _ in range(50):
        r = client.get(f"/pipeline/jobs/{job_id}")
        if "terminado" in r.text or "error" in r.text:
            break
        time.sleep(0.05)
    assert "terminado" in r.text and "no hay extractos" in r.text
    r = client.post("/pipeline/jobs/alerts")
    job_id = r.text.split('id="job-')[1].split('"')[0]
    for _ in range(50):
        r = client.get(f"/pipeline/jobs/{job_id}")
        if "terminado" in r.text:
            break
        time.sleep(0.05)
    assert "recurrentes detectados" in r.text
    assert client.post("/pipeline/jobs/no-existe").status_code == 404


def test_pipeline_enriquecimiento_preview_y_toggle(client):
    r = client.get("/pipeline/enrich/preview")
    assert r.status_code == 200 and ("consultas saldrían" in r.text or "No hay nada" in r.text)
    r = client.get("/pipeline")
    assert "desactivado" in r.text
    r = client.post("/pipeline/enrichment/toggle", data={"enabled": 1}, follow_redirects=True)
    assert "activado" in r.text
    r = client.post("/pipeline/jobs/enrich")  # offline: el trabajo termina sin consultar nada
    job_id = r.text.split('id="job-')[1].split('"')[0]
    for _ in range(50):
        r = client.get(f"/pipeline/jobs/{job_id}")
        if "terminado" in r.text:
            break
        time.sleep(0.05)
    assert "modo offline" in r.text
    client.post("/pipeline/enrichment/toggle", data={"enabled": 0})
    # el botón de subcategorías: en offline el trabajo termina y lo dice, sin llamar al modelo
    assert "/pipeline/jobs/fill-subcategories" in client.get("/pipeline").text
    r = client.post("/pipeline/jobs/fill-subcategories")
    job_id = r.text.split('id="job-')[1].split('"')[0]
    for _ in range(50):
        r = client.get(f"/pipeline/jobs/{job_id}")
        if "terminado" in r.text:
            break
        time.sleep(0.05)
    assert "no se ha preguntado al modelo por las subcategorías: modo offline" in r.text


def test_sin_datos_reales_se_sirve_la_demo_y_desaparece_al_importar(tmp_path, monkeypatch):
    """Base real vacía → demo marcada como tal; en cuanto hay movimientos reales, se usan."""
    import yaml

    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    monkeypatch.chdir(tmp_path)
    cfg = tmp_path / "config"
    cfg.mkdir()
    for name in ("categories.yaml", "rules.yaml", "llm.yaml", "enrichment.yaml"):
        (cfg / name).write_text((REPO_CONFIG / name).read_text(encoding="utf-8"), encoding="utf-8")
    base = yaml.safe_load((REPO_CONFIG / "settings.yaml").read_text(encoding="utf-8"))
    base["paths"] = {"excel_dir": "data/excel", "clean_dir": "data/clean", "db_path": "data/moooney.db"}
    (cfg / "settings.yaml").write_text(yaml.safe_dump(base), encoding="utf-8")

    app = create_app(cfg / "settings.yaml")
    with TestClient(app) as c:
        r = c.get("/?demo=1")
        assert r.status_code == 200
        assert "Datos de demostración" in r.text and "Vivienda" in r.text
        assert "Datos de demostración" in c.get("/").text  # pedida una vez, se queda mientras se mira
        assert (tmp_path / "data" / "demo" / "moooney.db").exists()
        r = c.get("/pipeline")
        assert "En la demo" in r.text

        # llega un Excel real: la ingesta va a la base real y la demo desaparece
        from tests.conftest import make_santander_xlsx

        (tmp_path / "data" / "excel").mkdir(parents=True, exist_ok=True)
        make_santander_xlsx(tmp_path / "data" / "excel" / "real.xlsx")
        r = c.post("/pipeline/jobs/ingest")
        job_id = r.text.split('id="job-')[1].split('"')[0]
        for _ in range(50):
            r = c.get(f"/pipeline/jobs/{job_id}")
            if "terminado" in r.text:
                break
            time.sleep(0.05)
        assert "3 nuevas" in r.text
        r = c.get("/")
        assert "Datos de demostración" not in r.text
        assert "2025-02" in r.text  # el mes del Excel real, no el de la demo (2026-10)

    # --demo fuerza la demo aunque haya datos reales
    app = create_app(cfg / "settings.yaml", force_demo=True)
    with TestClient(app) as c:
        assert "Datos de demostración" in c.get("/").text


def test_ajustes_guardar_probar_y_quitar_clave(client, monkeypatch):
    monkeypatch.delenv("LITELLM_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_PLACES_API_KEY", raising=False)
    client.app.state.moooney.env_sources = {"MOOONEY_OFFLINE": "entorno"}
    r = client.get("/settings")
    assert r.status_code == 200 and "Vacía si tu servidor no la pide" in r.text

    r = client.post("/settings/key", data={"name": "LITELLM_API_KEY", "value": " sk-prueba-1234wxyz "}, follow_redirects=True)
    assert r.status_code == 200 and "Clave guardada" in r.text
    assert "…wxyz" in r.text and "sk-prueba-1234wxyz" not in r.text  # nunca la clave entera
    env_path = client.app.state.moooney.settings.paths.db_path.parent / ".env"
    assert "LITELLM_API_KEY=sk-prueba-1234wxyz" in env_path.read_text(encoding="utf-8")

    # offline forzado en el fixture: la prueba de conexión lo dice sin salir a la red
    r = client.post("/settings/test")
    assert r.status_code == 200 and "offline" in r.text.lower()

    r = client.post("/settings/key", data={"name": "LITELLM_API_KEY", "value": "  "}, follow_redirects=True)
    assert "vacía" in r.text
    r = client.post("/settings/key", data={"name": "OTRA_COSA", "value": "x"})
    assert r.status_code == 404

    r = client.post("/settings/key/remove", data={"name": "LITELLM_API_KEY"}, follow_redirects=True)
    assert "Clave quitada" in r.text and "Vacía si tu servidor" in r.text
    assert "LITELLM_API_KEY=" not in env_path.read_text(encoding="utf-8")


def test_ajustes_interruptor_offline(client):
    import os

    r = client.post("/settings/offline", data={"enabled": "0"}, follow_redirects=True)
    assert r.status_code == 200 and os.environ["MOOONEY_OFFLINE"] == "0" and "desactivado" in r.text
    r = client.post("/settings/offline", data={"enabled": "1"}, follow_redirects=True)
    assert os.environ["MOOONEY_OFFLINE"] == "1" and "activado" in r.text


@pytest.fixture
def sin_modelos(client, monkeypatch):
    """Ajustes sin nada puesto; lo que guarde la web en el entorno se deshace al acabar."""
    from moooney.llm.client import BASE_URL_ENV, MODEL_ENV

    for env in ("LITELLM_API_KEY", BASE_URL_ENV, *MODEL_ENV.values()):
        monkeypatch.setenv(env, "")
    client.app.state.moooney.env_sources = {"MOOONEY_OFFLINE": "entorno"}
    return client


def test_ajustes_servidor_de_modelos(sin_modelos):
    from moooney import envfile
    from moooney.llm.client import load_llm_settings

    c, estado = sin_modelos, sin_modelos.app.state.moooney
    fichero = estado.settings.paths.db_path.parent / ".env"

    def guarda(**datos):
        return c.post("/settings/llm", data=datos, follow_redirects=True).text

    assert "sin modelo" in c.get("/pipeline").text
    for mala in ("localhost:11434", "ftp://x/v1", "http://", "http://yo:clave@x/v1", "javascript:alert(1)", "http://x y/v1"):
        assert "La dirección tiene que ser" in guarda(url=mala), mala
    assert not fichero.exists() or "LITELLM_BASE_URL" not in fichero.read_text(encoding="utf-8")

    assert "Falta elegir el modelo" in guarda(url="http://uno.invalid/v1/", key="sk-de-uno-1234")
    h = guarda(url="http://uno.invalid/v1", redaccion="modelo-a", embeddings="modelo-b")
    llm = load_llm_settings(estado.paths.llm)
    assert "Modelos guardados" in h and "sk-de-uno" not in h and "…1234" in h and 'value="modelo-a"' in h
    assert llm.listo and llm.base_url == "http://uno.invalid/v1" and llm.models["redaccion"] == "modelo-a"
    assert llm.models["embeddings"] == "modelo-b" and not llm.models["clef"]
    assert "modelo-a" in c.get("/pipeline").text

    # la clave de un servidor no se manda nunca a otro, ni tras reiniciar
    assert "se ha quitado" in guarda(url="http://dos.invalid/v1", redaccion="modelo-a")
    assert not os.environ["LITELLM_API_KEY"]
    assert envfile.parse_env(fichero.read_text(encoding="utf-8"))["LITELLM_API_KEY"] == ""
    guarda(url="http://dos.invalid/v1", key="sk-de-dos-5678", redaccion="modelo-a")
    assert "Modelos guardados" in guarda(url="http://dos.invalid/otra/v1", redaccion="modelo-a")  # mismo servidor
    assert os.environ["LITELLM_API_KEY"] == "sk-de-dos-5678"
    assert "carácter que no vale" in guarda(url="http://dos.invalid/v1", redaccion="a\nMOOONEY_OFFLINE=0")

    guarda()  # todo vacío: sin modelos otra vez, aunque llm.yaml pusiera uno
    assert not load_llm_settings(estado.paths.llm).listo


def test_ajustes_no_toca_lo_que_fija_el_entorno(sin_modelos):
    c, estado = sin_modelos, sin_modelos.app.state.moooney
    os.environ["LITELLM_BASE_URL"], os.environ["LITELLM_API_KEY"] = "http://fijo.invalid/v1", "sk-fija-9999"
    estado.env_sources = {"LITELLM_BASE_URL": "entorno", "LITELLM_API_KEY": "entorno"}
    h = c.get("/settings").text
    assert "Lo fija la variable de entorno LITELLM_BASE_URL" in h
    c.post("/settings/llm", data={"url": "http://otro.invalid/v1", "redaccion": "m"})
    assert os.environ["LITELLM_BASE_URL"] == "http://fijo.invalid/v1" and os.environ["MOOONEY_LLM_MODEL"] == "m"
    # con la dirección editable y la clave fija, no se puede apuntar esa clave a otro servidor
    estado.env_sources = {"LITELLM_API_KEY": "entorno"}
    r = c.post("/settings/llm", data={"url": "http://otro.invalid/v1", "redaccion": "m"}, follow_redirects=True)
    assert "variable de entorno" in r.text and os.environ["LITELLM_BASE_URL"] == "http://fijo.invalid/v1"


def test_prueba_de_conexion_con_transporte_simulado(sin_modelos, monkeypatch):
    import httpx

    from moooney.web import service

    monkeypatch.delenv("MOOONEY_OFFLINE", raising=False)
    monkeypatch.setenv("LITELLM_BASE_URL", "http://servidor.invalid/v1")

    def prueba(respuesta):
        return service.test_llm_connection(service.Paths(REPO_CONFIG), transport=httpx.MockTransport(respuesta))

    def ofrece(*ids, sabe=True, contexto=None):
        def responde(r):
            if r.url.path == "/api/ps":
                return httpx.Response(200, json={"models": [{"name": m, "context_length": contexto} for m in ids]})
            if r.url.path.endswith("/chat/completions"):
                pedido = json.loads(r.content)
                assert ("reasoning_effort" in pedido) == (r.url.port == 11434)  # Ollama haría pensar al modelo
                llamadas = [{"id": "1", "function": {"name": "hora", "arguments": "{}"}}] if sabe else []
                return httpx.Response(200, json={"choices": [{"message": {"content": "", "tool_calls": llamadas}}]})
            return httpx.Response(200, json={"data": [{"id": m} for m in ids]})
        return responde

    res = prueba(ofrece("uno:latest", "dos"))  # aún sin modelo: enseña los que hay para elegir
    assert not res["ok"] and res["models"] == ["uno:latest", "dos"] and "Elige uno" in res["message"]
    monkeypatch.setenv("MOOONEY_LLM_MODEL", "uno")
    assert prueba(ofrece("uno:latest", "dos"))["ok"]
    res = prueba(ofrece("dos"))
    assert not res["ok"] and "no ofrece: uno" in res["message"]
    res = prueba(ofrece("uno", sabe=False))
    assert not res["ok"] and "Pregunta no funcionará" in res["message"]
    monkeypatch.setenv("LITELLM_BASE_URL", "http://servidor.invalid:11434/v1")
    res = prueba(ofrece("uno:latest", contexto=4096))  # lo que trae Ollama con menos de 24 GB
    assert not res["ok"] and "4096 tokens" in res["message"] and "OLLAMA_CONTEXT_LENGTH=16384" in res["message"]
    assert prueba(ofrece("uno:latest", contexto=16384))["ok"]
    assert "Descarga uno" in prueba(ofrece())["message"]
    monkeypatch.setenv("LITELLM_BASE_URL", "http://servidor.invalid/v1")
    assert "no acepta la clave" in prueba(lambda r: httpx.Response(401))["message"]
    assert "/v1" in prueba(lambda r: httpx.Response(404))["message"]

    def sin_red(_req):
        raise httpx.ConnectError("[Errno -5] No address associated with hostname")

    assert prueba(sin_red)["message"] == "No funciona: no se llega al servidor. Revisa la dirección y la conexión."


def test_probar_sin_guardar_busca_el_servidor_y_no_manda_la_clave_a_otro(sin_modelos, monkeypatch):
    import httpx

    from moooney.web import service

    monkeypatch.delenv("MOOONEY_OFFLINE", raising=False)
    monkeypatch.setenv("LITELLM_BASE_URL", "http://antes.invalid/v1")
    monkeypatch.setenv("LITELLM_API_KEY", "inventada-1")
    vistas = []

    def responde(r):
        vistas.append((r.url.host, r.headers.get("authorization")))
        if r.url.host == "localhost":
            raise httpx.ConnectError("no hay nadie")
        return httpx.Response(200, json={"data": [{"id": "uno"}]})

    de_verdad = service.test_llm_connection
    monkeypatch.setattr(service, "test_llm_connection", lambda *a, **k: de_verdad(*a, **k, transport=httpx.MockTransport(responde)))
    h = sin_modelos.post("/settings/test", data={"formulario": "1", "url": "", "redaccion": ""}).text
    assert 'value="http://host.docker.internal:11434/v1"' in h and 'data-pon="uno"' in h
    assert vistas == [("localhost", None), ("host.docker.internal", None), ("host.docker.internal", None)]
    vistas.clear()
    sin_modelos.post("/settings/test", data={"formulario": "1", "url": "http://nuevo.invalid/v1", "redaccion": ""})
    sin_modelos.post("/settings/test", data={"formulario": "1", "url": "http://nuevo.invalid/v1", "key": "inventada-2", "redaccion": ""})
    sin_modelos.post("/settings/test", data={"formulario": "1", "url": "http://antes.invalid/v1", "redaccion": ""})
    assert vistas == [("nuevo.invalid", None), ("nuevo.invalid", "Bearer inventada-2"), ("antes.invalid", "Bearer inventada-1")]
    assert "tiene que ser como" in sin_modelos.post("/settings/test", data={"formulario": "1", "url": "file:///etc"}).text
    assert os.environ["LITELLM_BASE_URL"] == "http://antes.invalid/v1"  # probar no guarda
    assert "ollama pull qwen3.5:4b" in sin_modelos.get("/settings").text


def test_ajustes_textos_tokens_y_formularios(client, monkeypatch):
    from moooney.db import repo

    monkeypatch.setenv("GOOGLE_PLACES_API_KEY", "inventada")
    client.app.state.moooney.env_sources = {"MOOONEY_OFFLINE": "entorno", "GOOGLE_PLACES_API_KEY": "fichero"}
    conn = repo.connect(client.app.state.moooney.settings.paths.db_path)
    with conn:
        for proposito, tokens in (("chat", 2121973), ("duplicates", 1)):
            repo.insert_llm_call(conn, ts="2026-01-01T10:00:00", model="m", purpose=proposito, payload_hash=None,
                                 input_tokens=tokens, output_tokens=0)
    conn.close()
    h = client.get("/settings").text
    assert "2.121.973 tokens" in h and "· 1 token<" in h
    assert "informe usa" not in h and "redacta el informe" not in h and "lo ya aprendido" in h
    quitar = h.index('action="/settings/key/remove"', h.index("Clave de Google Places"))
    assert h.rindex("</form>", 0, quitar) > h.index('id="key-google"')  # cada formulario, cerrado antes del siguiente


def test_movimientos_agrupados_por_dia_con_desplegable(client):
    r = client.get("/transactions?month=2026-09")
    assert r.status_code == 200
    # cabecera de día en castellano con el total del día, y una fila plegada por movimiento
    assert 'class="day-row"' in r.text and " de septiembre" in r.text
    n_rows = r.text.count('class="tx-more"')
    assert n_rows > 0 and r.text.count('class="more"') == n_rows
    # flujo y origen viven en el desplegable, no en la fila
    assert "<dt>Flujo</dt>" in r.text and "<dt>Origen</dt>" in r.text


def test_agrupar_por_dia_suma_importes():
    from moooney.web.app import fecha_larga, group_by_day

    rows = [{"date": "2026-09-02", "amount": -5.0}, {"date": "2026-09-02", "amount": 20.0}, {"date": "2026-09-01", "amount": -1.5}]
    g = group_by_day(rows, {"2026-09-02": 15.0})
    assert [x["date"] for x in g] == ["2026-09-02", "2026-09-01"]
    assert g[0]["total"] == 15.0 and len(g[0]["rows"]) == 2
    assert g[1]["total"] is None and len(g[1]["rows"]) == 1  # con un solo movimiento, su total ya está en la fila
    este = date.today().year
    assert fecha_larga("2020-09-02") == "Miércoles 2 de septiembre de 2020"  # con el año si no es el actual, como `fecha`
    assert fecha_larga(f"{este}-09-02").endswith(" 2 de septiembre")


def _html(client, url, **params):
    return html.unescape(client.get(url, params=params).text).replace("\u00a0", " ")


def _mete(client, filas):
    """Movimientos inventados: (fecha, importe, categoría, flujo), todos de TIENDA INVENTADA."""
    with repo.connect(client.app.state.moooney.settings.paths.db_path) as con:
        con.executemany(
            "INSERT INTO transactions (fingerprint, date, concept, concept_clean, amount, category, flow_type, account, created_at)"
            " VALUES (?, ?, 'TIENDA INVENTADA', 'TIENDA INVENTADA', ?, ?, ?, 'c', 't')",
            [(f"inv{i}", *f) for i, f in enumerate(filas)])


def test_un_dia_partido_entre_dos_paginas_lleva_su_total_en_las_dos(client):
    _mete(client, [("2026-09-02", -1.0, "Compras", "expense")] * 49 + [("2026-09-01", -10.0, "Compras", "expense")] * 3
          + [("2026-09-01", -500.0, "Ocio", "expense")])
    for page in (1, 2):
        h = _html(client, "/transactions", key="TIENDA INVENTADA", category="Compras", month="2026-09", page=page)
        assert f"Página {page} de 2" in h and '<td class="num" title="ingresos menos gastos del día">−30,00 €</td>' in h  # con el filtro: sin el de Ocio


def test_por_categoria_cada_fila_lleva_su_fecha(client):
    _mete(client, [("2020-09-02", -1.0, "Compras", "expense")])
    assert ">2 sep 2020</div>" in _html(client, "/transactions", key="TIENDA INVENTADA", group="cat")
    assert ">2 sep 2020</div>" not in _html(client, "/transactions", key="TIENDA INVENTADA")  # por día, en la cabecera


def test_lo_que_no_es_ingreso_ni_gasto_se_avisa(client):
    _mete(client, [("2020-09-02", -100.0, "Transferencias", "transfer_internal"), ("2020-09-02", -250.0, "Ahorro e inversion", "investment"),
                   ("2020-09-03", -7.0, "Compras", "expense"), ("2020-09-04", -30.0, "Tarjeta de credito", "card_settlement_covered")])
    h = _html(client, "/transactions", start="2020-09-02", end="2020-09-02")
    assert "2 en traspasos e inversión, −350,00 €, que no suman<" in h and "ingresos menos gastos del día" not in h  # ni en el total del día
    assert "que no suma" not in _html(client, "/transactions", start="2020-09-03", end="2020-09-03")
    h = _html(client, "/transactions", start="2020-09-04", end="2020-09-04")
    assert "1 en traspasos, inversión y pagos de tarjeta ya contados, −30,00 €, que no suma<" in h


def test_el_chip_del_rango_escribe_los_meses_en_minuscula(client):
    h = _html(client, "/transactions", start="2026-10-05", end="2026-12-29")
    assert 'title="quitar filtro">5 oct 2026 – 29 dic 2026 ×' in h
    assert 'title="quitar filtro">Octubre 2026 ×' in _html(client, "/transactions", month="2026-10")


def test_buscar_no_depende_de_tildes_ni_mayusculas(client):
    con = repo.connect(client.app.state.moooney.settings.paths.db_path)
    key = con.execute("SELECT concept_clean FROM transactions WHERE concept_clean LIKE 'CAFETERIA%' LIMIT 1").fetchone()[0]
    n = con.execute("SELECT COUNT(*) FROM transactions WHERE concept_clean = ?", (key,)).fetchone()[0]
    with con:  # el banco también escribe con tildes
        con.execute("UPDATE transactions SET concept = 'Compra en Cafetería Ñandú' WHERE concept_clean = ?", (key,))
    for q in ("cafeteria", "CAFETERÍA", "cafetería"):
        assert f">{n} movimientos ·" in _html(client, "/transactions", q=q)
        assert client.get("/transactions/export.csv", params={"q": q}).text.count("\n") == n + 1
        assert legible(key) in _html(client, "/merchants", mode="all", q=q)
    assert f">{n} movimientos ·" in _html(client, "/transactions", q="ñandu")
    assert ">0 movimientos ·" in _html(client, "/transactions", q="%")  # un comodín de SQL es una letra más


def test_un_solo_extremo_del_rango_tambien_filtra(client):
    con = repo.connect(client.app.state.moooney.settings.paths.db_path)
    corte = con.execute("SELECT date FROM transactions ORDER BY date DESC LIMIT 1 OFFSET 40").fetchone()[0]
    for params, cond in (({"start": corte}, "date >= ?"), ({"end": corte}, "date <= ?")):
        n = con.execute(f"SELECT COUNT(*) FROM transactions WHERE {cond}", (corte,)).fetchone()[0]
        page = _html(client, "/transactions", **params)
        assert f">{n} movimientos ·" in page and "quitar filtro" in page
        assert client.get("/transactions/export.csv", params=params).text.count("\n") == n + 1
    assert ">0 movimientos ·" in _html(client, "/transactions", start="2999-01-01")


def test_lo_que_no_tiene_categoria_se_avisa(client):
    con = repo.connect(client.app.state.moooney.settings.paths.db_path)
    assert "sin categoría," not in _html(client, "/transactions")
    with con:
        con.execute("DELETE FROM merchants WHERE confidence < 0.7 OR category = 'Otros'")  # sin dudosos en la cola
        con.execute("INSERT INTO transactions (fingerprint, date, concept, concept_clean, amount, account, created_at)"
                    " VALUES ('x1', '2026-10-01', 'TIENDA INVENTADA', 'TIENDA INVENTADA', -1234.5, 'c', 't')")
    page = _html(client, "/transactions", category="(sin categoría)")
    assert "1 sin categoría, −1.234,50 €, que cuenta por su signo<" in page
    assert "<dt>Concepto</dt><dd>TIENDA INVENTADA</dd>" in page  # entero, para quien no puede ver el `title`
    page = _html(client, "/merchants")
    assert "1 movimiento sin categoría" in page and "Nada por revisar" not in page


def test_busqueda_sin_resultados_lo_dice(client):
    for url in ("/transactions?q=zzzz", "/merchants?mode=all&q=zzzz"):
        assert "Nada con esos filtros." in client.get(url).text


def test_corregir_una_categoria_repinta_la_lista(client):
    r = client.post("/merchants/MERCADONA/category", data={"category": "Compras|online"})
    assert "tx-changed" in r.headers["HX-Trigger"] and "Deshacer" in r.headers["X-Toast"]
    page = client.get("/transactions?q=mercadona").text
    # quien escucha pide la misma dirección, con sus filtros, y cambia solo la cabecera y la lista
    assert 'hx-get="/transactions?q=mercadona" hx-trigger="tx-changed from:body"' in page
    assert 'id="movs-live"' in page and 'id="movs-head"' in page
    page = client.get("/merchants?mode=user").text
    assert 'hx-get="/merchants?mode=user" hx-trigger="tx-changed[' in page and 'hx-select-oob="#com-tabs,#section-tabs,#side-nav"' in page
    assert all(page.count(f'id="{i}"') == 1 for i in ("com-head", "com-tabs", "side-nav"))


def test_historial_de_importar_en_una_lista_por_fecha(client):
    con = repo.connect(client.app.state.moooney.settings.paths.db_path)
    with con:
        for i, cuando in enumerate(("2020-01-01T10:00:00+00:00", "2999-01-01T10:00:00+00:00")):
            con.execute("INSERT INTO imports (sha256, filename, imported_at, rows_total, rows_new) VALUES (?, ?, ?, 1319, 1)",
                        (f"h{i}", f"inventado{i}.xlsx", cuando))
    client.post("/pipeline/jobs/backup")
    page = _html(client, "/pipeline").split("Historial</h2>")[1].split("</table>")[0]
    assert page.index("inventado1.xlsx") < page.index("Copia de seguridad") < page.index("inventado0.xlsx")
    assert "1.319 filas, 1 nueva<" in page


def test_modo_oscuro_selector_y_colores_en_variables(client):
    r = client.get("/")
    assert 'id="theme-toggle"' in r.text and "moooney-theme" in r.text
    css = (Path(__file__).resolve().parents[1] / "src" / "moooney" / "web" / "static" / "app.css").read_text(encoding="utf-8")
    claro = css[css.index(":root {"):css.index("}", css.index(":root {"))]
    oscuro_ini = css.index(':root[data-theme="dark"] {')
    oscuro = css[oscuro_ini:css.index("}", oscuro_ini)]
    okabe_ini = css.index(':root[data-palette="okabe"] {')
    okabe = css[okabe_ini:css.index("}", okabe_ini)]
    definidas = set(re.findall(r"(--[a-z0-9-]+):", claro))
    redefinidas = set(re.findall(r"(--[a-z0-9-]+):", oscuro))
    assert redefinidas and redefinidas <= definidas  # el oscuro solo cambia tokens que existen
    paleta = set(re.findall(r"(--[a-z0-9-]+):", okabe))
    assert paleta and paleta <= definidas  # la paleta opcional también (solo --chart-*)
    # fuera de los tres bloques de tokens (claro, oscuro y paleta okabe) no hay colores fijos:
    # el tema oscuro y la paleta los alcanzan todos
    resto = css[:css.index(":root {")] + css[css.index("}", oscuro_ini):okabe_ini] + css[css.index("}", okabe_ini):]
    resto = re.sub(r"/\*.*?\*/", "", resto, flags=re.S)
    assert not re.findall(r"#[0-9a-fA-F]{3,6}\b|rgba\(14", resto)


def test_subcategorias(tmp_path):
    """El modelo elige subcategoría en una segunda pregunta, se corrige a mano y se ve en los movimientos."""
    from moooney.categorize.pipeline import decide_all, subcategory_of
    from moooney.categorize.taxonomy import load_taxonomy
    from moooney.llm.client import LLMError
    from moooney.llm.decide import Answer

    tx = load_taxonomy(REPO_CONFIG / "categories.yaml")
    asked = []

    class Fake:
        def __init__(self, sub):
            self.sub = sub

        def decide(self, state, questions):
            asked.append(list(questions))
            if "subcategory" in questions:
                if self.sub is None:
                    raise LLMError("caído")
                assert set(questions["subcategory"]["criteria"]) == set(tx.categories["Alimentacion"].subcategories)
                return {"subcategory": Answer(choice=self.sub, confidence=0.9)}
            return {"category": Answer(choice="Alimentacion", confidence=0.8)}

    spec = tx.categories["Alimentacion"]
    assert subcategory_of(decide_all(Fake("restaurantes"), "x", {"category": {}}, tx), spec) == "restaurantes"
    assert asked == [["category"], ["subcategory"]]
    # una subcategoría inventada o un fallo del modelo no pierden la categoría
    assert subcategory_of(decide_all(Fake("inventada"), "x", {"category": {}}, tx), spec) is None
    assert subcategory_of(decide_all(Fake(None), "x", {"category": {}}, tx), spec) is None
    assert subcategory_of({}, tx.categories["Otros"]) == "otros"

    from moooney.db import repo
    from moooney.web import service

    settings_path = build_demo(tmp_path / "demo", source_config=REPO_CONFIG, months=8)
    with TestClient(create_app(settings_path)) as c:
        r = c.get("/transactions")  # las subcategorías se ven y corrigen en los movimientos (ya no hay bloque de comercios en el Resumen)
        assert "Alimentacion|supermercado" in r.text and "Alimentacion|restaurantes" in r.text
    conn = repo.connect(tmp_path / "demo" / "moooney.db")
    key = conn.execute("SELECT key FROM merchants WHERE subcategory = 'supermercado' LIMIT 1").fetchone()["key"]
    service.set_merchant_category(conn, tx, key, "Alimentacion", None, "restaurantes")
    assert repo.get_merchant(conn, key)["subcategory"] == "restaurantes"
    service.set_merchant_category(conn, tx, key, "Alimentacion", None)  # sin decirla, se conserva
    assert repo.get_merchant(conn, key)["subcategory"] == "restaurantes"
    service.set_merchant_category(conn, tx, key, "Ocio", None, "restaurantes")  # no vale para Ocio
    assert repo.get_merchant(conn, key)["subcategory"] is None
    # rellenar lo ya cargado: solo cambia la subcategoría; categoría, origen y confianza se quedan
    from moooney.categorize.pipeline import fill_subcategories

    class Viajes:
        def decide(self, state, questions):
            return {"subcategory": Answer(choice="viajes", confidence=0.9)}

    exam, ok, ko = fill_subcategories(conn, Viajes(), tx)
    m = repo.get_merchant(conn, key)
    assert ok >= 1 and (m["subcategory"], m["category"], m["source"]) == ("viajes", "Ocio", "user")
    assert conn.execute("SELECT COUNT(*) FROM transactions WHERE concept_clean = ? AND subcategory != 'viajes'",
                        (key,)).fetchone()[0] == 0
    assert fill_subcategories(conn, Viajes(), tx)[0] == ko  # idempotente: lo rellenado no se vuelve a preguntar
    conn.close()


def test_con_usuario_y_clave_nada_se_ve_sin_entrar(tmp_path, monkeypatch):
    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    monkeypatch.setenv("MOOONEY_USER", "ana")
    monkeypatch.setenv("MOOONEY_PASSWORD", "clave-de-prueba")
    settings_path = build_demo(tmp_path / "demo", source_config=REPO_CONFIG, months=8)
    with TestClient(create_app(settings_path), follow_redirects=False) as c:
        r = c.get("/transactions?q=x")
        assert r.status_code == 303 and r.headers["location"] == "/login?next=%2Ftransactions%3Fq%3Dx"
        # rutas reales que cambian datos o los sacan: ninguna responde sin sesión
        assert c.post("/pipeline/jobs/reset").status_code == 303
        assert c.post("/pipeline/upload").status_code == 303
        assert c.get("/transactions/export.csv").status_code == 303
        r = c.get("/trends", headers={"HX-Request": "true"})
        assert r.status_code == 401 and r.headers["HX-Redirect"] == "/login" and not r.content
        # con la sesión caducada se vuelve a donde se iba (menú) o a la página que pidió el trozo
        r = c.get("/trends?category=Ocio", headers={"HX-Request": "true", "HX-Boosted": "true"})
        assert r.headers["HX-Redirect"] == "/login?next=%2Ftrends%3Fcategory%3DOcio"
        r = c.get("/pipeline/jobs/current", headers={"HX-Request": "true", "HX-Current-URL": "http://testserver/budgets?month=2026-09"})
        assert r.headers["HX-Redirect"] == "/login?next=%2Fbudgets%3Fmonth%3D2026-09"
        # lo único abierto: la entrada, los estáticos y la ruta de salud
        assert c.get("/health").text == "ok" and c.get("/static/app.css").status_code == 200
        assert "Contraseña" in c.get("/login").text
        r = c.post("/login", data={"user": "ana", "password": "otra"})
        assert r.status_code == 401 and 'value="ana"' in r.text  # no hay que volver a escribir el usuario
        assert auth.COOKIE not in c.cookies
        r = c.post("/login", data={"user": "ana", "password": "clave-de-prueba", "next": "//fuera.example"})
        assert r.status_code == 303 and r.headers["location"] == "/" and "HttpOnly" in r.headers["set-cookie"]
        assert c.get("/transactions").status_code == 200 and "Salir" in c.get("/").text
        c.post("/logout")
        assert c.get("/").status_code == 303


def test_la_sesion_caduca_y_depende_de_la_clave():
    creds = ("ana", "clave-de-prueba")
    t = auth.make_token(creds, now=1000)
    assert auth.valid_token(creds, t, now=1000 + 86400)
    assert not auth.valid_token(creds, t, now=1000 + (auth.DAYS + 1) * 86400)
    assert not auth.valid_token(("ana", "otra"), t, now=2000) and not auth.valid_token(creds, "x.y") and not auth.valid_token(creds, None)


def test_las_credenciales_tambien_valen_en_data_env(tmp_path, monkeypatch):
    from moooney import envfile

    monkeypatch.setenv("MOOONEY_USER", "")  # vacías: se leen del fichero y monkeypatch las retira al acabar
    monkeypatch.setenv("MOOONEY_PASSWORD", "")
    (tmp_path / ".env").write_text("MOOONEY_USER=ana\nMOOONEY_PASSWORD=clave con # y espacios\n", encoding="utf-8")
    envfile.load_env_files(tmp_path)
    assert auth.credentials() == ("ana", "clave con # y espacios")


def test_resumen_tira_de_12_meses_y_selector_de_flujo(client):
    """El resumen trae Ingresos/Gastos (conmutables), la ficha de Inversión y 12 columnas: una marcada,
    alturas 0-100 %, meses sin datos sin enlace. Sin ficha «Ambos»: repetía la cifra grande del titular."""
    r = client.get("/?month=2026-09")
    html = r.text
    assert r.status_code == 200
    assert html.count('class="flow-pick') == 3 and 'data-flow-part="out"' in html
    assert 'data-flow="both"' not in html  # «Ambos» ya no es un botón: es la vista por defecto
    assert 'class="flow-pick flow-inv" href="/investments#ahorro"' in html  # la inversión es una ficha, enlazada a su sección
    assert 'id="period-select-pie"' in html and 'id="period-select"' in html
    tira = html[html.index('class="mbars"'):]
    tira = tira[:tira.index("</nav>")]
    columnas = re.findall(r'class="mcol"', tira)
    assert len(columnas) == 12
    assert tira.count('aria-current="date"') == 1
    assert '?month=2026-09' in tira
    # la demo tiene 8 meses: las columnas anteriores al primer mes no se pueden pulsar
    assert tira.count('aria-disabled="true"') == 4 and len(re.findall(r"month=\d{4}-\d\d", tira)) == 8
    for v in re.findall(r"--[hsp]:([\d.]+)%?", tira):
        assert 0 <= float(v) <= 100


def test_la_tira_no_repite_la_cifra_grande(client):
    """La ficha «Ambos» repetía la cifra grande del titular (previsión a fin de mes en el mes en curso,
    ahorro en mes cerrado) y se ha quitado: la tira queda con Ingresos, Gastos e Inversión, y la línea
    del modo cuenta lo que el titular no dice — lo llevado hasta hoy o la tasa de ahorro."""
    html = client.get("/").text  # el mes en curso de la demo: con previsión
    assert 'data-flow="both"' not in html and html.count('class="flow-pick') == 3
    assert 'Previsión a fin de mes' in html and "Ahorro hasta hoy" in html
    assert "a fin de mes," not in html  # la línea ya no repite la previsión del titular
    # mes cerrado: el titular es el ahorro del mes y la línea añade la tasa, no el mismo número
    html = client.get("/?month=2026-09").text
    assert "Ahorro del mes" in html and "Tasa de ahorro" in html


def test_el_saldo_de_hoy_sale_junto_a_la_prevision(client):
    """El saldo de la cuenta estaba escondido en la línea gris del subtítulo («no aparece el saldo,
    solo el previsto»). Ahora sale en el titular, junto a la cifra grande, y su evolución es la gráfica de debajo:
    la real hasta hoy y, en el mes en curso, los 30 días que vienen. En un mes cerrado, solo lo que pasó."""
    html = client.get("/").text
    assert 'class="verdict-saldo"' in html and "Saldo en la cuenta" in html
    assert "· saldo <strong>" not in html  # el subtítulo ya no lo repite
    datos = lambda t: json.loads(re.search(r'<script id="saldo-data"[^>]*>(.*?)</script>', t).group(1))  # noqa: E731
    d = datos(html)
    assert d["dias"][d["hoy"]] == "2026-10-10" and len(d["dias"]) - 1 - d["hoy"] == 30 == len(d["cobros"])
    conn = repo.connect(client.app.state.moooney.settings.paths.db_path)
    ultimo = conn.execute("SELECT balance FROM transactions WHERE date <= '2026-10-10' ORDER BY date DESC, id DESC LIMIT 1").fetchone()[0]
    assert d["saldos"][d["hoy"]] == pytest.approx(ultimo, abs=0.01)
    pasado = client.get("/?month=2026-09").text
    d = datos(pasado)
    assert d["dias"][-1] == "2026-09-30" and not d["cobros"] and 'class="prevista"' not in pasado


def test_en_un_mes_pasado_lo_de_hoy_es_igual_y_se_dice(client):
    """La previsión de hoy salía junto a la media y la tasa de ahorro del mes que se estuviera viendo, y el saldo no decía de cuándo era."""
    def partes(url):
        html = client.get(url).text
        viene = html[html.index('aria-labelledby="viene-h"'):html.index('class="flujo section"')]
        saldo = html[html.index('class="verdict-saldo"'):html.index('class="verdict-text"')]
        mirar = html[html.index('id="para-mirar"'):html.index("Ritmo del mes")]
        return viene, saldo, mirar
    viene, saldo, _ = partes("/")
    assert "tu media" in viene and "Saldo en la cuenta" in saldo
    for mes in ("2026-09", "2026-07", "2026-05"):
        v, s, mirar = partes(f"/?month={mes}")
        assert v == viene, mes
        assert s == saldo.replace("Saldo en la cuenta", "Saldo actual"), mes
        assert "Tu saldo cubre" not in mirar  # el colchón de ahora no es un hallazgo de ese mes


def test_un_mes_pasado_solo_ensena_sus_alertas(client, tmp_path):
    """En septiembre de 2022 salía «Presupuesto superado · 1 dic», de 2026: las pendientes de hoy se ven en el mes en curso y en Avisos."""
    conn = sqlite3.connect(next((tmp_path / "demo").glob("*.db")))
    with conn:
        # el de octubre sale del cálculo de hoy; el de julio ya no se recalcula y sigue sin revisar
        conn.execute("INSERT INTO transactions (fingerprint, date, concept, concept_clean, amount, account, created_at, flow_type, category)"
                     " VALUES ('x', '2026-10-03', 'x', 'aviso de octubre', -8, 'c', 't', 'expense', 'Comisiones bancarias')")
        conn.execute("INSERT INTO alerts (type, severity, date, message, dedup_key)"
                     " VALUES ('budget_100', 'critical', '2026-07-01', 'aviso de julio', 'j')")
    conn.close()

    def mirar(url):
        html = client.get(url).text
        return html[html.index('id="para-mirar"'):html.index("Ritmo del mes")]
    assert "aviso de octubre" in mirar("/") and "aviso de julio" in mirar("/")
    assert "aviso de julio" in mirar("/?month=2026-07") and "aviso de octubre" not in mirar("/?month=2026-07")
    assert "aviso de" not in mirar("/?month=2026-09")


def test_el_subtitulo_del_periodo_en_curso_es_corto_y_dice_hasta_cuando_compara(client):
    html = client.get("/?period=2026-Q4").text
    sub = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", html[html.index('class="subtitle">') + 17:].split("</div>")[0])).strip()
    assert re.fullmatch(r"octubre a diciembre · hasta el 10 oct · \d+ movimientos", sub)
    assert "T3 2026 hasta el 10 jul: " in html
    assert "frente a T3 2026 hasta el 10 jul" in html  # las fichas también, no solo la línea del ahorro
    conn = repo.connect(client.app.state.moooney.settings.paths.db_path)
    d = conn.execute("SELECT date FROM transactions WHERE flow_type = 'expense' GROUP BY date HAVING COUNT(*) = 1 ORDER BY date DESC").fetchone()[0]
    dia = client.get(f"/?start={d}&end={d}").text  # singular, y «al» en vez de «a el»
    assert re.search(r"\D1 movimiento\n", dia) and "l día anterior" in dia and "los 1 días" not in dia and "a el día" not in dia


def test_gastos_y_ingresos_lado_a_lado_en_un_solo_dibujo(client):
    """«De dónde viene» y «En qué se va» van uno al lado del otro y unidos: una cinta por cada fila, y lo que entra mide lo mismo
    que lo que sale. El mes y el periodo traen la misma forma, y el selector de periodo va antes que ella en el móvil."""
    for url in ("/?month=2026-09", "/?period=2026-Q3"):
        html = client.get(url).text
        flujo = html[html.index('class="flujo section"'):html.index("</section>", html.index('class="flujo section"'))]
        assert flujo.index("De dónde viene") < flujo.index("En qué se va") and 'id="ingresos"' in flujo
        entran, salen = re.findall(r'<svg class="cintas.*?</svg>', flujo, re.S)
        filas = flujo[flujo.index("<tbody>"):flujo.index("</tbody>")].count("<tr")
        assert entran.count("<path") == flujo.count("<li") >= 1 and salen.count("<path") == filas >= 5
        assert html.index("only-mobile") < html.index('class="flujo section"')


def test_trimestre_y_anio_tienen_su_tira_y_se_navega_sin_recargar(client):
    """Trimestre y año traen Ingresos/Gastos (conmutables), la ficha de Inversión y su tira de barras; los
    enlaces de periodo y la tira solo sustituyen #resumen (hx-select), y el mes trae «Lo que viene»."""
    for url, enlace in (("/?period=2026-Q3", r"\?period=\d{4}-Q[1-4]"), ("/?period=2026", r"\?period=\d{4}\"")):
        html = client.get(url).text
        assert html.count('id="resumen"') == 1 and html.count('class="flow-pick') == 3
        assert 'data-flow="both"' not in html and "Ahorro del periodo" in html  # el ahorro vive en la línea del modo
        tira = html[html.index('class="mbars"'):]
        tira = tira[:tira.index("</nav>")]
        assert tira.count('aria-current="date"') == 1 and re.search(enlace, tira), url
        assert 'hx-select="#resumen"' in tira and 'hx-swap="outerHTML show:window:top"' in tira
        for v in re.findall(r"--[hsp]:([\d.]+)%?", tira):
            assert 0 <= float(v) <= 100
    html = client.get("/?month=2026-09").text
    nav = html[html.index('class="period-nav"'):]
    assert 'hx-select="#resumen"' in nav[:300]
    assert "Lo que viene" in html and 'class="fcast"' in html and "Análisis completo" in html
    # en otras páginas el selector de periodo navega normal (no hay #resumen que sustituir)
    assert 'hx-select="#resumen"' not in client.get("/budgets").text


def test_la_linea_de_la_media_cabe_aunque_sus_meses_no_se_vean(tmp_path, monkeypatch):
    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    settings_path = build_demo(tmp_path / "demo", source_config=REPO_CONFIG, months=20)
    db = sqlite3.connect(tmp_path / "demo" / "moooney.db")
    db.execute("UPDATE transactions SET amount = amount * 10 WHERE date < '2025-11-01'")
    db.commit()
    with TestClient(create_app(settings_path)) as c:
        tira = c.get("/?month=2025-11").text.partition('class="mbars"')[2].partition("</nav>")[0]
    assert 'month=2025-10' not in tira and re.findall(r'avg-line \w+" style="--p:([\d.]+)', tira) == ["100.0", "100.0"]


def test_solvencia_estimada_en_tendencias(client):
    """La puntuación es una estimación propia, sin imitar escalas oficiales."""
    html = client.get("/trends").text
    assert 'id="solvencia"' in html and "Estimación propia de moooney" in html and "/100" in html
    assert not re.search(r"(?<![\d.])850\b(?!\s€)", html) and "FICO" not in html  # la escala, no un importe como 1.850 €


def test_tira_de_un_rango_solo_cuenta_su_parte(client):
    """Los meses del borde de un rango suman solo los días del rango (y salen «a medias»)."""
    html = client.get("/?start=2026-09-10&end=2026-09-10").text
    tira = html[html.index('class="mbars"'):]
    tira = tira[:tira.index("</nav>")]
    assert tira.count('class="mcol"') == 1 and "a medias" in tira


def test_movimientos_por_categoria_enlaces_limpios_y_filtro_oculto(client):
    r = client.get("/transactions?month=2026-09&group=cat")
    assert r.status_code == 200
    assert '<input type="hidden" name="group" value="cat">' in r.text
    enlaces = re.findall(r'href="([^"]+)"[^>]*>Ver los \d+</a>', r.text)
    assert enlaces
    for href in enlaces:
        assert "group=cat" not in href and "category=" in href
    r2 = client.get("/transactions?month=2026-09&category=Alimentacion&group=cat")
    assert "Agrupar la lista" not in r2.text and 'class="day-row"' in r2.text  # una sola categoría: por día
    assert 'href="/transactions?month=2026-09"' in r.text  # «Por día» quita group=cat


def test_resumen_delta_ingresos_usa_pos_al_subir(tmp_path, monkeypatch):
    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    sp = build_demo(tmp_path / "inc_demo", source_config=REPO_CONFIG, months=3)
    conn = sqlite3.connect(tmp_path / "inc_demo" / "moooney.db")
    with conn:
        conn.execute("INSERT INTO transactions (fingerprint, date, value_date, concept, concept_clean, amount,"
                     " balance, account, flow_type, category, subcategory, confidence, import_id, created_at)"
                     " VALUES ('extra-inc', '2026-10-05', '2026-10-05', 'INGRESO EXTRA', 'EXTRA', 1500.0,"
                     " 5000.0, '****0000', 'income', 'Ingresos', 'otros ingresos', 1.0, 1, '2026-10-05T00:00:00')")
    conn.close()
    with TestClient(create_app(sp)) as c:
        html = c.get("/").text
    ficha = html[html.index('data-flow="in"'):]
    ficha = ficha[:ficha.index("</button>")]
    assert re.search(r'class="mom pos"[^>]*>\+\d+\s% vs', ficha)


def test_la_ficha_del_mes_en_curso_compara_con_los_mismos_dias(client):
    """10 días de octubre frente a septiembre entero siempre salía «gastas menos», y «Ritmo del mes» decía lo contrario."""
    from moooney.dinero import variacion

    conn = repo.connect(client.app.state.moooney.settings.paths.db_path)
    gasto = lambda a, b: conn.execute(  # noqa: E731
        "SELECT -SUM(amount) FROM transactions WHERE flow_type IN ('expense', 'card_settlement') AND date BETWEEN ? AND ?", (a, b)).fetchone()[0]

    def ficha(html):
        f = html[html.index('data-flow="out"'):]
        return re.sub(r"<[^>]+>", "", re.search(r'<span class="mom.*?</span>', f[:f.index("</button>")]).group(0)).replace("−", "-").replace("\u00a0", " ")

    esperado = variacion(gasto("2026-10-01", "2026-10-10"), gasto("2026-09-01", "2026-09-10"))
    assert ficha(client.get("/").text) == f"{round(esperado):+d} % vs 1–10 sep"
    esperado = variacion(gasto("2026-09-01", "2026-09-30"), gasto("2026-08-01", "2026-08-31"))
    assert ficha(client.get("/?month=2026-09").text) == f"{round(esperado):+d} % vs ago"  # cerrado: el mes entero


def test_evolucion_titular_y_grafica_son_la_misma_categoria_y_la_media_va_con_meses_completos(client):
    def pagina(url):
        html = client.get(url).text
        tarjeta = html[html.index('id="evolucion"'):]
        titular = re.search(r'id="evo-nombre">([^<]+)<', tarjeta).group(1)
        # al elegir otra categoría solo se cambian #evo y el titular: los datos de la gráfica tienen que ir dentro, y ella fuera
        bloque = html[html.index('<div id="evo"'):html.index('<canvas id="chart-cat"')]
        datos = json.loads(re.search(r'id="cat-data">(.*?)</script>', bloque, re.S).group(1))
        return titular, datos["nombre"], datos["media"]

    titular, grafica, media = pagina("/trends")
    assert titular == grafica
    assert media[-1] is None and media[-2] is not None  # octubre va a medias
    assert pagina("/trends?category=Salud")[:2] == ("Salud", "Salud")


def test_una_direccion_mala_da_una_pagina_con_salida(client):
    nav = {"accept": "text/html,application/xhtml+xml"}
    for url, codigo in (("/noexiste", 404), ("/transactions?page=abc", 422), ("/alerts/ack-all", 405)):
        r = client.get(url, headers=nav)
        assert r.status_code == codigo and 'href="/"' in r.text and "detail" not in r.text, url
    assert client.get("/noexiste").json() == {"detail": "Not Found"}  # un programa sigue recibiendo JSON
    r = client.post("/transactions/999999/remove", data={"reason": "duplicado"}, headers={"hx-request": "true"})
    assert r.status_code == 404 and r.headers["X-Toast"] == "No se ha podido completar. Movimiento no encontrado." and not r.content  # HTMX: el motivo, en un aviso


def test_las_paginas_no_se_guardan_y_los_estaticos_si(client):
    assert client.get("/").headers["cache-control"] == "no-store"
    assert "immutable" in client.get("/static/app.css").headers["cache-control"]


def test_movimiento_sin_categoria_muestra_opcion_deshabilitada(tmp_path, monkeypatch):
    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    sp = build_demo(tmp_path / "null_cat", source_config=REPO_CONFIG, months=2)
    conn = sqlite3.connect(tmp_path / "null_cat" / "moooney.db")
    with conn:
        conn.execute("INSERT INTO transactions (fingerprint, date, value_date, concept, concept_clean, amount,"
                     " balance, account, flow_type, category, subcategory, confidence, import_id, created_at)"
                     " VALUES ('sin-cat', '2026-10-08', '2026-10-08', 'CARGO NUEVO', 'CARGO NUEVO', -12.0,"
                     " 100.0, '****0000', 'expense', NULL, NULL, NULL, 1, '2026-10-08T00:00:00')")
    conn.close()
    with TestClient(create_app(sp)) as c:
        html = c.get("/transactions?key=CARGO%20NUEVO").text
    assert '<option value="" selected disabled>Sin categoría…</option>' in html


def test_la_lista_de_categorias_va_una_vez_por_pagina(client):
    for url in ("/transactions", "/merchants?mode=all"):
        html = client.get(url).text
        desplegables = re.findall(r'<select id="[^"]*" name="category" class="quiet cat-select[^>]*>(.*?)</select>', html, re.S)
        lista = re.search(r'<template id="cat-lista">(.*?)</template>', html, re.S).group(1)
        assert len(desplegables) > 10 and html.count('id="cat-lista"') == 1
        puestas = [re.findall(r'<option value="([^"]*)" selected', d) for d in desplegables]
        assert all(len(p) == 1 and d.count("<option") == 1 for p, d in zip(puestas, desplegables, strict=True))
        assert {p[0] for p in puestas if "|" in p[0]} <= set(re.findall(r'<option value="([^"]*)"', lista))


def test_css_barras_y_acordeon_htmx():
    static = Path(__file__).resolve().parents[1] / "src" / "moooney" / "web" / "static"
    css = (static / "app.css").read_text(encoding="utf-8")
    assert ".job .bar {" in css and ".job .bar > span {" in css
    assert "\n.bar { height: 8px;" not in css
    js = (static / "summary.js").read_text(encoding="utf-8")
    assert "htmx:afterSettle" in js and "initJumps" in js
    assert "htmx:historyRestore" in js


def test_ajustes_deuda_y_limite_de_la_tarjeta(client, monkeypatch):
    import os

    for n in ("MOOONEY_DEBTS_COMPLETE", "MOOONEY_CARD_LIMIT"):
        monkeypatch.setenv(n, "")  # para que monkeypatch deshaga lo que guarde la web
    st = client.app.state.moooney
    st.env_sources = {}
    env_path = st.settings.paths.db_path.parent / ".env"
    assert "<strong>Deuda</strong>" not in client.get("/trends").text
    r = client.post("/settings/debt", data={"complete": "1", "limit": "12345"}, follow_redirects=True)
    assert "guardadas" in r.text and 'value="12345"' in r.text and "checked" in r.text
    assert "MOOONEY_CARD_LIMIT=12345" in env_path.read_text(encoding="utf-8")
    html = client.get("/trends").text
    assert "<strong>Deuda</strong>" in html and "de su límite" in html  # se aplica sin reiniciar
    for malo in ("abc", "-5", "nan", "inf"):
        r = client.post("/settings/debt", data={"complete": "1", "limit": malo}, follow_redirects=True)
        assert "mayor que cero" in r.text and os.environ["MOOONEY_CARD_LIMIT"] == "12345"
    client.post("/settings/debt", data={"limit": ""})  # casilla sin marcar y límite vacío
    assert os.environ["MOOONEY_DEBTS_COMPLETE"] == "0"
    assert "<strong>Deuda</strong>" not in client.get("/trends").text
    st.env_sources = {"MOOONEY_CARD_LIMIT": "entorno"}
    r = client.post("/settings/debt", data={"limit": "500"}, follow_redirects=True)
    assert "sigue mandando" in r.text and os.environ["MOOONEY_CARD_LIMIT"] == "0"


def test_los_simbolos_de_la_interfaz_tienen_fuente_propia():
    """Un símbolo nuevo sin fuente saldría como un cuadrado donde el sistema no lo tenga."""
    web = Path(__file__).resolve().parents[1] / "src" / "moooney" / "web"
    fuentes = (web / "static" / "vendor" / "fonts" / "fonts.css").read_text(encoding="utf-8")
    propios = {int(a, 16) for r in re.findall(r"simbolos\.woff2.*?unicode-range:([^;]+);", fuentes, re.S)
               for a in re.findall(r"U\+(\w+)", r)}
    ficheros = [*web.rglob("templates/**/*.html"), *(web / "static").glob("*.css"), *(web / "static").glob("*.js")]
    usados = {c for f in ficheros for c in f.read_text(encoding="utf-8") if ord(c) >= 0x2190}
    # Work Sans trae ↑ ↓ −; → ≈ ≥ están en cualquier fuente del sistema
    assert {c for c in usados if ord(c) not in propios} <= set("↑↓−→≈≥")
