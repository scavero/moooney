"""Un servidor de modelos de mentira en 127.0.0.1 que se porta como uno en casa: atiende de una en una, tarda en cargar cada modelo y,
si el cliente cuelga mientras carga, abandona y la siguiente petición empieza de cero."""

import json
import select
import threading
import time
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class ServidorFalso:
    def __init__(self, *, carga: float = 0, por_respuesta: float = 0, razona: bool = False, tokens_s: float = 63, rechaza=None):
        """`razona`: no acaba hasta gastar `max_tokens`. `rechaza(cuerpo, cabeceras)`: (código, JSON) o None si se atiende."""
        self.carga, self.por_respuesta, self.razona, self.tokens_s, self.rechaza = carga, por_respuesta, razona, tokens_s, rechaza
        self.peticiones: list[dict] = []
        self.fin = Counter()  # cómo acabó cada una
        self.a_la_vez = self.maximo = 0
        self.cargado: str | None = None
        self._turno, self._cuenta = threading.Lock(), threading.Lock()

    def __enter__(self) -> "ServidorFalso":
        falso = self

        class Manejador(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def do_GET(self) -> None:
                self._responde(200, {"data": [{"id": "chat"}, {"id": "parecidos"}, {"id": "decide"}]})

            def do_POST(self) -> None:
                cuerpo = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                with falso._cuenta:
                    falso.peticiones.append(cuerpo)
                    falso.a_la_vez += 1
                    falso.maximo = max(falso.maximo, falso.a_la_vez)
                codigo, datos = falso._atiende(self, cuerpo)
                with falso._cuenta:  # antes de responder: el cliente puede volver a preguntar en cuanto lea la respuesta
                    falso.a_la_vez -= 1
                    falso.fin["cortada" if codigo is None else codigo] += 1
                if codigo is not None:
                    self._responde(codigo, datos)

            def _responde(self, codigo: int, datos: dict) -> None:
                b = json.dumps(datos).encode()
                self.send_response(codigo)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

        self._http = ThreadingHTTPServer(("127.0.0.1", 0), Manejador)
        self._http.daemon_threads = True
        threading.Thread(target=self._http.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.url = f"http://127.0.0.1:{self._http.server_port}/v1"
        return self

    def __exit__(self, *args) -> None:
        self._http.shutdown()
        self._http.server_close()

    def _atiende(self, h, cuerpo: dict) -> tuple[int | None, dict]:
        def colgado() -> bool:
            return bool(select.select([h.connection], [], [], 0)[0])  # con la petición ya leída, solo puede ser que ha cerrado

        def pasa(segundos: float) -> bool:
            fin = time.monotonic() + segundos
            while (queda := fin - time.monotonic()) > 0:
                if colgado():
                    return False
                time.sleep(min(queda, 0.02))
            return True

        if self.rechaza and (no := self.rechaza(cuerpo, h.headers)):
            return no
        while not self._turno.acquire(timeout=0.02):
            if colgado():
                return None, {}
        try:
            if cuerpo["model"] != self.cargado:
                if not pasa(self.carga):
                    return None, {}
                self.cargado = cuerpo["model"]
            if "input" in cuerpo:
                return 200, {"data": [{"index": i, "embedding": [float(i == j) for j in range(64)]} for i in range(len(cuerpo["input"]))]}
            tope = cuerpo.get("max_tokens")
            if self.razona:
                return (200, _respuesta("", "length")) if pasa(tope / self.tokens_s if tope else 1e9) else (None, {})
            if not pasa(self.por_respuesta):
                return None, {}
            preguntas = json.loads(cuerpo["messages"][-1]["content"])["questions"]
            return 200, _respuesta(json.dumps({"answers": {q: {"choice": next(iter(d["criteria"])) if "criteria" in d else True, "confidence": 0.9}
                                                           for q, d in preguntas.items()}}), "stop")
        finally:
            self._turno.release()


def _respuesta(texto: str, fin: str) -> dict:
    return {"choices": [{"message": {"content": texto}, "finish_reason": fin}], "usage": {"prompt_tokens": 1090, "completion_tokens": 100}}
