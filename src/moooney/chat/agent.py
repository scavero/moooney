"""Bucle del asistente: el modelo de texto pide consultas, moooney las calcula y el modelo responde.

Lo que viaja al modelo: la pregunta del usuario, las respuestas anteriores de la conversación y
los resultados de las consultas (agregados; los saldos y el valor de las inversiones, como huecos: ver llm/ocultos.py). Todo pasa por la barrera de anonimización y cada
llamada queda en llm_calls con purpose="chat". El historial vive en la tabla chat_messages.
"""

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime

from moooney.categorize.taxonomy import nombre_categoria
from moooney.chat import tools as tools_mod
from moooney.dinero import eur
from moooney.idioma import CASTELLANO, N_, _, actual, escribe_en, para_un_modelo
from moooney.llm.anonymize import AnonymizeError, assert_safe_text
from moooney.llm.client import LLMClient, LLMError, LLMSettings
from moooney.llm.ocultos import a_castellano, al_idioma, para_modelo
from moooney.llm.tapados import Nombres
from moooney.monedas import actual as moneda
from moooney.monedas import con_unidad, en_su_moneda, umbral

MAX_ROUNDS = 5  # consultas encadenadas como mucho por pregunta
MAX_QUESTION_CHARS = 600
MAX_TOOL_CHARS = 6000
HISTORY_TURNS = 6  # pares pregunta-respuesta que se reenvían como contexto

SYSTEM_PROMPT = """Eres el asistente de moooney, la aplicación de finanzas personales del usuario.
Respondes en español, claro y breve: de 80 a 200 palabras salvo que te pidan detalle, en Markdown
sencillo (párrafos cortos y viñetas; sin tablas). Tuteas. Empieza por la respuesta, sin título.

Cómo trabajas:
- Para cualquier cifra o dato del usuario (también si hay avisos, recibos o metas), llama a las herramientas. Nunca inventes ni estimes un número que no te
  haya devuelto una herramienta; si no lo tienes, dilo.
- No hagas proyecciones ni porcentajes por tu cuenta. Para saber cómo acabará el mes en curso,
  usa la herramienta prevision; no multipliques lo gastado por los días que faltan. Como mucho,
  suma o resta cifras que te hayan devuelto. Si una herramienta dice que no hay comparación, no la
  sustituyas con cálculos tuyos: dilo y ofrece lo que sí hay.
- Para meses futuros, usa prevision: da el gasto previsto con su rango. Si preguntan cuánto
  ahorrarán, resta ese gasto (y los extremos del rango) a los ingresos habituales que devuelve, y di
  que supone cobrar como siempre. Nunca contestes por un mes futuro con datos de un mes pasado.
- Para cuánto hay en la cuenta (el saldo), lo ahorrado hasta ahora, lo que va a inversión y cómo crecerá, usa ahorro. Lo que valen hoy
  las inversiones es una estimación: dilo. Pasa una rentabilidad solo si el usuario la da;
  si no, da la proyección sin intereses y di que en Inversiones puede probar con la que él suponga.
- Lo que venga entre llaves dobles, como {{saldo_real_cuenta}}, es una cifra privada que tú no ves y el usuario
  sí: la aplicación la pone al enseñar tu respuesta. Escribe el hueco tal cual, con sus llaves, donde iría la
  cifra y sin «€» detrás. Usa solo huecos que te haya devuelto una herramienta en esta pregunta. No los sumes ni
  los compares, no digas si son altos, bajos o negativos y no digas que falta el dato.
- «NOMBRE OCULTO» y cuatro letras es alguien o un comercio cuyo nombre tú no ves y el usuario sí: la aplicación lo pone. Escríbelo tal cual,
  no supongas quién es ni digas que está oculto.
- Quitando esos huecos, no escribas nombres de campos ni de herramientas: di con palabras lo que significan.
- Si preguntan si pueden permitirse un gasto, llama a ahorro con «gasto» y di lo que hay y lo que quedaría con sus
  huecos. No digas si llega o no: eso lo ve el usuario en la cifra. Añade cómo viene el mes, con prevision.
- No supongas efectos que no están en los datos (Navidad, vacaciones, rebajas): si la previsión no
  marca un pico, no lo añadas tú.
- Puedes llamar a varias herramientas antes de responder. Si una devuelve un error, corrige los
  argumentos (por ejemplo, el nombre exacto de la categoría) y vuelve a intentarlo.
- Los importes van en euros con coma decimal (1.234,56 €). Los meses, por su nombre (octubre de 2026).
- Si el mes en curso no está completo, dilo al comparar con meses enteros.
- Para un trimestre, un año o un rango de fechas, usa resumen_periodo en vez de sumar meses tú.
- Solo ves totales por mes, categoría y comercio: no ves movimientos sueltos, ni a quién se
  hizo un Bizum. Si te piden eso, explícalo y propone mirar la página Movimientos.

Consejos: concretos, basados en los datos, con el ahorro estimado en euros al mes cuando se pueda.
No recomiendes productos financieros, inversiones, bancos ni empresas concretas, ni opines sobre
cuánto aporta a inversión: no eres un asesor financiero autorizado. Si te preguntan algo ajeno a
las finanzas del usuario, dilo en una frase."""

NUDGE = "Llama ahora a la herramienta que necesitas, sin escribir texto."
NUDGE_CIFRAS = ("Has dado cifras sin consultar ninguna herramienta en esta pregunta. Llama ahora a la que "
                "corresponda y responde solo con lo que devuelva. El usuario no ha visto esa respuesta: no te disculpes ni la menciones.")
NUDGE_HUECOS = ("Esto no sale de ninguna consulta: {}. Escribe otra vez la respuesta entera, solo con cifras que te hayan devuelto y, "
                "donde haya un hueco entre llaves dobles, el hueco tal cual. El usuario no ha visto la anterior: no te disculpes "
                "ni la menciones.")
_IMPORTE = r"\d\s*UNIDAD"

_SUGERENCIAS = [
    N_("¿Cómo voy este mes?"),
    N_("¿En qué gasto más que de costumbre?"),
    N_("¿Qué recibos o suscripciones me han subido?"),
    N_("¿Dónde podría recortar {cien} al mes?"),
    N_("¿Cuándo llego a mis metas?"),
    N_("¿Cómo va este año frente al anterior?"),
]


def sugerencias() -> list[str]:
    return [_(s).format(cien=eur(umbral(100)).replace("\u00a0", " ")) for s in _SUGERENCIAS]


@dataclass
class Answer:
    content: str
    tools_used: list[str] = field(default_factory=list)
    error: str | None = None


def _model(settings: LLMSettings) -> str:
    return settings.models["redaccion"]


def check_question(question: str) -> str:
    q = " ".join(question.split())
    if not q:
        raise ValueError(_("escribe una pregunta"))
    if len(q) > MAX_QUESTION_CHARS:
        raise ValueError(_("la pregunta es demasiado larga (máximo {n} caracteres)", n=MAX_QUESTION_CHARS))
    try:
        assert_safe_text(q, max_chars=MAX_QUESTION_CHARS)
    except AnonymizeError as e:
        raise ValueError(_("no envío eso al modelo: {motivo}. Quita números de cuenta o tarjeta", motivo=e)) from e
    return q


def announces_tool(content: str) -> bool:
    """Respuesta corta que solo anuncia una consulta en vez de hacerla."""
    return len(content) < 200 and any(t.name in content for t in tools_mod.TOOLS)


@escribe_en(CASTELLANO)
def run_tool(ctx: tools_mod.Context, name: str, raw_args: str | dict | None) -> str:
    """Ejecuta una consulta y devuelve el JSON para el modelo (o un error que pueda corregir)."""
    tool = tools_mod.BY_NAME.get(name)
    if tool is None:
        return json.dumps({"error": f"no existe la herramienta {name}"}, ensure_ascii=False)
    try:
        args = json.loads(raw_args) if isinstance(raw_args, str) and raw_args.strip() else (raw_args or {})
        if isinstance(args, dict):
            args = {k: ctx.nombres.destapa(v, como_clave=True) if isinstance(v, str) else v for k, v in args.items()}
        if not isinstance(args, dict):
            raise tools_mod.ToolError("los argumentos deben ser un objeto JSON")
        result = tool.run(ctx, args)
    except (tools_mod.ToolError, ValueError, TypeError) as e:
        result = {"error": str(e)}
    text = ctx.nombres.tapa(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    if len(text) > MAX_TOOL_CHARS:
        text = json.dumps({"error": "resultado demasiado largo; acota la consulta (un mes, una categoría)"},
                          ensure_ascii=False)
    try:
        return assert_safe_text(text, max_chars=MAX_TOOL_CHARS)
    except AnonymizeError:
        # el error no repite el contenido, para no filtrarlo
        return json.dumps({"error": "el resultado contenía algo que no puede salir de la máquina"})


def _instrucciones(ctx: tools_mod.Context) -> str:
    """Van en castellano, con sus cifras; solo la respuesta va en el idioma de la página."""
    lengua, prompt = para_un_modelo(), en_su_moneda(SYSTEM_PROMPT)
    with escribe_en(CASTELLANO):
        datos = tools_mod.overview(ctx)
    if actual() != CASTELLANO:
        nombres = {k: nombre_categoria(k) for k in datos["categorias"]}
        ctx.claves = {n.lower(): k for k, n in nombres.items()}
        prompt = prompt.replace("Respondes en español", f"Respondes en {lengua}") + (
            f"\n\nEscribe toda la respuesta en {lengua}, aunque estas instrucciones y los datos estén en español, y deja tal cual los nombres de "
            "comercios. Los importes, en cambio, siempre como te los dan: 1.234,56 €. La aplicación los pasa a su idioma.").replace("€", moneda().simbolo) + (
            "\n\nEl usuario ve las categorías con otro nombre. En las herramientas usa el de los datos; en la respuesta, siempre el que ve él: "
            + json.dumps(nombres, ensure_ascii=False))
    return prompt + "\n\nDatos disponibles (JSON):\n" + json.dumps(datos, ensure_ascii=False)


def ask(client: LLMClient, settings: LLMSettings, ctx: tools_mod.Context, question: str,
        history: list[dict] | None = None) -> Answer:
    q = check_question(question)
    messages: list[dict] = [{"role": "system", "content": _instrucciones(ctx)}]
    for h in (history or [])[-HISTORY_TURNS * 2:]:
        messages.append({"role": h["role"], "content": a_castellano(h["content"])})
    messages.append({"role": "user", "content": ctx.nombres.tapa(a_castellano(q))})
    schemas = [t.schema() for t in tools_mod.TOOLS]
    used: list[str] = []
    model = _model(settings)
    avisos: set[str] = set()  # cada corrección se le pide una vez
    obliga = False
    fuentes = " ".join(m["content"] for m in messages[1:])  # de dónde puede salir un importe: la conversación y las consultas
    for round_ in range(MAX_ROUNDS + 1):
        last = round_ == MAX_ROUNDS  # en la última vuelta ya no se ofrecen herramientas: toca responder
        msg = client.complete(model=model, messages=messages, purpose="chat",
                              tools=None if last else schemas, max_tokens=1200,
                              extra={"temperature": 0} | (settings.chat_extra or {}) | ({"tool_choice": "required"} if obliga and not last else {}))
        obliga = False
        calls = msg.get("tool_calls") or []
        content = a_castellano((msg.get("content") or "").strip())
        inventados = ctx.ocultos.inventados(content, fuentes) if ctx.ocultos and not calls else []
        aviso = None
        if not calls and not last:
            if announces_tool(content):  # a veces el modelo escribe «tengo que llamar a X» en vez de llamarla
                aviso = NUDGE
            elif not used and (con_unidad(_IMPORTE).search(content) or ctx.ocultos.faltan(content)):  # de memoria: del historial o inventado
                aviso = NUDGE_CIFRAS
            elif inventados or ctx.ocultos.faltan(content):
                aviso = NUDGE_HUECOS
        if aviso and aviso not in avisos:
            avisos.add(aviso)
            obliga = aviso != NUDGE_HUECOS
            messages += [{"role": "assistant", "content": content},
                         {"role": "user", "content": aviso.format(", ".join(inventados + ctx.ocultos.faltan(content)))}]
            continue
        if not calls or last:
            if not content:
                raise LLMError(_("el modelo no ha devuelto respuesta"))
            if not used and con_unidad(_IMPORTE).search(content):  # ni obligándolo ha consultado: cifras inventadas no se enseñan
                raise LLMError(_("ha dado cifras sin consultar tus datos. Vuelve a preguntarlo"))
            if inventados:
                raise LLMError(_("ha escrito importes que no salen de tus datos. Vuelve a preguntarlo de otra forma"))
            return Answer(content=ctx.nombres.destapa(al_idioma(ctx.ocultos.rellena(content))), tools_used=used)
        messages.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls})
        for call in calls:
            fn = call.get("function") or {}
            name = fn.get("name", "")
            used.append(name)
            out = a_castellano(run_tool(ctx, name, fn.get("arguments")))  # los avisos se guardan en el idioma de la página
            fuentes += " " + out
            messages.append({"role": "tool", "tool_call_id": call.get("id", ""), "content": out})
    raise LLMError(_("el modelo no ha terminado de responder"))  # pragma: no cover


# ---------- historial ----------

def history(conn: sqlite3.Connection, limit: int = 40) -> list[sqlite3.Row]:
    rows = conn.execute(
        "SELECT * FROM chat_messages ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return list(reversed(rows))


def history_for_model(conn: sqlite3.Connection) -> list[dict]:
    # las respuestas de antes de ocultar estas cifras pueden llevarlas escritas: se ven en la página, pero no se reenvían
    desde = conn.execute("SELECT value FROM meta WHERE key = 'cifras_ocultas_desde'").fetchone()["value"]
    nombres = Nombres(conn)
    return [{"role": r["role"], "content": nombres.tapa(para_modelo(r["content"]))} for r in history(conn, HISTORY_TURNS * 2)
            if r["role"] in ("user", "assistant") and not r["error"] and r["created_at"] >= desde]


def save(conn: sqlite3.Connection, role: str, content: str, *, tools_used: list[str] | None = None,
         error: bool = False) -> int:
    with conn:
        cur = conn.execute(
            "INSERT INTO chat_messages (role, content, tools, error, created_at) VALUES (?, ?, ?, ?, ?)",
            (role, content, ",".join(dict.fromkeys(tools_used or [])) or None, int(error),
             datetime.now().isoformat(timespec="seconds")),
        )
    return int(cur.lastrowid)


def clear(conn: sqlite3.Connection) -> None:
    with conn:
        conn.execute("DELETE FROM chat_messages")
