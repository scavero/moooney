"""Deciders: cómo se pregunta a los modelos y cómo se lee la respuesta.

ChatJsonDecider vale para cualquier modelo de chat: pide JSON con response_format.
Un modelo de decisión como Clef-Flash no conversa: se le manda un único mensaje de usuario
cuyo content es un JSON {"state": ..., "questions": ...} y responde en message.content con
JSON {"answers": {...}} (formato en docs/DESIGN.md).
"""

import json
import re
from typing import Protocol

from pydantic import BaseModel

from moooney.idioma import N_
from moooney.llm.anonymize import assert_safe_state
from moooney.llm.client import LLMClient, LLMError, LLMSettings


class Answer(BaseModel):
    choice: str | None = None
    confidence: float = 0.0
    probabilities: dict[str, float] = {}


class Decider(Protocol):
    def decide(self, state: str, questions: dict) -> dict[str, Answer]: ...


FORMATO = N_("el modelo no contesta en el formato que se le pide (JSON). Prueba otro en Ajustes")
_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)


def parse_clef_response(text: str) -> dict[str, Answer]:
    """Convierte el content de Clef en respuestas. Acepta el envoltorio
    {"answers": {...}] o las respuestas sueltas, y formas abreviadas."""
    cleaned = _FENCE.sub("", text.strip())
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise LLMError(FORMATO) from exc
    if not isinstance(data, dict):
        raise LLMError(FORMATO)
    answers = data.get("answers") if isinstance(data.get("answers"), dict) else data
    out: dict[str, Answer] = {}
    for qid, value in answers.items():
        if isinstance(value, dict):
            probs = value.get("probabilities")
            out[qid] = Answer(
                choice=None if value.get("choice") is None else str(value["choice"]),  # en las de sí o no viene un booleano
                confidence=float(value.get("confidence") or 0.0),
                probabilities=(
                    {str(k): float(v) for k, v in probs.items()} if isinstance(probs, dict) else {}
                ),
            )
        elif isinstance(value, (str, int, float, bool)):
            out[qid] = Answer(choice=str(value), confidence=0.0)
    return out


# Una respuesta buena ocupa unos cientos de tokens; el resto es sitio para los que razonan en servidores que no dejan apagarlo.
MAX_TOKENS = 4000


def _ask_json(client: LLMClient, *, model: str, state: str, questions: dict, purpose: str,
              response_format: dict | None = None, system: str | None = None) -> dict[str, Answer]:
    assert_safe_state(state)
    content = json.dumps({"state": state, "questions": questions}, ensure_ascii=False)
    messages = [*([{"role": "system", "content": system}] if system else []), {"role": "user", "content": content}]
    with client.racha(model):
        raw = client.chat(model=model, messages=messages, purpose=purpose,
                          response_format=response_format, max_tokens=MAX_TOKENS)
        try:
            answers = parse_clef_response(raw)
        except (ValueError, TypeError) as exc:  # una confianza que no es un número
            raise LLMError(FORMATO) from exc
        if not answers.keys() & questions.keys():
            raise LLMError(FORMATO)
        return answers


class ClefChatDecider:
    """clef-flash: un solo mensaje de usuario con el estado y las preguntas."""

    def __init__(self, client: LLMClient, model: str, purpose: str = "categorize") -> None:
        self.client = client
        self.model = model
        self.purpose = purpose

    def decide(self, state: str, questions: dict) -> dict[str, Answer]:
        return _ask_json(
            self.client, model=self.model, state=state, questions=questions, purpose=self.purpose
        )


def _answers_schema(questions: dict) -> dict:
    props: dict = {}
    for qid, spec in questions.items():
        qtype = spec.get("type")
        if qtype == "choice":
            props[qid] = {
                "type": "object",
                "properties": {
                    "choice": {"type": "string", "enum": list(spec.get("criteria", {}))},
                    "confidence": {"type": "number"},
                },
                "required": ["choice", "confidence"],
            }
        else:  # noul (sí/no)
            props[qid] = {
                "type": "object",
                "properties": {
                    "choice": {"type": "boolean"},
                    "confidence": {"type": "number"},
                },
                "required": ["choice", "confidence"],
            }
    return {
        "type": "object",
        "properties": {
            "answers": {
                "type": "object",
                "properties": props,
                "required": list(props),
            }
        },
        "required": ["answers"],
    }


_INSTRUCCIONES = (
    "Clasificas movimientos bancarios. Recibes un JSON con «state» (lo que se sabe del movimiento) y «questions» (preguntas con id). "
    "En las de tipo choice, elige exactamente una de las claves de «criteria», copiada tal cual, según su descripción; en las demás, "
    "responde true o false. «confidence» va de 0 a 1 y dice cuánto te fías: si no reconoces el comercio, elige Otros con confianza baja. "
    'Responde solo con JSON: {"answers": {"<id>": {"choice": ..., "confidence": ...}}}'
)


class ChatJsonDecider:
    """Cualquier modelo de chat, con response_format JSON Schema y la confianza que él mismo dice tener."""

    def __init__(self, client: LLMClient, model: str, purpose: str = "categorize") -> None:
        self.client = client
        self.model = model
        self.purpose = purpose

    def decide(self, state: str, questions: dict) -> dict[str, Answer]:
        schema = _answers_schema(questions)
        response_format = {
            "type": "json_schema",
            "json_schema": {"name": "answers", "strict": False, "schema": schema},
        }
        return _ask_json(
            self.client,
            model=self.model,
            state=state,
            questions=questions,
            purpose=self.purpose,
            response_format=response_format,
            system=_INSTRUCCIONES,
        )


def build_decider(settings: LLMSettings, client: LLMClient, purpose: str = "categorize") -> Decider:
    if clef := settings.models.get("clef"):
        return ClefChatDecider(client, clef, purpose)
    if modelo := settings.models.get("redaccion"):
        return ChatJsonDecider(client, modelo, purpose)
    raise LLMError(N_("no hay modelo elegido. Ponlo en Ajustes"))
