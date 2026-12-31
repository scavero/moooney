"""Cliente HTTP del servidor de modelos (API de OpenAI): reintentos con backoff, modo offline y registro.

Toda llamada a un modelo pasa por aquí. Cada intento de chat/embedding queda
registrado en la tabla llm_calls (model, purpose, tokens, payload_hash).
El modo offline (MOOONEY_OFFLINE=1) bloquea cualquier petición de red.
"""

import hashlib
import ipaddress
import json
import logging
import os
import re
import threading
import time
import unicodedata
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx
import yaml
from pydantic import BaseModel

from moooney.config import config_dir
from moooney.db import repo
from moooney.idioma import N_, _

OFFLINE_ENV = "MOOONEY_OFFLINE"
_RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}
_registro = logging.getLogger(__name__)
_OFFLINE = N_("el modo offline está activado y no se llama a ningún modelo. Se quita en Ajustes")
_ILEGIBLE = N_("el modelo ha respondido algo que no se entiende. Vuelve a intentarlo")


BASE_URL_ENV = "LITELLM_BASE_URL"
# El modelo de cada papel, si se ha elegido en Ajustes. NINGUNO: se dejó vacío a propósito, aunque llm.yaml ponga uno.
MODEL_ENV = {"redaccion": "MOOONEY_LLM_MODEL", "embeddings": "MOOONEY_LLM_EMBEDDINGS",
             "sugerencias": "MOOONEY_LLM_FAST", "clef": "MOOONEY_LLM_CLEF"}
NINGUNO = "-"


class LLMError(RuntimeError):
    """Fallo al hablar con el servidor de modelos (red, HTTP o respuesta malformada). El texto sale en pantalla: dice
    qué pasa y qué hacer, marcado con N_ y traducido al enseñarlo; el detalle técnico va al registro."""

    seguidos = 8  # cuántos seguidos hacen falta para dejar una tanda. De una respuesta mala suelta se sigue; de un servidor caído, no


class Parado(LLMError):
    """No se ha preguntado: ese modelo ya ha fallado varias veces seguidas (`LLMClient.racha`)."""


def _fallo(texto: str, detalle: object, *, seguidos: int = LLMError.seguidos) -> LLMError:
    _registro.warning("%s [%s]", texto, re.sub(r"Bearer [^'\"]+", "Bearer …", str(detalle)))  # httpx puede citar la cabecera
    error = LLMError(texto)
    error.seguidos = seguidos
    return error


def _llano(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", texto.casefold()) if not unicodedata.combining(c))


def _motivo(resp: httpx.Response, payload: dict, clave: str) -> str:
    """Lo que dice el servidor al rechazar, para el registro. Puede repetir la petición: se tacha toda palabra que se parezca a algo enviado
    o a la clave, y todo número que no sea un tamaño («4096 tokens», «5 GiB»)."""
    try:
        dice = resp.json()
        dice = dice.get("error", dice)
        dice = dice if isinstance(dice, str) else dice.get("message") or dice.get("detail")
    except (ValueError, AttributeError):
        return ""
    if not isinstance(dice, str):
        return ""
    datos = [payload.get("input"), *({k: v for k, v in m.items() if k != "role"} for m in payload.get("messages", []))]
    enviado = _llano(json.dumps(datos, ensure_ascii=False) + " " + clave)
    palabras = set(re.findall(r"[^\W_]+", enviado))
    largas = [p for p in palabras if len(p) > 3]
    del_formato = set(re.findall(r"[^\W_]+", " ".join(payload)))  # model, max, tokens, response, format…

    def tacha(m: re.Match) -> str:
        p = _llano(m["palabra"])
        if p in del_formato:
            return m[0]
        numero = any(c.isdigit() for c in p) and not m["unidad"]
        repetida = p in palabras or len(p) > 3 and (p in enviado or any(w in p for w in largas))
        return "…" + (m["unidad"] or "") if numero or repetida or len(p) > 24 else m[0]

    dice = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m[1], 16)), dice[:2000])
    dice = re.sub(r"(?P<palabra>[^\W_]+)(?P<unidad>\s*(?:tokens?|[GM]i?B)\b)?", tacha, dice)
    return re.sub(r"…[…\W_]*…", "…", re.sub(r"\s+", " ", dice))[:200]


def es_ollama(url: str) -> bool:
    """shortcut: por su puerto de siempre; en otro, `chat_extra` de config/llm.yaml hace lo mismo."""
    return ":11434" in url


def es_local(url: str) -> bool:
    """¿El servidor está en este mismo equipo? También visto desde Docker."""
    nombre = urlsplit(url).hostname or ""
    try:
        return ipaddress.ip_address(nombre).is_loopback
    except ValueError:
        return nombre in ("localhost", "host.docker.internal") or nombre.endswith(".localhost")


def _adapta(payload: dict, error: str) -> dict | None:
    """La misma petición como la entiende un servidor que rechaza un parámetro, o None si no es por eso. Cada cambio quita
    lo que lo provoca, así que no se repite."""
    if "max_tokens" in payload and "max_completion_tokens" in error:
        return {k: v for k, v in payload.items() if k != "max_tokens"} | {"max_completion_tokens": payload["max_tokens"]}
    for k in ("max_tokens", "max_completion_tokens"):  # el tope no cabe en lo que lee el modelo, o no lo admite
        if k in payload and (k in error or "context length" in error):
            return {c: v for c, v in payload.items() if c != k}
    if "response_format" in payload and "response_format" in error:
        return {k: v for k, v in payload.items() if k != "response_format"}
    for k in ("temperature", "reasoning_effort"):
        if k in payload and k in error:
            return {c: v for c, v in payload.items() if c != k}
    return None


ESPERA_LOCAL = 300.0  # cargar el modelo en memoria y responder; si se cuelga antes, Ollama abandona la carga y vuelve a empezar
# Hasta la 2.8.0 llm.yaml traía escritas estas cuatro líneas: en una copia que las tenga todas, los 30 s y las 8 a la vez no los eligió nadie
_DE_ANTES = {"timeout_s": 30, "max_retries": 3, "backoff_s": 1.0, "max_concurrency": 8}


class LLMSettings(BaseModel):
    base_url: str = ""
    api_key_env: str = "LITELLM_API_KEY"
    models: dict[str, str] = {}
    timeout_s: float | None = None  # None: según dónde esté el servidor (`espera`)
    max_retries: int = 3
    backoff_s: float = 1.0
    max_concurrency: int | None = None  # None: según dónde esté el servidor (`a_la_vez`)
    chat_extra: dict = {}  # parámetros extra para el modelo de redacción (ver config/llm.yaml)

    @property
    def listo(self) -> bool:
        return bool(self.base_url and self.models.get("redaccion"))

    @property
    def espera(self) -> float:
        """Segundos que se espera una respuesta."""
        if self.timeout_s is not None:
            return self.timeout_s
        return ESPERA_LOCAL if es_local(self.base_url) else 30.0

    @property
    def a_la_vez(self) -> int:
        """Peticiones a la vez. En casa, de una en una: las que esperan su turno en el servidor caducarían."""
        if self.max_concurrency is not None:
            return self.max_concurrency
        return 1 if es_local(self.base_url) else 8


def load_llm_settings(path: Path | None = None) -> LLMSettings:
    if path is None:
        path = config_dir() / "llm.yaml"
    if not path.exists():
        raise FileNotFoundError(_("no se encuentra la configuracion LLM: {fichero}", fichero=path))
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if data.keys() >= _DE_ANTES.keys():
        data = {k: v for k, v in data.items() if k not in ("timeout_s", "max_concurrency") or v != _DE_ANTES[k]}
    # lo elegido en Ajustes (data/.env) o en el entorno manda sobre el YAML
    if url := os.environ.get(BASE_URL_ENV):
        data["base_url"] = "" if url == NINGUNO else url
    elegidos = {papel: os.environ[env] for papel, env in MODEL_ENV.items() if os.environ.get(env)}
    data["models"] = (data.get("models") or {}) | {p: "" if m == NINGUNO else m for p, m in elegidos.items()}
    return LLMSettings.model_validate(data)


def offline_enabled() -> bool:
    """Puesto a lo que sea menos a «no»: con «true» no cortaba nada, y sin avisar."""
    return os.environ.get(OFFLINE_ENV, "").strip().lower() not in ("", "0", "false", "no", "off")


class CallRecorder:
    """Registra llamadas en llm_calls.

    Los hilos que hacen la peticion solo encolan el asiento; la escritura a la
    base de datos ocurre en ``flush()``, que debe llamarse desde el hilo
    principal. Una conexion sqlite no admite transacciones concurrentes entre
    hilos, y asi evitamos mezclar al grabador con las escrituras de la
    propagacion.
    """

    def __init__(self, conn) -> None:  # sqlite3.Connection
        self._conn = conn
        self._lock = threading.Lock()
        self._pending: list[dict] = []

    def record(
        self,
        *,
        model: str,
        purpose: str,
        payload_hash: str | None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
    ) -> None:
        ts = datetime.now().isoformat(timespec="seconds")
        with self._lock:
            self._pending.append(
                {
                    "ts": ts,
                    "model": model,
                    "purpose": purpose,
                    "payload_hash": payload_hash,
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                }
            )

    def flush(self) -> int:
        """Vuelca lo encolado (hilo principal) y devuelve el numero de asientos."""
        with self._lock:
            pendings, self._pending = self._pending, []
        for item in pendings:
            repo.insert_llm_call(self._conn, **item)
        if pendings:
            self._conn.commit()
        return len(pendings)


class LLMClient:
    def __init__(
        self,
        settings: LLMSettings,
        *,
        recorder: CallRecorder | None = None,
        transport: httpx.BaseTransport | None = None,
        sleeper: Callable[[float], None] = time.sleep,
        clave: str | None = None,
    ) -> None:
        """`clave`: la que se prueba sin guardar ('' es ninguna). Si no se da, la guardada."""
        self.settings = settings
        self._clave = clave
        self.recorder = recorder
        self._transport = transport
        self._sleeper = sleeper
        self._client: httpx.Client | None = None
        self._http_lock = threading.Lock()
        self._racha: dict[str, int] = {}
        self.parado: dict[str, str] = {}  # {modelo: por qué se ha dejado de preguntarle}
        self.ultimo_fallo = ""  # de una tanda

    def __enter__(self) -> "LLMClient":
        return self

    def __exit__(self, *args) -> None:
        self.close()

    def close(self) -> None:
        with self._http_lock:
            if self._client is not None:
                self._client.close()
                self._client = None

    def _base(self, model: str, messages: list[dict]) -> dict:
        # Ollama hace pensar a todo modelo que sepa, si no se le dice: tarda y puede gastar ahí el límite de texto. `extra` manda.
        return {"model": model, "messages": messages} | ({"reasoning_effort": "none"} if es_ollama(self.settings.base_url) else {})

    # ---- API pública ----

    @contextmanager
    def racha(self, model: str) -> Iterator[None]:
        """Envuelve cada pregunta de una tanda, con la lectura de su respuesta. Con varios fallos seguidos se deja de llamar a ese modelo
        y las que quedan fallan al momento: `parado` guarda el motivo. Vale para lo que dure el cliente, así que la tanda siguiente empieza de cero."""
        if motivo := self.parado.get(model):
            raise Parado(motivo)
        try:
            yield
        except LLMError as e:
            with self._http_lock:
                self.ultimo_fallo = str(e)
                self._racha[model] = self._racha.get(model, 0) + 1
                if self._racha[model] >= e.seguidos:
                    self.parado.setdefault(model, str(e))
            raise
        with self._http_lock:
            self._racha[model] = 0

    def chat(
        self,
        *,
        model: str,
        messages: list[dict],
        purpose: str,
        response_format: dict | None = None,
        max_tokens: int | None = None,
        extra: dict | None = None,
    ) -> str:
        """Chat completion. Devuelve el content del primer choice."""
        payload = self._base(model, messages)
        if response_format is not None:
            payload["response_format"] = response_format
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        if extra:
            payload.update(extra)
        data = self._post("/chat/completions", payload, model=model, purpose=purpose)
        try:
            choice = data["choices"][0]
            content = choice["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise _fallo(_ILEGIBLE, "sin choices[0].message.content") from exc
        if isinstance(content, list):  # partes de contenido estilo OpenAI
            content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
        # con todo el JSON escrito no importa: hay modelos que siguen soltando espacios hasta el tope
        if choice.get("finish_reason") == "length" and not str(content or "").rstrip(" \n\t`").endswith(("}", "]")):
            raise _fallo(N_("el modelo gasta todo el texto que se le deja sin terminar de responder. Les pasa a los que razonan antes: prueba otro en Ajustes"),
                         f"finish_reason=length, max_tokens={max_tokens}", seguidos=3)
        if not isinstance(content, str) or not content.strip():
            raise _fallo(N_("el modelo ha dejado la respuesta en blanco. Vuelve a intentarlo"),
                         f"content vacío, finish_reason={choice.get('finish_reason')}")
        return content

    def complete(
        self,
        *,
        model: str,
        messages: list[dict],
        purpose: str,
        tools: list[dict] | None = None,
        max_tokens: int | None = None,
        extra: dict | None = None,
    ) -> dict:
        """Chat completion con herramientas. Devuelve el message entero (content y tool_calls)."""
        payload = self._base(model, messages)
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        if extra:
            payload.update(extra)
        data = self._post("/chat/completions", payload, model=model, purpose=purpose)
        try:
            message = data["choices"][0]["message"]
        except (KeyError, IndexError, TypeError) as exc:
            raise _fallo(_ILEGIBLE, "sin choices[0].message") from exc
        if not isinstance(message, dict):
            raise _fallo(_ILEGIBLE, "message no es un objeto")
        return message

    def embed(self, *, model: str, texts: list[str], purpose: str) -> list[list[float]]:
        data = self._post("/embeddings", {"model": model, "input": texts}, model=model, purpose=purpose)
        try:
            items = sorted(data["data"], key=lambda d: d.get("index", 0))
            return [item["embedding"] for item in items]
        except (KeyError, TypeError) as exc:
            raise _fallo(_ILEGIBLE, "embeddings sin data[].embedding") from exc

    def usa_herramientas(self, model: str) -> bool:
        """¿Pide una consulta cuando la necesita? Pregunta no funciona sin eso. Se prueba con una inventada, sin ningún dato."""
        msg = self.complete(model=model, purpose="connection_test", max_tokens=300, extra={"temperature": 0},
                            messages=[{"role": "user", "content": "¿Qué hora es? Usa la herramienta."}],
                            tools=[{"type": "function", "function": {"name": "hora", "description": "Devuelve la hora actual.",
                                                                     "parameters": {"type": "object", "properties": {}}}}])
        return any((c.get("function") or {}).get("name") == "hora" for c in msg.get("tool_calls") or [])

    def contexto(self, model: str) -> int | None:
        """Cuánto texto a la vez le ha dejado Ollama al modelo que tiene cargado. None si no es Ollama o no lo dice."""
        if not es_ollama(self.settings.base_url):
            return None
        try:
            cargados = self._http().get(urljoin(self.settings.base_url, "/api/ps"), headers=self._auth()).json()["models"]
            return next((int(m["context_length"]) for m in cargados if m["name"].removesuffix(":latest") == model.removesuffix(":latest")), None)
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
            return None

    def list_models(self) -> list[str]:
        """Identificadores de modelo que el servidor ofrece a esta clave. Sirve de prueba de conexión."""
        if offline_enabled():
            raise LLMError(_OFFLINE)
        try:
            resp = self._http().get("/models", headers=self._auth())
        except httpx.HTTPError as exc:
            raise _fallo(N_("no se llega al servidor. Revisa la dirección y la conexión"), repr(exc)) from exc
        if self.recorder is not None:  # también la prueba de conexión queda registrada (sin datos)
            self.recorder.record(model="-", purpose="connection_test", payload_hash=None)
        if resp.status_code in (401, 403):
            raise _fallo(N_("el servidor no acepta la clave. Revísala"), f"HTTP {resp.status_code}")
        if resp.status_code == 404:
            raise _fallo(N_("en esa dirección no está la lista de modelos. Suele faltar /v1 al final"), "HTTP 404")
        if resp.status_code >= 400:
            raise _fallo(N_("el servidor responde con un error. Vuelve a intentarlo en un rato"), f"HTTP {resp.status_code}")
        try:
            return [str(m["id"]) for m in resp.json().get("data", [])]
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise _fallo(N_("el servidor responde, pero no como uno de modelos. Revisa la dirección"), repr(exc)) from exc

    # ---- interno ----

    def _http(self) -> httpx.Client:
        if not self.settings.base_url:
            raise LLMError(N_("no hay servidor de modelos. Ponlo en Ajustes"))
        with self._http_lock:
            if self._client is None:
                self._client = httpx.Client(
                    base_url=self.settings.base_url,
                    timeout=self.settings.espera,
                    transport=self._transport,
                )
            return self._client

    def _auth(self) -> dict[str, str]:
        """Sin clave no se manda cabecera: un servidor en casa (Ollama, vLLM) no la pide."""
        key = os.environ.get(self.settings.api_key_env) if self._clave is None else self._clave
        return {"Authorization": f"Bearer {key}"} if key else {}

    def _post(self, path: str, payload: dict, *, model: str, purpose: str) -> dict:
        if offline_enabled():
            raise LLMError(_OFFLINE)
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        ph = hashlib.sha256(body).hexdigest()
        headers = {**self._auth(), "Content-Type": "application/json; charset=utf-8"}
        last_error: Exception | None = None
        dice = ""
        for attempt in range(self.settings.max_retries + 1):
            try:
                resp = self._http().post(path, content=body, headers=headers)
                resp.raise_for_status()
                try:
                    data = resp.json()
                except ValueError as exc:
                    self._record(model, purpose, ph, None)
                    raise _fallo(_ILEGIBLE, f"{path}: no es JSON") from exc
                self._record(model, purpose, ph, data)
                return data
            except httpx.HTTPStatusError as exc:
                status, dice = exc.response.status_code, _motivo(exc.response, payload, headers.get("Authorization", ""))
                if status == 400 and (otro := _adapta(payload, exc.response.text)) is not None:
                    return self._post(path, otro, model=model, purpose=purpose)
                if status not in _RETRYABLE_STATUS:
                    self._record(model, purpose, ph, None)
                    sin_clave = status in (401, 403)
                    texto = (N_("el servidor no acepta la clave. Revísala en Ajustes") if sin_clave
                             else N_("el servidor de modelos rechaza la petición. Prueba la conexión en Ajustes"))
                    raise _fallo(texto, f"{path}: HTTP {status}. {dice}", seguidos=1 if sin_clave else 3) from exc
                last_error = exc
            except httpx.TransportError as exc:  # incluye timeouts
                last_error = exc
                if isinstance(exc, httpx.ReadTimeout) and es_local(self.settings.base_url):
                    break  # ya se ha esperado lo que tarda en cargar: repetir es volver a empezar
            if attempt < self.settings.max_retries:
                self._sleeper(self.settings.backoff_s * (2**attempt))
        self._record(model, purpose, ph, None)
        agotado = isinstance(last_error, httpx.ReadTimeout) and es_local(self.settings.base_url)  # ya han sido minutos
        if isinstance(last_error, httpx.HTTPStatusError):
            texto = N_("el servidor de modelos no puede atender ahora. Vuelve a intentarlo en un rato")
        elif agotado:
            texto = N_("el modelo no ha respondido a tiempo. Puede que no quepa en la memoria de tu gráfica: prueba uno más pequeño en Ajustes")
        elif isinstance(last_error, httpx.ReadTimeout):
            texto = N_("el modelo tarda demasiado en responder. Vuelve a intentarlo en un rato")
        else:
            texto = N_("no se llega al servidor de modelos. Revisa la conexión en Ajustes")
        raise _fallo(texto, f"{path}, tras {attempt + 1} intentos: {last_error!r}. {dice}", seguidos=1 if agotado else 3)

    def _record(self, model: str, purpose: str, ph: str, data: dict | None) -> None:
        if self.recorder is None:
            return
        usage = (data or {}).get("usage") or {}
        self.recorder.record(
            model=model,
            purpose=purpose,
            payload_hash=ph,
            input_tokens=usage.get("prompt_tokens"),
            output_tokens=usage.get("completion_tokens"),
        )
