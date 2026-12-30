"""Reglas creadas desde la web. Todo inventado."""

from pathlib import Path

from fastapi.testclient import TestClient

from moooney import pais
from moooney.categorize import web_rules
from moooney.categorize.rules import Rule, load_rules, match_rules
from moooney.categorize.taxonomy import load_taxonomy
from moooney.config import load_settings
from moooney.db import repo
from moooney.demo import build_demo
from moooney.nombres import legible
from moooney.web.app import create_app

REPO_CONFIG = Path(__file__).resolve().parent.parent / "config"


def test_patron_desde_texto():
    p1 = web_rules.build_pattern("  gasolinera  del norte", "empieza")
    p2 = web_rules.build_pattern("Café (centro)", "contiene")
    assert p1 == "^GASOLINERA DEL NORTE"
    assert p2 == r"CAFE \(CENTRO\)"
    assert web_rules.describe(p1) == ("empieza por", "GASOLINERA DEL NORTE")
    assert web_rules.describe(p2) == ("contiene", "CAFE (CENTRO)")
    assert web_rules.describe("^A|B")[0] == "expresión"


def test_orden_local_web_general(tmp_path):
    cfg = tmp_path / "config"
    cfg.mkdir()
    for f in ("rules.yaml", "categories.yaml"):
        (cfg / f).write_text((REPO_CONFIG / f).read_text(encoding="utf-8"), encoding="utf-8")
    tx = load_taxonomy(cfg / "categories.yaml")
    web = web_rules.path_for(cfg / "rules.yaml")
    web_rules.add(web, Rule(pattern="^NOMINA", category="Ocio", subcategory=tx.categories["Ocio"].subcategories[0],
                            flow_type="expense"))
    assert match_rules("NOMINA EMPRESA", load_rules(cfg / "rules.yaml", tx)).category == "Ocio"  # web > general
    (cfg / "rules.local.yaml").write_text(
        "rules:\n  - {pattern: '^NOMINA', category: Ingresos, subcategory: nomina, flow_type: income}\n", encoding="utf-8")
    assert match_rules("NOMINA EMPRESA", load_rules(cfg / "rules.yaml", tx)).category == "Ingresos"  # local > web
    assert web_rules.remove(web, "^NOMINA") and web_rules.read(web) == []


def test_desde_la_web(tmp_path, monkeypatch):
    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    settings_path = build_demo(tmp_path / "demo", source_config=REPO_CONFIG, months=3)
    s = load_settings(settings_path)
    conn = repo.connect(s.paths.db_path)
    key = conn.execute("SELECT key FROM merchants WHERE source != 'user' ORDER BY key LIMIT 1").fetchone()[0]
    conn.close()
    prefijo = key[:6]
    with TestClient(create_app(settings_path)) as c:
        assert "Tus reglas" in c.get("/merchants").text
        r = c.get("/merchants/rules/preview", params={"text": prefijo.lower(), "mode": "empieza"})
        assert "Encaja con" in r.text and legible(key) in r.text
        assert "al menos 3" in c.get("/merchants/rules/preview", params={"text": "a"}).text
        r = c.post("/merchants/rules", data={"text": prefijo, "mode": "empieza", "target": "Ocio|nada"})
        assert "regla_error" in r.headers.get("location", "") or r.status_code == 200
        sub = load_taxonomy(settings_path.parent / "categories.yaml").categories["Ocio"].subcategories[0]
        r = c.post("/merchants/rules", data={"text": prefijo, "mode": "empieza", "target": f"Ocio|{sub}"})
        assert "Regla guardada" in r.text
    conn = repo.connect(s.paths.db_path)
    cat = conn.execute("SELECT category, source FROM merchants WHERE key = ?", (key,)).fetchone()
    assert tuple(cat) == ("Ocio", "rule")
    assert web_rules.read(settings_path.parent / "rules.web.yaml")[0].pattern.startswith("^")


def test_una_regla_nueva_vale_para_lo_que_no_tiene_categoria(tmp_path, monkeypatch):
    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    settings_path = build_demo(tmp_path / "demo", source_config=REPO_CONFIG, months=3)
    s = load_settings(settings_path)
    conn = repo.connect(s.paths.db_path)
    with conn:
        for i in range(2):
            conn.execute("INSERT INTO transactions (fingerprint, date, concept, concept_clean, amount, account, created_at)"
                         " VALUES (?, '2026-10-01', 'ZUMOS FALSOS', 'ZUMOS FALSOS', -5, 'c', 't')", (f"z{i}",))
    with TestClient(create_app(settings_path)) as c:
        r = c.get("/merchants/rules/preview", params={"text": "zumos", "mode": "empieza"}).text
        assert "1 comercio</strong> · 2 movimientos" in r and "Zumos Falsos" in r and "sin categoría" in r
        for destino in ("Compras|online", "Ocio|cultura"):  # me equivoco, la quito y la creo bien
            r = c.post("/merchants/rules", data={"text": "zumos", "mode": "empieza", "target": destino}).text
            assert "Regla guardada" in r and " 0 comercios actualizados" not in r
            assert {tuple(f) for f in conn.execute("SELECT category, subcategory FROM transactions WHERE concept_clean = 'ZUMOS FALSOS'")
                    } == {tuple(destino.split("|"))}
            r = c.post("/merchants/rules/delete", data={"pattern": "^ZUMOS"}).text
            assert "1 comercio que solo categorizaba ella queda sin categoría: para volver a categorizarlo," in r


def test_quitar_una_regla_la_deja_como_si_no_hubiera_existido(tmp_path):
    import shutil

    import numpy as np

    from moooney.categorize.embed import store_embedding
    from moooney.web import service

    for f in ("rules.yaml", "categories.yaml"):
        shutil.copy(REPO_CONFIG / f, tmp_path / f)
    paths = service.Paths(tmp_path)
    conn = repo.connect(tmp_path / "x.db")
    pais.pon(conn, pais.ESPANA)
    claves = ("CAFETERIA INVENTADA", "ZUMOS FALSOS NORTE", "ZUMOS FALSOS SUR", "DEVOLUCION ZUMOS FALSOS NORTE", "SUMOS FALSOS NORTE",
              "ZUMOS A MANO")
    with conn:
        for k in claves:
            conn.execute("INSERT INTO transactions (fingerprint, date, concept, concept_clean, amount, account, created_at)"
                         " VALUES (?, '2026-10-01', ?, ?, -5, 'c', 't')", (k, k, k))

    def pon(key, source, category="Compras", sub="online"):
        repo.upsert_merchant(conn, key=key, category=category, subcategory=sub, flow_type="expense", source=source,
                             confidence=1.0, updated_at="t")
        repo.propagate_to_transactions(conn, key=key, category=category, subcategory=sub, flow_type="expense", confidence=1.0)

    def ahora():
        return {r["key"]: (r["category"], r["source"]) for r in conn.execute("SELECT key, category, source FROM merchants")}

    pon("CAFETERIA INVENTADA", "rule", "Alimentacion", "restaurantes")
    pon("ZUMOS A MANO", "user")
    service.reapply_all_rules(conn, paths)
    antes = ahora()
    # dos reglas del usuario; una casa también con la general de cafeterías
    web = web_rules.path_for(paths.rules)
    for texto in ("CAFETERIA", "ZUMOS"):
        web_rules.add(web, Rule(pattern=f"^{texto}", category="Ocio", subcategory="cultura", flow_type="expense"))
    pon("ZUMOS FALSOS NORTE", "clef")
    pon("ZUMOS FALSOS SUR", "clef")
    service.reapply_all_rules(conn, paths)
    # con la regla puesta llega otro comercio que se parece y hereda su categoría
    store_embedding(conn, key="ZUMOS FALSOS NORTE", model="m", vector=np.array([1.0, 0.0]), updated_at="t")
    store_embedding(conn, key="SUMOS FALSOS NORTE", model="m", vector=np.array([1.0, 0.01]), updated_at="t")
    pon("SUMOS FALSOS NORTE", "embedding", "Ocio", "cultura")
    assert ahora()["CAFETERIA INVENTADA"] == ahora()["DEVOLUCION ZUMOS FALSOS NORTE"] == ("Ocio", "rule")

    for patron, quedan in (("^CAFETERIA", 0), ("^ZUMOS", 4)):
        assert web_rules.remove(web, patron)
        assert service.unrule(conn, paths, patron) == quedan
    assert ahora() == antes and antes["ZUMOS A MANO"] == ("Compras", "user")
    assert conn.execute("SELECT COUNT(*) FROM transactions WHERE category = 'Ocio'").fetchone()[0] == 0
