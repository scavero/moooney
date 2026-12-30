"""Qué preguntar a continuación: sugerencias para seguir la conversación con el asistente.

Deterministas, sin llamar al modelo: salen de las consultas que acaba de usar la respuesta
(si miró recurrentes, se proponen preguntas sobre recurrentes) y de la categoría que más se
sale de su media este mes. Así no cuestan tiempo ni envían nada fuera.
"""

import json
import re
import sqlite3
import unicodedata

from moooney.analytics import periods
from moooney.analytics.metrics import build_report
from moooney.categorize.taxonomy import nombre_categoria
from moooney.chat.agent import check_question, sugerencias
from moooney.idioma import N_, _, para_un_modelo
from moooney.llm.anonymize import AnonymizeError, assert_safe_text
from moooney.llm.client import LLMClient, LLMError, LLMSettings

# `{cat}` se sustituye por la categoría que más se sale de su media (o la mayor del mes).
BY_TOOL: dict[str, list[str]] = {
    "resumen_mes": [N_("¿Y frente al mes pasado?"), N_("¿Cómo acabaré el mes a este ritmo?"),
                    N_("¿En qué se me ha ido más este mes?")],
    "gasto_por_categoria": [N_("¿En qué comercios se va lo de {cat}?"), N_("¿Cómo ha ido {cat} en los últimos 12 meses?"),
                            N_("¿Cuánto podría recortar en {cat}?")],
    "comercios_top": [N_("¿Cuáles de esos son recibos o suscripciones?"), N_("¿En cuál gasto más que hace unos meses?")],
    "gasto_en_comercio": [N_("¿Cuánto supone eso al año?"), N_("¿Qué más gasto en esa categoría?")],
    "recurrentes": [N_("¿Cuáles me han subido de precio?"), N_("¿Cuánto suman al año mis recibos fijos?"),
                    N_("¿Cuál podría dar de baja?")],
    "presupuestos": [N_("¿En qué categorías me voy a pasar a este ritmo?"), N_("¿Qué límite debería ajustar?")],
    "alertas": [N_("¿Qué debería revisar primero?"), N_("¿Qué avisos se repiten cada mes?")],
    "hallazgos": [N_("¿Por dónde empiezo a recortar?"), N_("¿Cuánto ahorraría al año si lo hago?")],
    "prevision": [N_("¿Qué cargos quedan por llegar este mes?"), N_("¿Qué puedo hacer para acabar mejor el mes?")],
    "resumen_anio": [N_("¿Qué categoría ha subido más este año?"), N_("¿Cuál fue el mes más caro y por qué?")],
    "resumen_periodo": [N_("¿Qué categoría ha subido más en ese periodo?"), N_("¿Y el periodo anterior?")],
    "metas": [N_("¿Qué tendría que recortar para llegar antes?"), N_("¿Cuánto debería apartar al mes?")],
}


def _norm(q: str) -> str:
    """Para comparar frases: sin mayúsculas, acentos ni «¿¡» de apertura (el modelo los corrige al completar)."""
    q = "".join(c for c in unicodedata.normalize("NFD", q.lower()) if not unicodedata.combining(c))
    return " ".join(q.split()).lstrip("¿¡ ")


def focus_category(conn: sqlite3.Connection) -> str | None:
    """La categoría que más se sale de su media este mes; si ninguna se sale, la de más gasto."""
    as_of = periods.as_of_date(conn)
    if as_of is None:
        return None
    cats = [c for c in build_report(conn, periods.month_of(as_of)).categories if c.amount > 0]
    if not cats:
        return None
    over = [c for c in cats if (c.delta_avg or 0) > 0]
    best = max(over, key=lambda c: c.delta_avg) if over else max(cats, key=lambda c: c.amount)
    return best.category


def followups(conn: sqlite3.Connection, tools_used: list[str], asked: list[str], *, limit: int = 3) -> list[str]:
    """Hasta `limit` preguntas para seguir, sin repetir lo que ya se ha preguntado."""
    cat = focus_category(conn)
    seen = {_norm(q) for q in asked}
    out: list[str] = []

    def add(template: str) -> None:
        if "{cat}" in template and not cat:
            return
        q = _(template, cat=nombre_categoria(cat))
        if _norm(q) not in seen and len(out) < limit:
            seen.add(_norm(q))
            out.append(q)

    # la consulta más reciente manda; se va cogiendo una de cada para que haya variedad
    pools = [BY_TOOL[t] for t in dict.fromkeys(reversed(tools_used)) if t in BY_TOOL]
    for i in range(max((len(p) for p in pools), default=0)):
        for pool in pools:
            if i < len(pool):
                add(pool[i])
    for q in sugerencias():
        add(q)
    return out


# ---------- sugerencias inferidas por el modelo ligero ----------

MODEL_SYSTEM = (
    "Lees una conversación entre un usuario y su asistente de finanzas personales. Propón {n} mensajes breves "
    "(menos de 70 caracteres cada uno) que el usuario podría enviar ahora para continuarla: responder a lo que el "
    "asistente acaba de preguntar u ofrecer, o profundizar en lo último que se ha hablado. Escríbelos en {lengua}, "
    "con la voz del usuario, distintos entre sí y sin repetir lo que ya ha preguntado. "
    'Devuelve solo JSON: {{"sugerencias": ["...", "..."]}}'
)


def suggest_model(settings: LLMSettings) -> str | None:
    """None si no se ha elegido uno ligero: el principal es lento y caro para algo que se pide a cada pausa al escribir."""
    return settings.models.get("sugerencias") or None


def _transcript(turns: list[dict]) -> str:
    return "\n".join(("Usuario: " if m["role"] == "user" else "Asistente: ") + " ".join(re.sub(r"[{}]", "", m["content"]).split())[:700]
                     for m in turns[-6:])


def _ask_list(client: LLMClient, settings: LLMSettings, system: str, user: str, purpose: str) -> list:
    """Pide al modelo ligero una lista JSON de sugerencias. [] si falla o no devuelve una lista."""
    try:
        raw = client.chat(
            model=suggest_model(settings),
            messages=[{"role": "system", "content": system},
                      {"role": "user", "content": assert_safe_text(user, max_chars=6000)}],
            purpose=purpose, max_tokens=200,
        )
        data = json.loads(re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip()))
        items = data.get("sugerencias") if isinstance(data, dict) else data
    except (LLMError, AnonymizeError, ValueError):
        return []
    return items if isinstance(items, list) else []


COMPLETE_SYSTEM = (
    "Eres el autocompletado de un asistente de finanzas personales. El usuario ha empezado a escribir un mensaje "
    "y tú propones {n} formas de terminarlo. Reglas:\n"
    "1. Cada propuesta copia tal cual lo que ya ha escrito, palabra por palabra y en el mismo orden, y sigue a "
    "partir de ahí. No cambies, quites ni reordenes sus palabras, y no las sustituyas por sinónimos.\n"
    "2. Si lo escrito acaba a media palabra, termina esa palabra y continúa.\n"
    "3. No propongas otras preguntas distintas: solo finales para ESE comienzo. La conversación previa sirve "
    "para elegir finales que encajen, nada más.\n"
    "4. Son preguntas o peticiones del usuario al asistente, con su voz: nunca respuestas ni datos.\n"
    "5. Mensajes completos, breves (menos de 80 caracteres), en {lengua} y distintos entre sí.\n"
    "Ejemplo. Escrito: «compara oct». Respuesta: "
    '{{"sugerencias": ["compara octubre con septiembre", "compara octubre con el año pasado", '
    '"compara octubre y noviembre en ocio"]}}\n'
    "Ejemplo. Escrito: «que recibos». Respuesta: "
    '{{"sugerencias": ["que recibos han subido este año?", "que recibos pago cada mes?", '
    '"que recibos puedo recortar?"]}}\n'
    'Devuelve solo JSON: {{"sugerencias": ["...", "..."]}}'
)
MIN_TYPED = 4


def model_completions(client: LLMClient, settings: LLMSettings, turns: list[dict], typed: str, *,
                      limit: int = 4) -> list[str]:
    """Formas de terminar lo que el usuario está escribiendo. Solo las que empiezan por lo tecleado
    (sin mirar acentos ni «¿»: el modelo suele corregirlos)."""
    typed = " ".join(typed.split())
    if len(typed) < MIN_TYPED:
        return []
    try:
        check_question(typed)
    except ValueError:
        return []
    user = (_transcript(turns) + "\n\n" if turns else "") + "El usuario ha escrito hasta ahora: " + typed
    out: list[str] = []
    for s in _ask_list(client, settings, COMPLETE_SYSTEM.format(n=limit, lengua=para_un_modelo()), user, "chat_complete"):
        try:
            q = check_question(s) if isinstance(s, str) else ""
        except ValueError:
            continue
        if _norm(q).startswith(_norm(typed)) and _norm(q) != _norm(typed) and len(q) <= 120 and q not in out:
            out.append(q)
    return out[:limit]


def model_followups(client: LLMClient, settings: LLMSettings, turns: list[dict], *, limit: int = 3) -> list[str]:
    """Siguientes mensajes posibles, inferidos por el modelo ligero a partir de la conversación.

    `turns` son los mensajes ya guardados ({"role", "content"}). Devuelve [] si el modelo falla o no
    responde algo útil: quien llama se queda entonces con las sugerencias deterministas.
    """
    if not turns or turns[-1]["role"] != "assistant":
        return []
    items = _ask_list(client, settings, MODEL_SYSTEM.format(n=limit, lengua=para_un_modelo()), _transcript(turns), "chat_followups")
    seen = {_norm(m["content"]) for m in turns if m["role"] == "user"}
    out: list[str] = []
    for s in items:
        try:  # lo que se propone se podrá enviar tal cual: pasa la misma barrera que una pregunta
            q = check_question(s) if isinstance(s, str) else ""
        except ValueError:
            continue
        if q and len(q) <= 120 and _norm(q) not in seen and len(out) < limit:
            seen.add(_norm(q))
            out.append(q)
    return out
