"""Fase 4: la web sobre la base de demostración (sintética). Sin red: offline forzado."""

import re
import sqlite3
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from moooney.demo import build_demo, generate_transactions
from moooney.web import auth
from moooney.web.app import create_app, eur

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
    assert eur(1234.6) == "1.235 €"
    assert eur(-42.1, 2) == "-42,10 €"
    assert eur(None) == "—"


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
    assert "Qué está cambiando" in r.text and "Lectura del modelo" in r.text and "rango probable" in r.text
    assert 'id="jump-panel"' in r.text  # el panel donde summary.js abre el detalle de la tarjeta elegida
    r = client.get("/transactions?month=2026-09&category=Alimentacion&q=MERCADONA")
    assert r.status_code == 200 and "MERCADONA" in r.text


def test_movimientos_con_color_por_categoria_y_agrupables(client):
    """Cada movimiento lleva un punto del color de su categoría y la lista se agrupa por categoría."""
    r = client.get("/transactions?month=2026-09")
    assert r.status_code == 200 and 'class="cat-dot"' in r.text  # el color también en la vista por día
    assert "Por día" in r.text and "Por categoría" in r.text and 'class="pager"' in r.text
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
    r = client.get("/transactions", params={"key": "MERCADONA", "undo": "1"}, follow_redirects=True)
    assert r.status_code == 200 and "Corrección deshecha" in r.text
    # la clave vuelve a la clasificación de la cascada determinista (regla), no a la manual
    conn = sqlite3.connect(tmp_path / "demo" / "moooney.db")
    row = conn.execute("SELECT category, source FROM merchants WHERE key = 'MERCADONA'").fetchone()
    conn.close()
    assert row == ("Alimentacion", "rule")


def test_presupuestos_proponer_y_fijar(client):
    r = client.get("/budgets")
    assert "Proponer presupuesto" in r.text
    r = client.post("/budgets/propose", data={"months": 6, "cut": 10}, follow_redirects=True)  # recorte en %
    assert r.status_code == 200 and "Proyección fin de mes" in r.text and "Mes transcurrido" in r.text
    assert "Alimentacion" in r.text
    r = client.post("/budgets/Ocio", data={"amount": 50, "month": "2026-10"})
    assert r.status_code == 200 and "Ocio" in r.text and 'value="50"' in r.text
    r = client.post("/budgets/Ocio", data={"amount": 0, "month": "2026-10"})
    assert r.status_code == 200 and r.text.strip() == ""


def test_presupuestos_dice_si_vas_ritmo(client):
    """El desvío a fecha de hoy se dice en palabras (color + texto, no solo color de marca)."""
    client.post("/budgets/propose", data={"months": 6, "cut": 10})
    r = client.get("/budgets")
    assert 'class="pace' in r.text
    assert "por encima de tu ritmo" in r.text or "por debajo de tu ritmo" in r.text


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
        assert "app.css?v=88" in r.text
        assert "resumen-top" in r.text  # el selector queda en la fila del título en todas las vistas
        for nodo in ('<div class="period-nav"', '<nav class="mbars"'):
            attrs = re.search(re.escape(nodo) + r"([^>]*)>", r.text)
            assert attrs and "show:window:top" in attrs.group(1), (path, nodo)
    assert "show:window:top" in client.get("/").text  # el default de window.go (gráficas) también
    r = client.get("/")
    assert "beforeSwap" in r.text and "scrollTo(0, 0)" in r.text  # sube antes de insertar: nada se reacomoda bajo el lector


def test_alertas_recalcular_y_marcar_vistas(client):
    r = client.post("/alerts/refresh", follow_redirects=True)
    assert r.status_code == 200
    # una sola lista, con el tipo en palabras y nunca el identificador interno
    assert ("Importe anómalo" in r.text or "Cargo duplicado" in r.text) and "anomalous_amount" not in r.text
    assert r.text.count('class="alert-table"') == 1 and "Qué significa cada aviso" in r.text
    first_id = r.text.split('hx-post="/alerts/')[1].split("/")[0]
    r = client.post(f"/alerts/{first_id}/ack")
    assert r.status_code == 200
    r = client.post("/alerts/ack-all", follow_redirects=True)
    assert "Nada pendiente" in r.text


def test_cola_de_dudosas_y_saltar(client):
    r = client.get("/merchants")
    assert r.status_code == 200 and "Revisar dudosos" in r.text and "Últimos movimientos" in r.text
    assert "<details class=\"all-keys\" >" in r.text  # la tabla, plegada
    assert "<details class=\"all-keys\" open>" in client.get("/merchants?mode=all").text
    first = r.text.split('<div class="key">')[1].split("</div>")[0]
    r = client.get(f"/merchants?skip={first}")
    assert r.status_code == 200 and "2 de" in r.text
    second = r.text.split('<div class="key">')[1].split("</div>")[0]
    assert second != first
    # etiquetas humanas, nunca identificadores internos
    r = client.get("/transactions")
    # (solo pueden aparecer como value= de un formulario, nunca como texto visible)
    for ident in ("card_settlement", "transfer_internal", "clef_web", "anomalous_amount"):
        assert f">{ident}<" not in r.text and f"{ident} ·" not in r.text
    assert "ingresos" in r.text and "gastos" in r.text


def test_alertas_filtro_por_nivel(client):
    client.post("/alerts/refresh")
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
    assert client.post(f"/transactions/{tx_id}/category", data={"category": "Ocio"}).status_code == 404
    assert client.get("/shared", follow_redirects=False).status_code == 404
    assert "etiquetas" not in client.get("/transactions/export.csv?month=2026-09").text.splitlines()[0]


def test_pipeline_trabajos_en_segundo_plano(client):
    r = client.post("/pipeline/jobs/ingest")
    assert r.status_code == 200 and "Importar Excel nuevos" in r.text
    job_id = r.text.split('id="job-')[1].split('"')[0]
    for _ in range(50):
        r = client.get(f"/pipeline/jobs/{job_id}")
        if "terminado" in r.text or "error" in r.text:
            break
        time.sleep(0.05)
    assert "terminado" in r.text and "no hay ficheros" in r.text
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
    assert "subcategorías omitidas: modo offline" in r.text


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
        r = c.get("/")
        assert r.status_code == 200
        assert "Datos de demostración" in r.text and "Vivienda" in r.text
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
    assert r.status_code == 200 and "sin configurar" in r.text and "Ajustes" in r.text

    r = client.post("/settings/key", data={"name": "LITELLM_API_KEY", "value": " sk-prueba-1234wxyz "}, follow_redirects=True)
    assert r.status_code == 200 and "Clave guardada" in r.text and "configurada" in r.text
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
    assert "Clave quitada" in r.text and "sin configurar" in r.text
    assert "LITELLM_API_KEY=" not in env_path.read_text(encoding="utf-8")


def test_ajustes_interruptor_offline(client):
    import os

    r = client.post("/settings/offline", data={"enabled": "0"}, follow_redirects=True)
    assert r.status_code == 200 and os.environ["MOOONEY_OFFLINE"] == "0" and "desactivado" in r.text
    r = client.post("/settings/offline", data={"enabled": "1"}, follow_redirects=True)
    assert os.environ["MOOONEY_OFFLINE"] == "1" and "activado" in r.text


def test_prueba_de_conexion_con_transporte_simulado(tmp_path, monkeypatch):
    import httpx

    from moooney.web import service

    monkeypatch.delenv("MOOONEY_OFFLINE", raising=False)
    monkeypatch.setenv("LITELLM_API_KEY", "sk-x")
    ok = httpx.MockTransport(lambda r: httpx.Response(200, json={"data": [
        {"id": m} for m in ("clef-flash", "qwen3.8-flash-next-fp8", "bge-m3", "gemma-4-e2b", "otro")]}))
    res = service.test_llm_connection(service.Paths(REPO_CONFIG), transport=ok)
    assert res["ok"] and "Conexión correcta" in res["message"]
    corto = httpx.MockTransport(lambda r: httpx.Response(200, json={"data": [{"id": "clef-flash"}]}))
    res = service.test_llm_connection(service.Paths(REPO_CONFIG), transport=corto)
    assert not res["ok"] and "no ofrece" in res["message"]
    res = service.test_llm_connection(service.Paths(REPO_CONFIG), transport=httpx.MockTransport(lambda r: httpx.Response(401)))
    assert not res["ok"] and "401" in res["message"]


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
    g = group_by_day(rows)
    assert [x["date"] for x in g] == ["2026-09-02", "2026-09-01"]
    assert g[0]["total"] == 15.0 and len(g[0]["rows"]) == 2 and g[1]["total"] == -1.5
    assert fecha_larga("2026-09-02") == "miércoles 2 de septiembre"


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
    from moooney.web import queries, service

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
    assert "Ocio" in queries.subcategories_by_category(conn, "2000-01-01", "2100-01-01")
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
        # lo único abierto: la entrada, los estáticos y la ruta de salud
        assert c.get("/health").text == "ok" and c.get("/static/app.css").status_code == 200
        assert "Contraseña" in c.get("/login").text
        assert c.post("/login", data={"user": "ana", "password": "otra"}).status_code == 401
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
    assert html.count('class="flow-pick') == 3 and 'data-flow-part="out"' in html and 'data-flow-part="in"' in html
    assert 'data-flow="both"' not in html  # «Ambos» ya no es un botón: es la vista por defecto
    assert 'class="flow-pick flow-inv" href="/trends#ahorro"' in html  # la inversión es una ficha, enlazada a su sección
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
    assert 'Previsión a fin de mes' in html and "Hasta hoy llevas" in html
    assert "a fin de mes," not in html  # la línea ya no repite la previsión del titular
    # mes cerrado: el titular es el ahorro del mes y la línea añade la tasa, no el mismo número
    html = client.get("/?month=2026-09").text
    assert "Ahorro del mes" in html and "Tasa de ahorro" in html


def test_el_saldo_de_hoy_sale_junto_a_la_prevision(client):
    """El saldo de la cuenta estaba escondido en la línea gris del subtítulo («no aparece el saldo,
    solo el previsto»). Ahora sale en el titular, junto a la cifra grande, con una sparkline de su
    evolución y el mismo azul que la línea de saldo de Tendencias; el subtítulo ya no lo repite."""
    html = client.get("/").text
    assert 'class="verdict-saldo"' in html and "Saldo en la cuenta" in html
    assert 'class="spark-saldo"' in html
    assert "· saldo <strong>" not in html  # el subtítulo ya no lo repite


def test_gastos_y_ingresos_lado_a_lado_con_la_misma_forma(client):
    """«En qué se va» y «De dónde viene» son tarjetas hermanas de la misma fila y con la misma forma
    (dona + leyenda): cada una lleva su parte del modo de la tira, y la de ingresos trae su dona
    agrupada por categoría (income-data). El periodo trae la misma forma."""
    html = client.get("/?month=2026-09").text
    fila = html[html.index("home-split"):]
    fila = fila[:fila.index("home-cats")]
    assert "En qué se va" in fila and "De dónde viene" in fila
    assert fila.count("<canvas") == 2 and 'id="chart-donut"' in fila and 'id="chart-donut-in"' in fila
    assert 'id="ingresos"' in fila  # el ancla «de dónde viene ↓» sigue funcionando
    assert fila.count('data-flow-part="out"') == 1 and fila.count('data-flow-part="in"') == 1
    assert 'id="income-data"' in fila
    # el selector de periodo completo va bajo la cabecera en móvil, no al final de la página
    assert html.index('only-mobile') < html.index('home-split')
    q3 = client.get("/?period=2026-Q3").text
    assert 'id="chart-donut-in"' in q3 and 'id="income-data"' in q3
    fila = q3[q3.index("home-split"):]
    fila = fila[:fila.index("Mes a mes")]
    assert "En qué se va" in fila and "De dónde viene" in fila
    assert q3.index('only-mobile') < q3.index('home-split')  # el selector también arriba en periodo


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


def test_solvencia_estimada_en_tendencias_y_resumen(client):
    """La puntuación es una estimación propia, sin imitar escalas oficiales, y el resumen la enlaza."""
    html = client.get("/trends").text
    assert 'id="solvencia"' in html and "Estimación propia de moooney" in html and "/100" in html
    assert "850" not in html and "FICO" not in html
    assert "Solvencia estimada" in client.get("/").text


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
    enlaces = re.findall(r'href="([^"]+)"[^>]*>Ver los \d+ →</a>', r.text)
    assert enlaces
    for href in enlaces:
        assert "group=cat" not in href and "category=" in href
    r2 = client.get("/transactions?month=2026-09&category=Alimentacion&group=cat")
    enlaces2 = re.findall(r'href="([^"]+)"[^>]*>Ver los \d+ →</a>', r2.text)
    assert enlaces2 and all("AlimentacionAlimentacion" not in h and "group=cat" not in h for h in enlaces2)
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
    assert re.search(r'class="mom pos"[^>]*>\+\d+ % vs', ficha)
    with TestClient(create_app(sp)) as c:
        html_neg = c.get("/?month=2026-09").text  # en la demo base sin extra en sep, revisamos la plantilla directa
    assert "bars.mom_inc >= 0" in (Path(__file__).resolve().parents[1] / "src" / "moooney" / "web" / "templates"
                                   / "dashboard.html").read_text(encoding="utf-8")
    assert html_neg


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
