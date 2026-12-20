"""Asistente de chat: consultas deterministas, bucle con un modelo falso y página web. Datos de la demo."""

import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from moooney.analytics.recurring import detect_recurring, store_recurring
from moooney.chat import agent, tools
from moooney.db import repo
from moooney.demo import build_demo
from moooney.llm.client import CallRecorder, LLMClient, LLMSettings
from moooney.web.app import create_app

REPO_CONFIG = Path(__file__).resolve().parent.parent / "config"
SETTINGS = LLMSettings(base_url="https://test.local/v1", models={"redaccion": "qwen-test", "clef": "c"})


@pytest.fixture()
def demo(tmp_path, monkeypatch):
    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    settings_path = build_demo(tmp_path / "demo", source_config=REPO_CONFIG, months=8)
    conn = repo.connect(tmp_path / "demo" / "moooney.db")
    store_recurring(conn, detect_recurring(conn, "2026-10-10"), "t")
    yield settings_path, conn
    conn.close()


def test_todas_las_consultas_responden_y_pasan_la_barrera(demo):
    _, conn = demo
    ctx = tools.Context(conn)
    for t in tools.TOOLS:
        out = agent.run_tool(ctx, t.name, "{}" if t.name != "gasto_en_comercio" else '{"comercio": "MERCADONA"}')
        data = json.loads(out)
        assert "error" not in data, (t.name, data)
        assert "balance" not in out and "fingerprint" not in out and "iban" not in out.lower()
    assert set(tools.overview(ctx)) == {"hoy", "datos_desde", "datos_hasta", "categorias"}
    # para «¿cuánto ahorraré en enero?» el modelo necesita con qué ingresos contar
    prev = json.loads(agent.run_tool(ctx, "prevision", "{}"))
    assert prev["ingresos_habituales"] > 0 and "gasto_proximos_meses" in prev
    # el ahorro llega ya proyectado: con rentabilidad, la inversión crece más que lo aportado
    sin = json.loads(agent.run_tool(ctx, "ahorro", "{}"))["proyeccion_si_sigue_igual"]
    con = json.loads(agent.run_tool(ctx, "ahorro", '{"anios": 10, "rentabilidad_anual_pct": 4}'))["proyeccion_si_sigue_igual"]
    assert "inversion_con_intereses" not in sin and con["inversion_con_intereses"] > con["inversion_solo_aportado"] > 0


def test_errores_que_el_modelo_puede_corregir(demo):
    _, conn = demo
    ctx = tools.Context(conn)
    assert "Existen" in json.loads(agent.run_tool(ctx, "gasto_por_categoria", '{"categoria": "Inventada"}'))["error"]
    assert "AAAA-MM" in json.loads(agent.run_tool(ctx, "resumen_mes", '{"mes": "octubre"}'))["error"]
    assert "no existe" in json.loads(agent.run_tool(ctx, "borrar_todo", "{}"))["error"]
    assert "error" in json.loads(agent.run_tool(ctx, "resumen_mes", "no es json"))
    cat = tools.overview(ctx)["categorias"][0]
    out = json.loads(agent.run_tool(ctx, "gasto_por_categoria", json.dumps({"categoria": cat.upper()})))
    assert len(out["ultimos_12_meses"]) == 12


def test_pregunta_no_admite_datos_de_cuenta():
    with pytest.raises(ValueError):
        agent.check_question("   ")
    with pytest.raises(ValueError, match="no envío eso"):
        agent.check_question("¿qué pasa con ES66 0081 5700 23 4567890123?")
    assert agent.check_question("  ¿cómo   voy? ") == "¿cómo voy?"


def _fake_model(seen: list):
    """Primera vuelta: pide una consulta. Segunda: responde con la cifra que le devolvieron."""

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        tool_msgs = [m for m in body["messages"] if m["role"] == "tool"]
        if not tool_msgs:
            msg = {"content": None, "tool_calls": [{"id": "c1", "type": "function", "function": {
                "name": "resumen_mes", "arguments": '{"mes": "2026-09"}'}}]}
        else:
            gastos = json.loads(tool_msgs[-1]["content"])["gastos"]
            msg = {"content": f"En septiembre gastaste **{gastos} €**."}
        return httpx.Response(200, json={"choices": [{"message": msg}], "usage": {"prompt_tokens": 9}})

    return handler


def test_bucle_con_modelo_falso(demo, monkeypatch):
    _, conn = demo
    seen: list = []
    rec = CallRecorder(conn)
    client = LLMClient(SETTINGS, recorder=rec, transport=httpx.MockTransport(_fake_model(seen)))
    monkeypatch.delenv("MOOONEY_OFFLINE")
    monkeypatch.setenv("LITELLM_API_KEY", "clave-falsa")
    ans = agent.ask(client, SETTINGS, tools.Context(conn), "¿Cuánto gasté en septiembre?",
                    [{"role": "user", "content": "hola"}, {"role": "assistant", "content": "hola"}])
    rec.flush()
    assert ans.tools_used == ["resumen_mes"] and "En septiembre gastaste" in ans.content
    assert len(seen) == 2 and seen[0]["tools"] and seen[0]["model"] == "qwen-test"
    assert seen[0]["messages"][0]["role"] == "system" and "categorias" in seen[0]["messages"][0]["content"]
    assert [m["role"] for m in seen[0]["messages"][1:]] == ["user", "assistant", "user"]
    n = conn.execute("SELECT COUNT(*) FROM llm_calls WHERE purpose = 'chat'").fetchone()[0]
    assert n == 2


def test_si_anuncia_la_consulta_se_le_pide_que_la_haga(demo, monkeypatch):
    _, conn = demo
    monkeypatch.delenv("MOOONEY_OFFLINE")
    monkeypatch.setenv("LITELLM_API_KEY", "clave-falsa")
    replies = iter([
        {"content": "I need to call the recurrentes tool."},
        {"content": None, "tool_calls": [{"id": "c1", "type": "function",
                                          "function": {"name": "recurrentes", "arguments": "{}"}}]},
        {"content": "Te ha subido el gimnasio."},
    ])
    seen: list = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": next(replies)}]})

    client = LLMClient(SETTINGS, transport=httpx.MockTransport(handler))
    ans = agent.ask(client, SETTINGS, tools.Context(conn), "¿Qué me ha subido?")
    assert ans.content == "Te ha subido el gimnasio." and ans.tools_used == ["recurrentes"]
    assert seen[1]["messages"][-1] == {"role": "user", "content": agent.NUDGE}


def test_cifras_sin_consulta_se_le_pide_que_consulte(demo, monkeypatch):
    _, conn = demo
    monkeypatch.delenv("MOOONEY_OFFLINE")
    monkeypatch.setenv("LITELLM_API_KEY", "clave-falsa")
    replies = iter([
        {"content": "Llevas ahorrados 9.999 € en total."},  # de memoria, sin herramienta
        {"content": None, "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "ahorro", "arguments": "{}"}}]},
        {"content": "Llevas ahorrados 1.234 €."},
    ])
    seen: list = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": next(replies)}]})

    client = LLMClient(SETTINGS, transport=httpx.MockTransport(handler))
    ans = agent.ask(client, SETTINGS, tools.Context(conn), "¿Cuánto llevo ahorrado?")
    assert ans.content == "Llevas ahorrados 1.234 €." and ans.tools_used == ["ahorro"]
    assert seen[1]["messages"][-1] == {"role": "user", "content": agent.NUDGE_CIFRAS}


def test_historial_y_borrado(demo):
    _, conn = demo
    agent.save(conn, "user", "¿cómo voy?")
    agent.save(conn, "assistant", "Bien.", tools_used=["resumen_mes", "resumen_mes"])
    agent.save(conn, "assistant", "fallo", error=True)
    rows = agent.history(conn)
    assert [r["role"] for r in rows] == ["user", "assistant", "assistant"] and rows[1]["tools"] == "resumen_mes"
    assert agent.history_for_model(conn) == [{"role": "user", "content": "¿cómo voy?"},
                                             {"role": "assistant", "content": "Bien."}]
    agent.clear(conn)
    assert agent.history(conn) == []


def test_pagina(demo, monkeypatch):
    settings_path, conn = demo
    conn.close()
    with TestClient(create_app(settings_path)) as c:
        r = c.get("/chat")
        assert r.status_code == 200 and "modo offline" in r.text and "¿Cómo voy este mes?" in r.text
        r = c.post("/chat", data={"question": "¿cómo voy?"})
        assert r.status_code == 200 and "modo offline" in r.text and 'role="alert"' in r.text

    from moooney.web import service

    def fake_ask(conn, paths, question):
        agent.save(conn, "user", question)
        agent.save(conn, "assistant", "Vas **bien** <script>x</script>", tools_used=["resumen_mes"])
        return agent.Answer(content="Vas **bien** <script>x</script>", tools_used=["resumen_mes"])

    monkeypatch.setattr(service, "chat_ask", fake_ask)
    with TestClient(create_app(settings_path)) as c:
        r = c.post("/chat", data={"question": "¿cómo voy?"})
        assert "<strong>bien</strong>" in r.text and "<script>" not in r.text and "resumen del mes" in r.text
        # la respuesta trae, fuera de banda, con qué seguir: sale de la consulta usada y no repite lo preguntado
        assert 'id="chat-next"' in r.text and 'hx-swap-oob="true"' in r.text and "¿Y frente al mes pasado?" in r.text
        r = c.get("/chat")
        assert "Nueva conversación" in r.text and "<strong>bien</strong>" in r.text
        assert "Puedes seguir con:" in r.text and "chat-ideas" not in r.text
        # una respuesta sin consultas no pierde el hilo, y una lista pegada al párrafo sale como lista
        monkeypatch.setattr(service, "chat_ask", lambda conn, paths, q: (
            agent.save(conn, "user", q), agent.save(conn, "assistant", "x"),
            agent.Answer(content="Tus recibos:\n- Luz\n- Agua", tools_used=[]))[-1])
        r = c.post("/chat", data={"question": "¿y la luz?"})
        assert "<li>Luz</li>" in r.text and "¿Cómo acabaré el mes a este ritmo?" in r.text
        r = c.post("/chat/clear", follow_redirects=True)
        assert "Nueva conversación" not in r.text


def test_sugerencias_para_seguir(demo):
    from moooney.chat import followups

    _, conn = demo
    cat = followups.focus_category(conn)
    assert cat
    tras = followups.followups(conn, ["resumen_mes", "gasto_por_categoria"], ["¿cómo voy?"])
    assert len(tras) == 3 and any(cat in q for q in tras)  # manda la última consulta, con la categoría que se sale
    assert tras[0] == followups.BY_TOOL["gasto_por_categoria"][0].format(cat=cat)
    # no repite lo ya preguntado, aunque cambien mayúsculas o espacios
    again = followups.followups(conn, ["metas"], ["¿qué tendría que recortar  para llegar antes?"])
    assert "¿Qué tendría que recortar para llegar antes?" not in again and len(again) == 3
    # sin consultas reconocibles, las ideas generales
    assert followups.followups(conn, ["inventada"], []) == agent.SUGGESTIONS[:3]


def test_sugerencias_del_modelo_ligero(demo, monkeypatch):
    from moooney.chat import followups

    settings_path, conn = demo
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        content = '```json\n{"sugerencias": ["Sí, compáralo", "¿cómo voy?", "Mi IBAN es ES9121000418450200051332", 7, "¿Y el gym?"]}\n```'
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    client = LLMClient(SETTINGS, transport=httpx.MockTransport(handler))
    monkeypatch.setenv("LITELLM_API_KEY", "clave-falsa")
    monkeypatch.delenv("MOOONEY_OFFLINE")
    turns = [{"role": "user", "content": "¿cómo voy?"}, {"role": "assistant", "content": "Bien. ¿Lo comparo con septiembre?"}]
    # fuera lo ya preguntado, lo que no pasaría la barrera y lo que no es texto
    assert followups.model_followups(client, SETTINGS, turns) == ["Sí, compáralo", "¿Y el gym?"]
    assert seen[0]["model"] == followups.suggest_model(SETTINGS) and "Asistente: Bien." in seen[0]["messages"][1]["content"]
    assert followups.model_followups(client, SETTINGS, turns[:1]) == [] and len(seen) == 1  # sin respuesta, no se llama
    roto = LLMClient(SETTINGS, transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"choices": [{"message": {"content": "no sé"}}]})))
    assert followups.model_followups(roto, SETTINGS, turns) == []
    conn.close()
    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    with TestClient(create_app(settings_path)) as c:  # offline: /chat/next cae en las deterministas
        r = c.get("/chat/next")
        assert r.status_code == 200 and "<html" not in r.text


def test_autocompletado_del_modelo_ligero(demo, monkeypatch):
    from moooney.chat import followups

    settings_path, conn = demo
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        content = '{"sugerencias": ["¿Cuánto gasto en gasolina al mes?", "Otra cosa distinta", "¿cuánto gasto", 3]}'
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    client = LLMClient(SETTINGS, transport=httpx.MockTransport(handler))
    monkeypatch.setenv("LITELLM_API_KEY", "clave-falsa")
    monkeypatch.delenv("MOOONEY_OFFLINE")
    # solo vale lo que empieza por lo tecleado y añade algo; los acentos y el «¿» que corrige el modelo no cuentan
    assert followups.model_completions(client, SETTINGS, [], "cuanto gasto en gas") == ["¿Cuánto gasto en gasolina al mes?"]
    seen.clear()
    assert followups.model_completions(client, SETTINGS, [], "¿Cuánto  gasto") == ["¿Cuánto gasto en gasolina al mes?"]
    assert "ha escrito hasta ahora: ¿Cuánto gasto" in seen[0]["messages"][1]["content"]
    assert followups.model_completions(client, SETTINGS, [], "¿Cu") == [] and len(seen) == 1  # muy corto: no se llama
    assert followups.model_completions(client, SETTINGS, [], "ES9121000418450200051332") == [] and len(seen) == 1
    conn.close()
    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    from moooney.web import service

    with TestClient(create_app(settings_path)) as c:  # sin propuestas y sin conversación: nada que enseñar
        r = c.post("/chat/complete", data={"question": "¿Cuánto gasto"})
        assert r.status_code == 200 and "<button" not in r.text
    # con conversación: las del modelo se piden una vez y vuelven al recargar o al vaciar el campo
    conn = repo.connect(settings_path.parent.parent / "moooney.db")
    agent.save(conn, "user", "¿cómo voy?")
    agent.save(conn, "assistant", "Bien.", tools_used=["resumen_mes"])
    conn.close()
    calls = []
    monkeypatch.setattr(service, "chat_suggest", lambda conn, paths: calls.append(1) or ["Sugerencia del modelo"])
    with TestClient(create_app(settings_path)) as c:
        assert "Sugerencia del modelo" not in c.get("/chat").text  # aún no se ha pedido: salen las fijas
        assert "Sugerencia del modelo" in c.get("/chat/next").text
        assert "Sugerencia del modelo" in c.get("/chat").text and "Sugerencia del modelo" in c.get("/chat/next").text
        r = c.post("/chat/complete", data={"question": ""})
        assert "Sugerencia del modelo" in r.text and "Puedes seguir con:" in r.text and len(calls) == 1

    monkeypatch.setattr(service, "chat_complete", lambda conn, paths, typed: [typed + " en ocio?"])
    with TestClient(create_app(settings_path)) as c:  # con propuestas: botones que envían la frase completa
        r = c.post("/chat/complete", data={"question": "¿Cuánto gasto"})
        assert "¿Quieres decir…?" in r.text and "¿Cuánto gasto en ocio?" in r.text and "<option" not in r.text


def test_controles_del_autocompletado_en_la_plantilla():
    """Los controles que callan el autocompletado son JavaScript en la plantilla: que no se pierdan sin aviso."""
    import moooney.web

    tpl = Path(moooney.web.__file__).parent / "templates"
    page = (tpl / "chat.html").read_text(encoding="utf-8")
    assert page.count("getElementById('chat-wait').classList.contains('htmx-request')") == 2
    assert 'id="chat-wait"' in page and 'id="chat-q"' in page
    for name in ("chat.html", "partials/chat_turn.html"):  # las sugerencias no pisan lo que se está escribiendo
        assert "requestConfig.elt === this &amp;&amp; document.getElementById('chat-q').value" in (tpl / name).read_text(encoding="utf-8")
    assert "getElementById('chat-form').reset()" in (tpl / "partials/chat_next.html").read_text(encoding="utf-8")
    turn_tpl = (tpl / "partials/chat_turn.html").read_text(encoding="utf-8")
    assert '"ahorro": "ahorro e inversión"' in turn_tpl


def test_gasto_en_comercio_y_categoria_incluyen_mes_actual(demo):
    _, conn = demo
    ctx = tools.Context(conn)
    res_com = json.loads(agent.run_tool(ctx, "gasto_en_comercio", '{"comercio": "MERCADONA", "meses": 3}'))
    assert [m["mes"] for m in res_com["por_mes"]] == ["2026-08", "2026-09", "2026-10"]
    res_min = json.loads(agent.run_tool(ctx, "gasto_en_comercio", '{"comercio": "MERCADONA", "meses": 0}'))
    assert "error" not in res_min and [m["mes"] for m in res_min["por_mes"]] == ["2026-10"]
    res_cat = json.loads(agent.run_tool(ctx, "gasto_por_categoria", '{"mes": "2026-10", "categoria": "Alimentacion"}'))
    assert len(res_cat["ultimos_12_meses"]) == 12
    assert res_cat["ultimos_12_meses"][-1]["mes"] == "2026-10"
