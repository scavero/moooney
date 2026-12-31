"""Los nombres de personas no llegan a un modelo, los conozca moooney o no. Todos inventados."""

import json

import httpx
import pytest

from moooney.categorize.normalize import clean_concept, operation_type
from moooney.categorize.pipeline import KeyJob, apply_embeddings, build_state, questions_for
from moooney.chat import agent
from moooney.chat.tools import Context
from moooney.db import repo
from moooney.llm.client import LLMClient
from moooney.llm.tapados import TAPADO, Nombres, tapada
from tests.test_chat import SETTINGS


@pytest.mark.parametrize("concepto", [
    "RECIBO XIANA INVENTADA CASTROMIL", "INGRESO NEKANE INVENTADA", "COMPRA BIZUM XIANA INVENTADA", "RECIBO ZYXWA QUERTIANEZ", "DEVOLUCION RECIBO ZYXWA QUERTIANEZ",
    "XIANA INVENTADA CASTROMIL", "INVENTADA CASTROMIL NEKANE", "TRANSFERENCIA DE ZYXWA QUERTIANEZ, CONCEPTO CENA", "BIZUM DE ZYXWA QUERTIANEZ CONCEPTO CENA"])
def test_no_sale_el_nombre(concepto):
    clave = tapada(clean_concept(concepto), operation_type(concepto))
    assert not {"XIANA", "NEKANE", "INVENTADA", "CASTROMIL", "ZYXWA", "QUERTIANEZ"} & set(clave.split()), clave


@pytest.mark.parametrize("concepto", [
    "RECIBO GIMNASIO LUNA AZUL", "RECIBO ENERGIA DEL NORTE SL", "RECIBO COMUNIDAD PROPIETARIOS SOL", "COMPRA EN MARTIN BROWER MADRID", "RECIBO NETFLIX", "BIZUM ENVIADO",
    "TIENDA LUNA AZUL", "COFFEE CORNER LEEDS", "TRASPASO INTERNO", "NOMINA ACME", "COMISION MANTENIMIENTO CUENTA", "BIZUM DE ANA CONCEPTO CENA"])
def test_un_comercio_sigue_saliendo(concepto):
    clave = clean_concept(concepto)
    assert tapada(clave, operation_type(concepto)) == clave


def test_el_modelo_que_clasifica_no_lo_ve():
    job = KeyJob("ZYXWA QUERTIANEZ", 3, -300.0, 30, "recibo domiciliado")
    assert "ZYXWA" not in build_state(job) and TAPADO in build_state(job)
    # sin ver el nombre no puede decir que es un traspaso: dejaría de contar como gasto
    q = questions_for(job, {"category": {"criteria": {"Vivienda": "", "Transferencias": ""}}})
    assert list(q["category"]["criteria"]) == ["Vivienda"]
    assert apply_embeddings(None, [job], object(), "m") == (0, [job])  # ni hereda la categoría de otro nombre tapado


def test_el_chat_habla_de_alguien_sin_saber_quien_es(tmp_path, monkeypatch):
    monkeypatch.setenv("MOOONEY_OFFLINE", "")
    conn = repo.connect(tmp_path / "x.db")
    with conn:
        conn.execute("INSERT INTO imports (id, sha256, filename, imported_at, rows_total, rows_new) VALUES (1, 'h', 'f', 't', 0, 0)")
        for i, (dia, concepto) in enumerate([("2026-01-05", "RECIBO XIANA INVENTADA CASTROMIL"), ("2026-02-05", "RECIBO XIANA INVENTADA CASTROMIL"), ("2026-02-28", "COMPRA EN TIENDA LUNA")]):
            conn.execute("INSERT INTO transactions (import_id, account, date, value_date, concept, concept_clean, amount, category, flow_type, fingerprint, created_at)"
                         " VALUES (1, 'c', ?, ?, ?, ?, -300, 'Vivienda', 'expense', ?, 't')", (dia, dia, concepto, clean_concept(concepto), str(i)))
    codigo = Nombres(conn).tapa("XIANA INVENTADA CASTROMIL")
    assert codigo.startswith(TAPADO)
    enviado, vuelta = [], iter([
        {"content": "", "tool_calls": [{"id": "1", "function": {"name": "comercios_top", "arguments": '{"mes":"2026-02"}'}}]},
        {"content": "", "tool_calls": [{"id": "2", "function": {"name": "gasto_en_comercio", "arguments": json.dumps({"comercio": codigo})}}]},
        {"content": f"A **{codigo.title()}** le pagas 300 € al mes."}])

    def responde(r):
        enviado.append(r.content.decode())
        return httpx.Response(200, json={"choices": [{"message": next(vuelta)}]})

    client = LLMClient(SETTINGS, transport=httpx.MockTransport(responde))
    a = agent.ask(client, SETTINGS, Context(conn), "¿cuánto pago a Xiana Inventada Castromil?")
    assert a.content == "A **Xiana Inventada Castromil** le pagas 300 € al mes."
    assert '\\"encontrado\\":true' in enviado[-1]  # con el código también se busca
    assert "TIENDA LUNA" in enviado[-1] and not any("inventada" in e.lower() for e in enviado)
    # y lo ya contestado, al volver como conversación, tampoco lo lleva
    conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('cifras_ocultas_desde', '2000')")
    agent.save(conn, "assistant", a.content)
    assert "Inventada" not in agent.history_for_model(conn)[0]["content"]
    conn.close()


def test_en_pocos_dias_no_salen_comercios_ni_centimos(tmp_path):
    from moooney.db import repo as r
    conn = r.connect(tmp_path / "x.db")
    with conn:
        conn.execute("INSERT INTO imports (id, sha256, filename, imported_at, rows_total, rows_new) VALUES (1, 'h', 'f', 't', 0, 0)")
        for i, dia in enumerate(("2026-01-02", "2026-02-10", "2026-03-31")):
            conn.execute("INSERT INTO transactions (import_id, account, date, value_date, concept, concept_clean, amount, category, flow_type, fingerprint, created_at)"
                         " VALUES (1, 'c', ?, ?, 'COMPRA EN CAFE LUNA', 'CAFE LUNA', -6.26, 'Ocio', 'expense', ?, 't')", (dia, dia, str(i)))

    def pide(desde, hasta):
        return agent.run_tool(Context(conn), "resumen_periodo", {"desde": desde, "hasta": hasta})

    assert "error" in json.loads(pide("2026-02-10", "2026-02-10"))
    semana = pide("2026-02-08", "2026-02-14")
    assert "CAFE LUNA" not in semana and "6.26" not in semana and json.loads(semana)["totales"]["gastos"] == 6
    assert "CAFE LUNA" in pide("2026-02-01", "2026-02-28")
    conn.close()
