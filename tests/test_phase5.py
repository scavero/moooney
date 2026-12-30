"""Fase 5: informe con consejos (modelo falso), vigilancia de la carpeta y web del informe."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from moooney.analytics.recurring import detect_recurring, store_recurring
from moooney.config import load_settings
from moooney.db import repo
from moooney.demo import build_demo
from moooney.ingest.watch import pending_files, watch
from moooney.llm.anonymize import AnonymizeError, assert_safe_text
from moooney.nombres import legible
from moooney.report import advice
from moooney.web.app import create_app
from tests.conftest import make_santander_xlsx

REPO_CONFIG = Path(__file__).resolve().parent.parent / "config"


@pytest.fixture()
def demo(tmp_path, monkeypatch):
    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    settings_path = build_demo(tmp_path / "demo", source_config=REPO_CONFIG, months=8)
    conn = repo.connect(tmp_path / "demo" / "moooney.db")
    store_recurring(conn, detect_recurring(conn, "2026-10-10"), "t")
    yield settings_path, conn
    conn.close()


def test_payload_con_las_cifras_de_la_app(demo):
    _, conn = demo
    payload = advice.build_payload(conn)
    assert payload["mes"] == "2026-10" and payload["resumen"]["ingresos"] > 0
    assert "prevision_fin_de_mes" in payload
    nxt = payload["gasto_proximos_meses"]  # la misma previsión con rango que Tendencias
    assert [x["mes"] for x in nxt] == ["2026-11", "2026-12", "2027-01"]
    assert all(x["entre"][0] <= x["gasto_previsto"] <= x["entre"][1] for x in nxt)
    for c in payload["categorias"]:  # el comercio que más pesa es de esa misma categoría
        top = c["comercio_principal"]
        if top is None:  # solo si han devuelto más de lo gastado
            assert c["importe"] < 0
            continue
        del_mes = conn.execute("SELECT DISTINCT concept_clean FROM transactions WHERE category = ? AND substr(date, 1, 7) = '2026-10'",
                               (c["categoria"],)).fetchall()
        assert top["comercio"] in {legible(r[0]) for r in del_mes}
    with pytest.raises(AnonymizeError):
        assert_safe_text("ES66 0081 5700 23 4567890123", max_chars=100)
    with pytest.raises(AnonymizeError):
        assert_safe_text("x" * 101, max_chars=100)


def test_payload_avisos_de_su_mes_y_sentido_del_ahorro(demo):
    """El informe de un mes cerrado no lleva los avisos de hoy, y sacar dinero de la hucha no se lee como aportarlo."""
    _, conn = demo
    with conn:
        conn.execute("DELETE FROM alerts")
        conn.executemany("INSERT INTO alerts (type, severity, date, message, dedup_key) VALUES ('budget_100', 'critical', ?, ?, ?)",
                         [("2026-09-01", "Ocio de septiembre", "a"), ("2026-10-01", "Vivienda de octubre", "b")])
    payload = advice.build_payload(conn, "2026-09")
    assert [a["mensaje"] for a in payload["alertas_pendientes"]] == ["Ocio de septiembre"]
    assert payload["resumen"]["apartado_a_ahorro_o_inversion"] == 350
    with conn:  # en septiembre sale de la hucha más de lo que se aporta
        conn.execute("UPDATE transactions SET amount = 877 WHERE date LIKE '2026-09%' AND concept_clean LIKE '%HUCHA%'")
    resumen = advice.build_payload(conn, "2026-09")["resumen"]
    assert resumen["sacado_de_ahorro_o_inversion"] == 627 and "apartado_a_ahorro_o_inversion" not in resumen


def test_un_informe_antiguo_no_lleva_lo_de_hoy(demo):
    """La previsión, el saldo y los recurrentes activos son de hoy: van en el informe del mes en curso y en el del anterior, y en ninguno más."""
    _, conn = demo
    for mes, va in (("2026-10", True), ("2026-09", True), ("2026-08", False)):
        p = advice.build_payload(conn, mes)
        assert bool(p["gasto_proximos_meses"]) == ("Gasto previsto en" in advice.informe(conn, mes)) == va, mes
        assert any("al mes, " in h["titulo"] and h["titulo"].startswith("Suscripciones") for h in p["hallazgos"]) == va, mes
        assert any("Tu saldo cubre" in h["titulo"] for h in p["hallazgos"]) == va, mes


def test_la_prevision_dice_como_acaba_el_mes(demo):
    p = advice.build_payload(demo[1])
    for ahorro, dice in ((511, "; ahorrarías 511\u00a0€."), (-40, "; gastarías 40\u00a0€ más de lo que entra.")):
        p["prevision_fin_de_mes"]["ahorro"] = ahorro
        assert next(x for x in advice.frases(p)["Vigilar"] if "Previsión a fin de mes" in x).endswith(dice)


def test_el_informe_dice_el_mes_por_su_nombre_y_si_va_a_medias(demo):
    _, conn = demo
    texto = advice.informe(conn)
    assert texto.startswith("## En una frase\nEn octubre de 2026, hasta el día ") and "has ingresado" in texto and "2026-10" not in texto
    assert "## Qué haría yo" in texto and "## Vigilar" in texto
    cerrado = {**advice.build_payload(conn), "mes_completo": True, "en_curso": False,
               "resumen": {"ingresos": 2372, "gastos": 2500, "ahorro_neto": -128, "sacado_de_ahorro_o_inversion": 90}}
    assert advice.frases(cerrado)["En una frase"][0].replace("\u00a0", " ") == (
        "En octubre de 2026 ingresaste 2.372,00 € y gastaste 2.500,00 €: gastaste 128,00 € más de lo que entró. Además, sacaste 90,00 € de tus ahorros o inversiones.")


def test_un_mes_pasado_sin_todos_sus_datos_no_es_el_mes_en_curso(demo):
    """El primer mes con datos salía «hasta el día 10… llevas gastados», con el día del último extracto."""
    settings_path, conn = demo
    primero = conn.execute("SELECT MIN(substr(date, 1, 7)) FROM transactions").fetchone()[0]
    with conn:
        conn.execute("DELETE FROM transactions WHERE date < ?", (f"{primero}-08",))
    with TestClient(create_app(settings_path)) as c:
        informe, resumen = (c.get(f"{ruta}?month={primero}").text for ruta in ("/report", "/"))
        assert "ingresaste" in informe and "Puede que falten movimientos de ese mes" in informe and "hasta el día" not in informe
        assert "Mes cerrado, puede que falten movimientos" in resumen and "Ahorro del mes" in resumen
        assert "A día " not in resumen and "hasta hoy" not in resumen
        assert "hasta el día" in c.get("/report?month=2026-10").text and "A día <strong>" in c.get("/?month=2026-10").text


def test_las_acciones_van_por_impacto_y_no_hay_ahorros_inventados():
    """Un cargo suelto no es un ahorro mensual, una bajada no es algo que recortar y lo devuelto no es un gasto."""
    cat = {"pct": 40, "vs_media": 200, "comercio_principal": {"comercio": "TALLER INVENTADO", "importe": 220}}
    p = {"mes": "2026-09", "datos_hasta": "2026-10-05", "mes_completo": True, "en_curso": False, "frente_a": "media",
         "resumen": {"ingresos": 1000, "gastos": 500, "ahorro_neto": 500, "apartado_a_ahorro_o_inversion": 0},
         "categorias": [{"categoria": "Transporte", "importe": 300, **cat}, {"categoria": "Compras", "importe": -30, **cat, "vs_media": -90}],
         "hallazgos": [{"nivel": "warn", "titulo": "El banco te ha cobrado 24 € en 12 meses", "detalle": "5 cargos", "impacto_eur_mes": 2},
                       {"nivel": "warn", "titulo": "Transporte se dispara", "detalle": "Sobre todo por TALLER INVENTADO (220 €).", "impacto_eur_mes": 0},
                       {"nivel": "good", "titulo": "Ocio baja", "detalle": "Son 40 € menos.", "impacto_eur_mes": 40}],
         "alertas_pendientes": [{"nivel": "critical", "mensaje": "Ocio supera su presupuesto."}], "gasto_proximos_meses": []}
    f = {k: [x.replace("\u00a0", " ") for x in v] for k, v in advice.frases(p).items()}
    assert f == {
        "En una frase": ["En septiembre de 2026 ingresaste 1.000,00 € y gastaste 500,00 €: ahorraste 500,00 €."],
        "Dónde se va el dinero": ["**Transporte**: 300 €, el 40 % del gasto; 200 € más que su media. Lo que más pesa es TALLER INVENTADO, con 220 €.",
                                  "**Compras**: te han devuelto 30 € más de lo que has gastado."],
        "Qué haría yo": ["**El banco te ha cobrado 24 € en 12 meses.** 5 cargos."],
        "Vigilar": ["**Importante**: Ocio supera su presupuesto."]}
    sin = advice.frases({**p, "hallazgos": p["hallazgos"][1:]})["Qué haría yo"]
    assert sin == ["**Transporte se dispara.** Sobre todo por TALLER INVENTADO (220 €)."]


def test_los_textos_salen_al_abrir_la_pagina_y_con_los_datos_de_ese_momento(demo):
    """Ni se generan ni se guardan: no pueden quedarse antiguos, y lo que escribió el modelo en versiones anteriores ya no se enseña."""
    settings_path, conn = demo
    llamadas = conn.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0]
    with conn:
        conn.executemany("INSERT INTO reports (month, kind, model, content, created_at) VALUES ('2026-10', ?, 'm', 'Texto del modelo.', '2099-01-01')",
                         [("comentado",), ("lectura",)])
    with TestClient(create_app(settings_path)) as c:
        informe, lectura = c.get("/report?month=2026-10").text, c.get("/trends").text
        assert "En una frase" in informe and "Lo que está cambiando" in lectura and "Texto del modelo" not in informe + lectura
        assert "/report/generate" not in informe and "/trends/interpret" not in lectura
        with conn:
            conn.execute("UPDATE transactions SET amount = amount - 1000 WHERE id = (SELECT MAX(id) FROM transactions WHERE date LIKE '2026-10%'"
                         " AND flow_type = 'expense')")
        assert c.get("/report?month=2026-10").text != informe
    assert conn.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0] == llamadas


def test_watch_detecta_excel_nuevo_y_corre_la_pipeline(tmp_path, monkeypatch):
    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    settings_path = build_demo(tmp_path / "demo", source_config=REPO_CONFIG, months=3)
    settings = load_settings(settings_path)
    assert pending_files(settings) == []
    lines: list[str] = []
    assert watch(settings, settings_path.parent, lines.append, once=True) == 0
    # la primera vuelta guarda la copia del día (en la carpeta de la demo) y no hay nada nuevo
    assert lines[0].startswith("copia de seguridad: moooney-") and lines[1:] == ["nada nuevo"]
    assert len(list((tmp_path / "demo" / "backups").glob("moooney-*.db"))) == 1
    lines.clear()
    watch(settings, settings_path.parent, lines.append, once=True)
    assert lines == ["nada nuevo"]  # la segunda, el mismo día, ya no copia

    make_santander_xlsx(settings.paths.excel_dir / "nuevo.xlsx")
    assert [p.name for p in pending_files(settings)] == ["nuevo.xlsx"]
    lines.clear()
    runs = watch(settings, settings_path.parent, lines.append, once=True)
    assert runs == 1
    texto = "\n".join(lines)
    assert "nuevo.xlsx: 3 filas, 3 nuevas" in texto and "pipeline completada" in texto
    assert pending_files(settings) == []  # ya importado
    # bucle con sleeper falso: dos vueltas sin novedades y sale
    esperas: list[float] = []
    assert watch(settings, settings_path.parent, lines.append, interval=5, sleeper=esperas.append,
                 max_iterations=2) == 0
    assert esperas == [5]  # dos comprobaciones, una espera entre ellas


def _excel_ilegible(path: Path) -> Path:
    """Excel sintético con una cabecera que no casa con ningún perfil de banco."""
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.append(["Columna A", "Columna B", "Columna C"])
    ws.append(["x", "y", "z"])
    wb.save(path)
    return path


def test_watch_aparta_un_excel_ilegible_sin_caerse_ni_repetir(tmp_path, monkeypatch):
    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    settings_path = build_demo(tmp_path / "demo", source_config=REPO_CONFIG, months=3)
    settings = load_settings(settings_path)
    _excel_ilegible(settings.paths.excel_dir / "raro.xlsx")
    make_santander_xlsx(settings.paths.excel_dir / "bueno.xlsx")
    lines: list[str] = []
    esperas: list[float] = []
    runs = watch(settings, settings_path.parent, lines.append, interval=5, sleeper=esperas.append,
                 max_iterations=3)
    texto = "\n".join(lines)
    assert runs == 1  # el ilegible no relanza la pipeline en cada vuelta
    assert "bueno.xlsx: 3 filas, 3 nuevas" in texto
    assert "raro.xlsx: no se ha podido leer" in texto
    assert texto.count("raro.xlsx: no se ha podido importar; se ignora") == 1
    assert [p.name for p in pending_files(settings)] == ["raro.xlsx"]
    assert esperas == [5, 5]


def test_watch_no_se_cae_si_la_pipeline_falla(tmp_path, monkeypatch):
    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    settings_path = build_demo(tmp_path / "demo", source_config=REPO_CONFIG, months=3)
    settings = load_settings(settings_path)
    make_santander_xlsx(settings.paths.excel_dir / "nuevo.xlsx")

    def revienta(*args, **kwargs):
        raise RuntimeError("base de datos bloqueada")

    monkeypatch.setattr("moooney.ingest.watch.run_pipeline_once", revienta)
    lines: list[str] = []
    assert watch(settings, settings_path.parent, lines.append, interval=5, sleeper=lambda s: None,
                 max_iterations=2) == 0
    assert sum("error en la vigilancia (RuntimeError: base de datos bloqueada)" in x for x in lines) == 2


def test_watch_repite_la_pasada_que_se_quedo_a_medias(tmp_path, monkeypatch):
    """Si falla después de importar ya no hay fichero pendiente: sin la marca, los movimientos se quedaban sin categoría."""
    from moooney.ingest import watch as modulo
    from moooney.web import service

    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    settings_path = build_demo(tmp_path / "demo", source_config=REPO_CONFIG, months=3)
    settings = load_settings(settings_path)
    make_santander_xlsx(settings.paths.excel_dir / "nuevo.xlsx")
    real, fallos, avisos, lines = service.job_categorize, [1, 1], [], []

    def a_veces(*args, **kwargs):
        if fallos:
            fallos.pop()
            raise RuntimeError("base de datos bloqueada")
        return real(*args, **kwargs)

    monkeypatch.setattr(service, "job_categorize", a_veces)
    monkeypatch.setattr(modulo.automation, "notify", lambda que, *a, **k: avisos.append(que))

    def vueltas(n):
        return watch(settings, settings_path.parent, lines.append, interval=5, sleeper=lambda s: None, max_iterations=n)

    assert vueltas(2) == 0 and pending_files(settings) == []  # importado, pero sin categorizar
    assert len(fallos) == 1  # la segunda vuelta espera: no repite nada hasta que pase REINTENTO
    monkeypatch.setattr(modulo, "REINTENTO", 0)
    assert vueltas(4) == 1  # falla otra vez, a la siguiente termina y ya no se repite más
    assert avisos.count("falló la vigilancia de la carpeta") == 1
    assert "la última pasada no terminó: se repite" in lines and not list((tmp_path / "demo").glob("*.a-medias"))
    conn = repo.connect(settings.paths.db_path)
    assert conn.execute("SELECT COUNT(*) FROM transactions WHERE concept_clean IS NULL").fetchone()[0] == 0
