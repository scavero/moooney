"""Un modelo en el propio equipo tarda en cargar y atiende de una en una. Se prueba contra un servidor de mentira que se porta así."""

import re
import time

import pytest

from moooney.config import load_settings
from moooney.db import repo
from moooney.demo import build_demo
from moooney.llm.client import (
    ESPERA_LOCAL,
    LLMClient,
    LLMError,
    LLMSettings,
    es_local,
    load_llm_settings,
)
from moooney.llm.decide import ChatJsonDecider
from moooney.web import service
from moooney.web.jobs import Job
from tests.servidor_falso import ServidorFalso
from tests.test_periods import REPO_CONFIG

SERIE_DE_ANTES = "timeout_s: 30\nmax_retries: 3\nbackoff_s: 1.0\nmax_concurrency: 8\n"


@pytest.fixture
def ajustes(tmp_path, monkeypatch):
    """Doce comercios inventados sin categoría, y `usa(servidor)` para ponerlo en Ajustes."""
    s = load_settings(build_demo(tmp_path / "demo", source_config=REPO_CONFIG, months=2))
    c = repo.connect(s.paths.db_path)
    with c:
        c.execute("DELETE FROM transactions")
        c.execute("DELETE FROM merchants")
        c.executemany("INSERT INTO transactions (fingerprint, date, concept, amount, account, created_at) VALUES (?, '2026-01-05', ?, ?, 'banco', 't')",
                      [(f"f{i}", f"COMPRA EN ZUTANERIA{chr(65 + i)}", -10.0 - i) for i in range(12)])
    c.close()
    monkeypatch.setenv("MOOONEY_OFFLINE", "0")
    monkeypatch.setenv("LITELLM_API_KEY", "sk-inventada-123")

    def usa(servidor, **modelos):
        monkeypatch.setenv("LITELLM_BASE_URL", servidor.url)
        monkeypatch.setenv("MOOONEY_LLM_MODEL", "chat")
        for env, modelo in modelos.items():
            monkeypatch.setenv(env, modelo)
        return s
    return usa


def _categoriza(s) -> Job:
    job = Job(id="x", name="Categorizar")
    service.job_categorize(s, service.Paths(REPO_CONFIG, s), job)
    return job


def _sin_categoria(s) -> int:
    c = repo.connect(s.paths.db_path)
    try:
        return c.execute("SELECT COUNT(*) FROM transactions WHERE category IS NULL").fetchone()[0]
    finally:
        c.close()


@pytest.mark.parametrize(("url", "local"), [
    ("http://localhost:11434/v1", True), ("http://127.0.0.1:8080/v1", True), ("http://[::1]:1234/v1", True),
    ("http://host.docker.internal:11434/v1", True), ("https://api.ejemplo.invalid/v1", False), ("http://192.0.2.7:11434/v1", False), ("", False),
])
def test_que_es_este_equipo(url, local):
    assert es_local(url) is local
    s = LLMSettings(base_url=url)
    assert (s.espera, s.a_la_vez) == ((ESPERA_LOCAL, 1) if local else (30, 8))


@pytest.mark.parametrize(("yaml", "espera", "a_la_vez"), [
    ("", 300, 1),
    (SERIE_DE_ANTES, 300, 1),  # una copia de antes sin tocar
    (SERIE_DE_ANTES.replace("30", "120"), 120, 1),  # cambió la espera; el 8 sigue sin haberlo elegido
    ("max_concurrency: 8\n", 300, 8),  # en el fichero de ahora solo está lo que se pone a mano
    ("timeout_s: 30\nmax_retries: 3\nmax_concurrency: 8\n", 30, 8),
])
def test_lo_puesto_a_mano_manda(tmp_path, monkeypatch, yaml, espera, a_la_vez):
    monkeypatch.delenv("LITELLM_BASE_URL", raising=False)
    cfg = tmp_path / "llm.yaml"
    cfg.write_text("base_url: http://localhost:11434/v1\n" + yaml, encoding="utf-8")
    s = load_llm_settings(cfg)
    assert (s.espera, s.a_la_vez) == (espera, a_la_vez)
    cfg.write_text("base_url: https://api.ejemplo.invalid/v1\n" + SERIE_DE_ANTES, encoding="utf-8")
    s = load_llm_settings(cfg)
    assert (s.espera, s.a_la_vez, s.max_retries, s.backoff_s) == (30, 8, 3, 1.0)  # fuera de casa, como siempre


def test_en_casa_se_pregunta_de_una_en_una_y_se_espera_a_que_cargue(ajustes):
    with ServidorFalso(carga=0.3, por_respuesta=0.02) as f:
        s = ajustes(f, MOOONEY_LLM_EMBEDDINGS="parecidos")
        _categoriza(s)
        assert f.maximo == 1 and set(f.fin) == {200}
    assert _sin_categoria(s) == 0


def test_en_casa_no_se_repite_lo_que_ya_ha_agotado_la_espera(monkeypatch):
    """Al colgar, el servidor abandona la carga: repetir es volver a empezar."""
    monkeypatch.setenv("MOOONEY_OFFLINE", "0")
    with ServidorFalso(carga=5) as f:
        with LLMClient(LLMSettings(base_url=f.url, timeout_s=0.2, backoff_s=0)) as cli, pytest.raises(LLMError, match="más pequeño"):
            cli.embed(model="parecidos", texts=["TIENDA"], purpose="embedding")
        assert len(f.peticiones) == 1


def _pregunta(cli) -> dict:
    pregunta = {"category": {"type": "choice", "criteria": {"Ocio": "x", "Otros": "y"}}}
    return ChatJsonDecider(cli, "chat").decide("Concepto de un apunte: ZUTANERIA.", pregunta)


def test_la_respuesta_que_no_acaba_se_corta_y_se_dice(monkeypatch):
    monkeypatch.setenv("MOOONEY_OFFLINE", "0")
    with ServidorFalso(razona=True, tokens_s=1e6) as f:
        with LLMClient(LLMSettings(base_url=f.url, timeout_s=2)) as cli, pytest.raises(LLMError, match="sin terminar de responder"):
            _pregunta(cli)
        assert [p["max_tokens"] for p in f.peticiones] == [4000]


@pytest.mark.parametrize("motivo", [
    "'max_tokens' or 'max_completion_tokens' is too large: 4000. This model's maximum context length is 4096 tokens",
    "This model's maximum context length is 4096 tokens. However, you requested 5090 tokens (1090 in the messages, 4000 in the completion).",
])
def test_si_el_tope_no_cabe_se_pregunta_sin_el(monkeypatch, motivo):
    """Un modelo con poco contexto contestaba antes de haber tope: tiene que seguir contestando."""
    monkeypatch.setenv("MOOONEY_OFFLINE", "0")
    con_tope = {"max_tokens", "max_completion_tokens"}
    with ServidorFalso(rechaza=lambda c, _h: (400, {"error": {"message": motivo}}) if con_tope & c.keys() else None) as f, LLMClient(LLMSettings(base_url=f.url)) as cli:
        assert _pregunta(cli)["category"].choice == "Ocio"
        assert not con_tope & f.peticiones[-1].keys()


@pytest.mark.parametrize(("texto", "vale"), [('{"answers": {"category": {"choice": "Ocio"}}}\n\n\n', True), ('{"answers": {"category": {"cho', False)])
def test_cortada_con_el_json_entero_vale(monkeypatch, texto, vale):
    monkeypatch.setenv("MOOONEY_OFFLINE", "0")
    dato = {"choices": [{"message": {"content": texto}, "finish_reason": "length"}]}
    with ServidorFalso(rechaza=lambda _c, _h: (200, dato)) as f, LLMClient(LLMSettings(base_url=f.url)) as cli:
        if vale:
            assert _pregunta(cli)["category"].choice == "Ocio"
        else:
            with pytest.raises(LLMError, match="sin terminar de responder"):
                _pregunta(cli)


@pytest.mark.parametrize(("respuesta", "peticiones", "motivo"), [
    ((400, {"error": {"message": "nope"}}), 3, "rechaza la petición"),
    ((401, {}), 1, "no acepta la clave"),
    ((200, {"choices": [{"message": {"content": "Claro, es una tienda."}}]}), 8, "formato que se le pide"),
    ((200, {"choices": [{"message": {"content": '{"tienda": "Compras"}'}}]}), 8, "formato que se le pide"),
])
def test_varios_fallos_seguidos_paran_la_tanda_y_se_dice_por_que(ajustes, respuesta, peticiones, motivo):
    with ServidorFalso(rechaza=lambda _c, _h: respuesta) as f:
        s = ajustes(f)
        job = _categoriza(s)
        assert len(f.peticiones) == peticiones
    assert len(job.pausas) == 1 and motivo in job.pausas[0] and job.pausas[0] in job.lines
    assert _sin_categoria(s) == 12


def test_lo_clasificado_se_conserva_y_luego_se_sigue_por_donde_iba(ajustes):
    vistas: list = []

    def se_cae(cuerpo, _cabeceras):
        vistas.append(cuerpo)
        return (400, {}) if len(vistas) > 10 else None
    with ServidorFalso(rechaza=se_cae) as f:
        s = ajustes(f)
        assert _categoriza(s).pausas
        quedan = _sin_categoria(s)
        assert 0 < quedan < 12
        f.rechaza = None
        assert not _categoriza(s).pausas
    assert _sin_categoria(s) == 0


def test_un_fallo_suelto_no_para_nada(ajustes):
    turnos = iter(range(1000))
    with ServidorFalso(rechaza=lambda _c, _h: (400, {}) if next(turnos) % 3 == 0 else None) as f:
        job = _categoriza(ajustes(f))
    assert not job.pausas and any("rechaza la petición" in linea for linea in job.lines)  # pero se dice qué ha pasado


def test_el_aviso_de_la_pausa_sale_en_la_tarjeta_del_trabajo(ajustes, tmp_path):
    from fastapi.testclient import TestClient

    from moooney.web.app import create_app

    with ServidorFalso(rechaza=lambda _c, _h: (400, {})) as f:
        ajustes(f)
        with TestClient(create_app(tmp_path / "demo" / "config" / "settings.yaml"), headers={"Origin": "http://testserver"}) as web:
            t = web.post("/pipeline/jobs/categorize").text
            for _i in range(200):
                if 'data-job-status="running"' not in t:
                    break
                time.sleep(0.05)
                t = web.get("/pipeline/jobs/" + re.search(r'id="job-(\w+)"', t)[1]).text
    assert '<div class="notice warn">Se ha dejado de preguntar al modelo: el servidor de modelos rechaza' in t
