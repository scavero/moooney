"""Privacidad (auditoría 2026-11, bloque B). Nombres y conceptos inventados."""

import json

import pytest
import yaml

from moooney.categorize import second_opinion as so
from moooney.categorize.keys import backfill_clean_keys
from moooney.categorize.normalize import clean_concept
from moooney.db import repo
from moooney.enrich.settings import load_enrichment_settings
from moooney.envfile import load_env_files, parse_env
from moooney.report.advice import colchon_tramo
from moooney.web.service import Paths, set_enrichment_enabled
from tests.test_phase5 import REPO_CONFIG


@pytest.mark.parametrize("concepto, clave", [
    ("PAGO A JUAN INVENTADO GARCIA", "PAGO A PARTICULAR"),
    ("ORDEN DE PAGO A FAVOR DE JUAN INVENTADO", "PAGO A PARTICULAR"),
    ("ABONO DE JUAN INVENTADO GARCIA", "ABONO DE PARTICULAR"),
    ("INGRESO JUAN INVENTADO", "ABONO DE PARTICULAR"),
    ("RECIBO JUAN INVENTADO GARCIA ALQUILER", "PARTICULAR"),
])
def test_los_nombres_no_entran_en_la_clave(concepto, clave):
    k = clean_concept(concepto)
    assert k.startswith(clave + " ") and "JUAN" not in k and "INVENTADO" not in k


@pytest.mark.parametrize("concepto, clave", [
    ("ABONO DE INTERESES", "ABONO DE INTERESES"),
    ("PAGO A CUENTA IRPF", "A CUENTA IRPF"),
    ("PAGO MOVIL EN SUPER INVENTADO", "SUPER INVENTADO"),
    ("COMPRA EN ROSA BAR INVENTADO, VIGO", "ROSA BAR INVENTADO"),  # comercio: se queda
    ("INGRESO EN CAJERO", "INGRESO EN CAJERO"),
])
def test_entidades_y_comercios_no_se_tocan(concepto, clave):
    assert clean_concept(concepto) == clave


def test_la_sal_cambia_el_codigo_y_las_claves_se_recalculan_solas(tmp_path, monkeypatch):
    sin_sal = clean_concept("TRANSFERENCIA A FAVOR DE ANA INVENTADA")
    conn = repo.connect(tmp_path / "x.db")
    with conn:
        conn.execute("INSERT INTO transactions (fingerprint, date, concept, concept_clean, amount, account,"
                     " created_at) VALUES ('f', '2026-01-01', 'TRANSFERENCIA A FAVOR DE ANA INVENTADA', ?, -5, 'c',"
                     " 't')", (sin_sal,))
        conn.execute("INSERT INTO merchants (key, category, subcategory, flow_type, source, confidence, updated_at)"
                     " VALUES (?, 'Vivienda', 'otros', 'expense', 'user', 1, 't')", (sin_sal,))
    backfill_clean_keys(conn)  # apunta la versión sin sal: nada cambia
    assert conn.execute("SELECT concept_clean FROM transactions").fetchone()[0] == sin_sal

    monkeypatch.setenv("MOOONEY_PARTY_SALT", "sal-de-prueba")
    con_sal = clean_concept("TRANSFERENCIA A FAVOR DE ANA INVENTADA")
    assert con_sal != sin_sal and con_sal.startswith("TRANSFERENCIA A PARTICULAR ")
    backfill_clean_keys(conn)
    assert conn.execute("SELECT concept_clean FROM transactions").fetchone()[0] == con_sal
    # la corrección del usuario pasa a la clave nueva
    assert conn.execute("SELECT category, source FROM merchants WHERE key = ?", (con_sal,)).fetchone()[:] == (
        "Vivienda", "user")


def test_la_sal_se_crea_una_vez_en_data_env(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    data = tmp_path / "data"
    load_env_files(data)
    primera = parse_env((data / ".env").read_text(encoding="utf-8"))["MOOONEY_PARTY_SALT"]
    monkeypatch.delenv("MOOONEY_PARTY_SALT")
    load_env_files(data)
    assert parse_env((data / ".env").read_text(encoding="utf-8"))["MOOONEY_PARTY_SALT"] == primera


def test_enriquecimiento_apagado_en_el_repo_y_la_eleccion_va_aparte(tmp_path):
    assert load_enrichment_settings(REPO_CONFIG / "enrichment.yaml").enabled is False
    cfg = tmp_path / "config"
    cfg.mkdir()
    (cfg / "enrichment.yaml").write_text((REPO_CONFIG / "enrichment.yaml").read_text(encoding="utf-8"),
                                         encoding="utf-8")
    set_enrichment_enabled(Paths(cfg), True)
    assert load_enrichment_settings(cfg / "enrichment.yaml").enabled is True
    assert yaml.safe_load((cfg / "enrichment.yaml").read_text(encoding="utf-8"))["enabled"] is False


def test_el_colchon_va_por_tramos():
    assert [colchon_tramo(x) for x in (None, 0.4, 2.0, 4.9, 8, 30)] == [
        None, "menos de 1", "1 a 3", "3 a 6", "6 a 12", "más de 12"]


class _Job:
    def __init__(self, key):
        self.key, self.op_type, self.avg_amount, self.n, self.gap_days = key, None, -20.0, 3, None


def test_texto_web_va_solo_y_no_decide_por_otras_claves(monkeypatch):
    llamadas = []

    def ask(client, llm, lote, taxonomy, web):
        llamadas.append([j.key for j in lote])
        # el texto de Internet intenta opinar sobre otra clave: no se acepta
        return [so.Opinion(key="OTRA TIENDA", category="Ingresos", confidence=1.0, why="")]

    jobs = [_Job("TIENDA WEB"), _Job("OTRA TIENDA")]
    monkeypatch.setattr(so, "dudosa_jobs", lambda *a, **k: jobs)
    monkeypatch.setattr(so, "_web_summaries", lambda conn, keys: {"TIENDA WEB": "texto de internet"})
    monkeypatch.setattr(so, "ask_batch", ask)
    aplicadas = []
    monkeypatch.setattr(so, "apply_opinion", lambda conn, job, op, tax, **k: aplicadas.append(job.key) or "kept")
    so.run_second_opinion(None, None, None, None)
    assert llamadas == [["TIENDA WEB"], ["OTRA TIENDA"]]
    assert aplicadas == ["OTRA TIENDA"]  # solo la opinión de la llamada de esa clave


def test_falso_positivo_de_la_barrera_descarta_solo_ese_texto(tmp_path):
    conn = repo.connect(tmp_path / "x.db")
    with conn:
        for k, s in (("GASOLINERA", "Gasolinera AP53 ABCDEFGHIJKLMNOP km 12"), ("CAFE", "Cafetería del centro")):
            conn.execute("INSERT INTO merchant_enrichment (key, query, summary, fetched_at) VALUES (?, ?, ?, 't')", (k, k, s))
    web = so._web_summaries(conn, ["GASOLINERA", "CAFE"])
    assert web == {"CAFE": "Cafetería del centro"}
    json.dumps(web)
