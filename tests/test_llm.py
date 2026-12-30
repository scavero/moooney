"""Capa LLM: cliente con reintentos y registro, offline, anonymize y deciders."""

import json
from collections import deque

import httpx
import pytest

from moooney.db import repo
from moooney.llm.anonymize import AnonymizeError, assert_safe_state
from moooney.llm.client import CallRecorder, LLMClient, LLMError, LLMSettings, offline_enabled
from moooney.llm.decide import (
    ChatJsonDecider,
    ClefChatDecider,
    build_decider,
    parse_clef_response,
)

CLEF_CONTENT = json.dumps(
    {
        "answers": {
            "category": {
                "choice": "Alimentacion",
                "confidence": 0.47,
                "probabilities": {"Alimentacion": 0.47, "Otros": 0.3},
            },
            "flow_type": {"choice": "expense", "confidence": 0.93},
            "is_recurring": {"confidence": 0.4},
        }
    }
)

STATE = "Concepto: MERCADONA FALSA. Importe medio: -40.0 EUR (12 apariciones, 4 dias)."


def _settings() -> LLMSettings:
    return LLMSettings(
        base_url="https://test.local/v1",
        models={"clef": "clef-flash", "redaccion": "modelo-chat", "embeddings": "embed-test"},
        backoff_s=0.001,
    )


def _client(responses, seen, recorder=None) -> LLMClient:
    queue = deque(responses)

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content.decode("utf-8")))
        item = queue.popleft()
        if isinstance(item, int):
            return httpx.Response(item)
        return httpx.Response(200, json=item)

    return LLMClient(
        _settings(), recorder=recorder, transport=httpx.MockTransport(handler), sleeper=lambda s: None
    )


def _ok(content: str = CLEF_CONTENT) -> dict:
    return {
        "choices": [{"message": {"content": content}}],
        "usage": {"prompt_tokens": 11, "completion_tokens": 7},
    }


def test_chat_devuelve_content_y_registra_llamada(tmp_path, monkeypatch):
    monkeypatch.setenv("LITELLM_API_KEY", "sk-test")
    conn = repo.connect(tmp_path / "moo.db")
    recorder = CallRecorder(conn)
    seen: list = []
    client = _client([_ok()], seen, recorder)
    content = client.chat(model="clef-flash", messages=[{"role": "user", "content": "x"}],
                          purpose="categorize")
    assert content == CLEF_CONTENT
    recorder.flush()
    row = conn.execute("SELECT model, purpose, input_tokens, output_tokens, payload_hash"
                       " FROM llm_calls").fetchone()
    assert (row["model"], row["purpose"]) == ("clef-flash", "categorize")
    assert (row["input_tokens"], row["output_tokens"]) == (11, 7)
    assert len(row["payload_hash"]) == 64


def test_offline_bloquea_la_red(monkeypatch):
    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    assert offline_enabled()
    seen: list = []
    client = _client([_ok()], seen)
    with pytest.raises(LLMError, match="offline"):
        client.chat(model="m", messages=[], purpose="p")
    assert seen == []


def test_sin_clave_no_manda_cabecera_y_sin_servidor_lo_dice(monkeypatch):
    monkeypatch.delenv("LITELLM_API_KEY", raising=False)
    cabeceras: list = []

    def handler(req):
        cabeceras.append(req.headers.get("authorization"))
        return httpx.Response(200, json=_ok())

    LLMClient(_settings(), transport=httpx.MockTransport(handler)).chat(model="m", messages=[], purpose="p")
    assert cabeceras == [None]
    with pytest.raises(LLMError, match="Ponlo en Ajustes"):
        LLMClient(LLMSettings()).chat(model="m", messages=[], purpose="p")


def test_se_adapta_al_servidor_que_rechaza_un_parametro(monkeypatch):
    """Hay servidores que no admiten max_tokens o response_format: se repite como lo entienden, sin entrar en bucle."""
    vistos: list = []

    def handler(req):
        cuerpo = json.loads(req.content)
        vistos.append(sorted(cuerpo))
        if "max_tokens" in cuerpo:
            return httpx.Response(400, text="Unsupported parameter: use 'max_completion_tokens' instead")
        if "response_format" in cuerpo:
            return httpx.Response(400, text="response_format is not supported")
        return httpx.Response(200, json=_ok())

    cli = LLMClient(_settings(), transport=httpx.MockTransport(handler))
    cli.chat(model="m", messages=[], purpose="p", max_tokens=5, response_format={"type": "json_object"})
    assert vistos[-1] == ["max_completion_tokens", "messages", "model"] and len(vistos) == 3
    siempre = httpx.MockTransport(lambda r: httpx.Response(400, text="max_completion_tokens response_format temperature"))
    with pytest.raises(LLMError, match="rechaza la petición"):
        LLMClient(_settings(), transport=siempre).chat(model="m", messages=[], purpose="p", max_tokens=5)


def test_modelo_generico_recibe_instrucciones_y_puede_responder_con_booleanos():
    seen: list = []
    texto = json.dumps({"answers": {"category": {"choice": "Otros", "confidence": 0.4},
                                    "is_recurring": {"choice": True, "confidence": 0.9}}})
    cli = _client([{"choices": [{"message": {"content": texto}}]}], seen)
    r = ChatJsonDecider(cli, "cualquiera").decide(STATE, {"category": {"type": "choice", "criteria": {"Otros": "x"}}})
    assert r["category"].choice == "Otros" and r["is_recurring"].choice == "True"
    assert [m["role"] for m in seen[0]["messages"]] == ["system", "user"]


def test_reintenta_500_y_graba_una_sola_vez(tmp_path, monkeypatch):
    monkeypatch.setenv("LITELLM_API_KEY", "sk-test")
    conn = repo.connect(tmp_path / "moo.db")
    seen: list = []
    recorder = CallRecorder(conn)
    client = _client([500, 502, _ok()], seen, recorder)
    client.chat(model="m", messages=[{"role": "user", "content": "h"}], purpose="p")
    assert len(seen) == 3
    recorder.flush()
    assert conn.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0] == 1


def test_401_no_reintenta_y_queda_registrado(tmp_path, monkeypatch):
    monkeypatch.setenv("LITELLM_API_KEY", "sk-test")
    conn = repo.connect(tmp_path / "moo.db")
    seen: list = []
    recorder = CallRecorder(conn)
    client = _client([401], seen, recorder)
    with pytest.raises(LLMError, match="no acepta la clave"):
        client.chat(model="m", messages=[{"role": "user", "content": "h"}], purpose="p")
    assert len(seen) == 1
    recorder.flush()
    assert conn.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0] == 1


@pytest.mark.parametrize(("fallo", "texto"), [
    (httpx.ConnectError("[Errno -5] No address associated with hostname"), "no se llega al servidor de modelos. Revisa la conexión en Ajustes"),
    (httpx.ReadTimeout("timed out"), "el modelo tarda demasiado en responder. Vuelve a intentarlo en un rato"),
    (httpx.LocalProtocolError("Illegal header value b'Bearer sk-test'"), "no se llega al servidor de modelos. Revisa la conexión en Ajustes"),
    (503, "el servidor de modelos no puede atender ahora. Vuelve a intentarlo en un rato"),
    (404, "el servidor de modelos rechaza la petición. Prueba la conexión en Ajustes"),
])
def test_el_error_se_entiende_y_el_detalle_va_al_registro(monkeypatch, caplog, fallo, texto):
    monkeypatch.setenv("LITELLM_API_KEY", "sk-test")

    def red(_req):
        if isinstance(fallo, int):
            return httpx.Response(fallo)
        raise fallo

    client = LLMClient(_settings(), transport=httpx.MockTransport(red), sleeper=lambda s: None)
    with pytest.raises(LLMError) as e:
        client.chat(model="m", messages=[], purpose="p")
    assert str(e.value) == texto
    assert (str(fallo) if isinstance(fallo, int) else type(fallo).__name__) in caplog.text and "sk-test" not in caplog.text


def test_parse_respuesta_clef_con_envoltorio():
    answers = parse_clef_response("```json\n" + CLEF_CONTENT + "\n```")
    assert answers["category"].choice == "Alimentacion"
    assert answers["category"].probabilities["Otros"] == 0.3
    assert answers["flow_type"].confidence == 0.93
    assert answers["is_recurring"].choice is None  # noul: solo confianza
    assert answers["is_recurring"].confidence == 0.4


def test_parse_respuesta_sin_envoltorio_y_abreviada():
    answers = parse_clef_response('{"category": "Otros", "flow_type": {"choice": "expense"}}')
    assert answers["category"].choice == "Otros"
    assert answers["flow_type"].confidence == 0.0


def test_parse_respuesta_no_json_error():
    with pytest.raises(LLMError, match="JSON"):
        parse_clef_response("esto no es json")


def test_clef_decider_un_solo_mensaje_con_json():
    seen: list = []
    client = _client([_ok()], seen)
    decider = ClefChatDecider(client, "clef-flash")
    answers = decider.decide(STATE, {"category": {"type": "choice", "criteria": {"Otros": "x"}}})
    assert answers["category"].choice == "Alimentacion"
    body = seen[0]
    assert len(body["messages"]) == 1
    assert body["messages"][0]["role"] == "user"
    inner = json.loads(body["messages"][0]["content"])
    assert inner["state"] == STATE
    assert "questions" in inner
    assert "response_format" not in body


def test_decider_de_chat_envia_json_schema():
    seen: list = []
    client = _client([_ok()], seen)
    decider = ChatJsonDecider(client, "modelo-chat")
    decider.decide(STATE, {"category": {"type": "choice", "criteria": {"Otros": "x"}}})
    rf = seen[0]["response_format"]
    assert rf["type"] == "json_schema"
    enum = rf["json_schema"]["schema"]["properties"]["answers"]["properties"]["category"][
        "properties"
    ]["choice"]["enum"]
    assert enum == ["Otros"]


def test_anonymize_rechaza_antes_de_tocar_red(monkeypatch):
    monkeypatch.setenv("LITELLM_API_KEY", "sk-test")
    seen: list = []
    decider = ClefChatDecider(_client([_ok()], seen), "clef-flash")
    malo = "Concepto: TRANSFERENCIA. IBAN ES66 0081 5700 23 4567890123."
    with pytest.raises(AnonymizeError):
        decider.decide(malo, {})
    assert seen == []


def test_anonymize_checkeos_unitarios():
    assert_safe_state(STATE)
    for malo in (
        "referencia 12345678901234 en juego",
        "tarjeta 4000 0000 0000 0002 fin",
        "saldo real 1234.5678 euros",
        "cuenta ES6600815700234567890123",
    ):
        with pytest.raises(AnonymizeError):
            assert_safe_state(malo)


def test_build_decider_segun_los_modelos():
    client = _client([], [])
    s = _settings()
    s.models = {"clef": "c", "redaccion": "r"}
    assert isinstance(build_decider(s, client), ClefChatDecider)
    s.models = {"clef": "", "redaccion": "r"}
    assert isinstance(build_decider(s, client), ChatJsonDecider)
    s.models = {}
    with pytest.raises(LLMError, match="Ajustes"):
        build_decider(s, client)


def test_respuesta_200_no_json_da_llmerror_y_registra(tmp_path, monkeypatch):
    monkeypatch.setenv("LITELLM_API_KEY", "sk-test")
    conn = repo.connect(tmp_path / "moo.db")
    recorder = CallRecorder(conn)
    client = LLMClient(
        _settings(),
        recorder=recorder,
        transport=httpx.MockTransport(lambda r: httpx.Response(200, text="<html>error</html>")),
        sleeper=lambda s: None,
    )
    with client:
        with pytest.raises(LLMError, match="no se entiende"):
            client.chat(model="m", messages=[{"role": "user", "content": "h"}], purpose="p")
    assert client._client is None
    recorder.flush()
    assert conn.execute("SELECT COUNT(*) FROM llm_calls WHERE purpose = 'p'").fetchone()[0] == 1


def test_http_client_compartido_en_concurrencia():
    from concurrent.futures import ThreadPoolExecutor

    client = LLMClient(_settings(), transport=httpx.MockTransport(lambda r: httpx.Response(200, json={})))
    with client:
        with ThreadPoolExecutor(max_workers=8) as pool:
            instancias = list(pool.map(lambda _: client._http(), range(16)))
        assert len({id(c) for c in instancias}) == 1
    assert client._client is None
