# /// script
# requires-python = ">=3.12"
# dependencies = ["playwright"]
# ///
"""Graba los clips del README en cada idioma, docs/img/clip-*.webp: uv run docs/img/graba.py [es|en [clip]]

Arranca la demo (datos inventados) en una carpeta temporal, la maneja como una persona y guarda lo que se ve. Los clips: resumen, movil,
tendencias, solvencia, inversiones, pregunta e importar. En «pregunta» no hay un modelo de verdad: contesta el guion de `Modelo`, que pide las
consultas y copia sus cifras; calcularlas, comprobarlas y rellenar los huecos lo hace la app, como siempre.
Además, para la página de presentación, `fotos` (foto-*.jpg: esas pantallas en un móvil, donde un clip de escritorio no se lee) y `compartir`
(compartir*.png: la imagen que sale al pegar el enlace en un chat; usa la portada y la imagen fija de clip-movil, así que va después).
Necesita ffmpeg y el Chromium de Playwright (`uvx playwright install chromium-headless-shell`).
"""

import base64
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

RAIZ = Path(__file__).resolve().parents[2]
MOVIL = (390, 560)
CERCA = (1010, 670)  # el ancho justo del escritorio, con el panel en iconos: así se lee al tamaño del README
# el puntero no sale en la grabación y se pinta aparte (en el móvil, un dedo); los avisos propios de la demo distraen
RATON = """
if (innerWidth < 1100) localStorage.setItem('moooney-side', 'mini');
addEventListener('DOMContentLoaded', () => {
  document.head.insertAdjacentHTML('beforeend', '<style>.demo-bar, .notice.warn:has(a[href="/settings"]) { display: none !important }</style>');
  const p = document.createElement('div');
  p.innerHTML = innerWidth < 500 ? '<svg width="44" height="44" style="margin:-22px"><circle cx="22" cy="22" r="17" fill="#111" fill-opacity=".22" stroke="#fff" stroke-opacity=".8" stroke-width="2"/></svg>'
    : '<svg width="26" height="26" viewBox="0 0 24 24"><path d="M5 2l14 11-6.5 1L9 20.5z" fill="#111" stroke="#fff" stroke-width="1.6"/></svg>';
  p.style.cssText = 'position:fixed;left:0;top:0;z-index:99999;pointer-events:none';
  document.documentElement.append(p);
  const pon = (x, y) => { p.style.transform = `translate(${x}px,${y}px)`; };
  pon(...(sessionStorage.raton || '-99,-99').split(','));
  addEventListener('mousemove', e => { pon(e.clientX, e.clientY); sessionStorage.raton = [e.clientX, e.clientY]; }, true);
});"""


def extracto(idioma: str) -> tuple[str, str]:
    """Extracto inventado de un banco que moooney no ha visto nunca."""
    if idioma == "en":
        cabecera, sep, nombre = ["Date", "Description", "Money out", "Money in", "Balance", "Currency"], ",", "harbour-bank-october.csv"
        gastos = [("Corner bakery", 460), ("City bus pass", 2200), ("Green market", 3815), ("Phone bill", 1500), ("Cinema", 1890), ("Bookshop", 2495)]
        entrada = "Northwind Ltd"
    else:
        cabecera, sep, nombre = ["Fecha", "Concepto", "Cargo", "Abono", "Saldo", "Divisa"], ";", "banco-del-puerto-octubre.csv"
        gastos = [("Panadería La Esquina", 460), ("Abono de autobús", 2200), ("Mercado Verde", 3815), ("Recibo del móvil", 1500), ("Cine", 1890), ("Librería", 2495)]
        entrada = "Nómina"

    def cifra(c: int) -> str:
        t = f"{c / 100:.2f}"
        return t if idioma == "en" else t.replace(".", ",")

    saldo, filas = 124000, []
    for i in range(24):
        texto, gasto = gastos[i % len(gastos)]
        alta = 210000 if i == 3 else 0
        saldo += alta or -gasto
        dia = (date(2026, 10, 1) + timedelta(i)).strftime("%Y-%m-%d" if idioma == "en" else "%d/%m/%Y")
        filas.append([dia, entrada if alta else texto, "" if alta else cifra(gasto), cifra(alta) if alta else "", cifra(saldo), "GBP" if idioma == "en" else "EUR"])
    return nombre, "\n".join(sep.join(f) for f in [cabecera, *filas])


GUION = {
    "es": ("¿Puedo permitirme un viaje de 600 €?",
           "Hoy tienes **{{{{saldo_real_cuenta}}}}** en la cuenta. Después del viaje te quedarían **{{{{saldo_real_tras_ese_gasto}}}}**.\n\n"
           "- Este mes vas camino de ahorrar {ahorro}, sin contar el viaje.\n- El gasto previsto para el mes que viene es de {gasto}, entre {bajo} y {alto}."),
    "en": ("Can I afford a €600 trip?",
           "You have **{{{{saldo_real_cuenta}}}}** in your account today. After the trip, you would have **{{{{saldo_real_tras_ese_gasto}}}}** left.\n\n"
           "- This month you are on track to save {ahorro}, not counting the trip.\n- Next month you can expect to spend {gasto}, somewhere between {bajo} and {alto}."),
}


class Modelo(BaseHTTPRequestHandler):
    """Un servidor compatible con OpenAI con el guion puesto: primero pide las consultas y luego redacta con lo que le devuelven."""

    idioma = "es"

    def do_POST(self) -> None:
        mensajes = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["messages"]
        consultas = [json.loads(m["content"]) for m in mensajes if m["role"] == "tool"]
        if consultas:
            fin, mes = consultas[1]["fin_de_este_mes"], consultas[1]["gasto_proximos_meses"][0]
            cifras = {"ahorro": fin["ahorro_previsto"], "gasto": mes["gasto_previsto"], "bajo": mes["entre"][0], "alto": mes["entre"][1]}
            # a la castellana en los dos idiomas: así se las pide la app a cualquier modelo
            mensaje = {"content": GUION[self.idioma][1].format(**{k: f"{v:,} €".replace(",", ".") for k, v in cifras.items()})}
        else:
            mensaje = {"content": "", "tool_calls": [{"id": n, "type": "function", "function": {"name": n, "arguments": json.dumps(a)}}
                                                     for n, a in (("ahorro", {"gasto": 600}), ("prevision", {}))]}
        time.sleep(0.6)
        cuerpo = json.dumps({"choices": [{"message": {"role": "assistant"} | mensaje}]}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)

    def log_message(self, *_) -> None:
        pass


class Clip:
    """Guarda cada imagen que pinta el navegador con su hora; ffmpeg respeta esos tiempos y funde el final con el principio."""

    def __init__(self, page: Page, nombre: str, ancho: int):
        self.page, self.nombre, self.ancho, self.fotos, self.posando = page, nombre, ancho, [], False
        self.dir = Path(tempfile.mkdtemp())
        self.cdp = page.context.new_cdp_session(page)
        self.cdp.on("Page.screencastFrame", self.foto)

    def foto(self, e: dict) -> None:
        if not self.posando:
            f = self.dir / f"{len(self.fotos):05}.png"
            f.write_bytes(base64.b64decode(e["data"]))
            self.fotos.append((f, e["metadata"]["timestamp"]))
        self.cdp.send("Page.screencastFrameAck", {"sessionId": e["sessionId"]})

    def fija(self) -> None:
        """La imagen quieta, para quien tiene desactivadas las animaciones. Al hacerla, el navegador encoge la página un momento: eso no se graba."""
        self.posando = True
        self.page.screenshot(path=RAIZ / "docs/img" / f"{self.nombre}-fija.jpg", quality=85, type="jpeg")
        self.page.wait_for_timeout(200)
        self.posando = False

    def __enter__(self) -> "Clip":
        self.cdp.send("Page.startScreencast", {"format": "png", "maxWidth": self.ancho, "maxHeight": 4000})
        return self

    def __exit__(self, tipo, *_) -> None:
        self.cdp.send("Page.stopScreencast")
        if not tipo:
            finales = [t for _, t in self.fotos[1:]] + [time.time()]
            lista = self.dir / "lista.txt"
            lista.write_text("".join(f"file '{f}'\nduration {max(b - a, 0.001):.4f}\n" for (f, a), b in zip(self.fotos, finales, strict=True))
                             + f"file '{self.fotos[-1][0]}'\n")  # sin repetirla, ffmpeg no respeta lo que dura la última
            destino = RAIZ / "docs/img" / f"{self.nombre}.webp"
            dura, igual = finales[-1] - self.fotos[0][1], f"fps=15,scale={self.ancho}:-2:flags=lanczos"
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", lista, "-loop", "1", "-t", "0.45", "-i", self.fotos[0][0],
                            "-filter_complex", f"[0:v]{igual}[a];[1:v]{igual}[b];[a][b]xfade=duration=0.4:offset={dura - 0.45:.3f}",
                            # se corta antes de acabar el fundido: en los últimos pasos, casi iguales, WebP deja restos de la imagen anterior
                            "-t", f"{dura - 0.1:.3f}", "-c:v", "libwebp_anim", "-quality", "66",
                            "-compression_level", "4", "-loop", "0", destino], check=True)
            print(destino.name, len(self.fotos), "imágenes,", round(dura, 1), "s,", destino.stat().st_size // 1024, "KB")
        shutil.rmtree(self.dir)


def mira(page: Page, x: float, y: float, segundos: float = 0.7) -> None:
    """Lleva el ratón hasta ahí con salida y llegada suaves."""
    x0, y0 = getattr(page, "raton", (page.viewport_size["width"] * 0.6, page.viewport_size["height"] * 0.9))
    empieza, t = time.monotonic(), 0
    while t < 1:  # por el reloj: así dura lo mismo en un equipo lento
        t = min(1, (time.monotonic() - empieza) / segundos)
        k = t * t * (3 - 2 * t)
        page.mouse.move(x0 + (x - x0) * k, y0 + (y - y0) * k)
        page.wait_for_timeout(1000 / 60)
    page.raton = (x, y)


def ve(page: Page, selector: str, pulsa: bool = False, segundos: float = 0.7) -> None:
    c = page.locator(selector).first.bounding_box()
    mira(page, c["x"] + min(c["width"] / 2, 60), c["y"] + c["height"] / 2, segundos)
    if pulsa:
        page.wait_for_timeout(150)
        page.mouse.down()
        page.mouse.up()


def baja(page: Page, hasta: str | int, margen: int = 24, segundos: float = 1.0) -> None:
    page.evaluate("""([h, margen, ms]) => new Promise(fin => {
      const y0 = scrollY, y1 = typeof h === 'number' ? h : document.querySelector(h).getBoundingClientRect().top + y0 - margen, t0 = performance.now();
      const paso = t => { const k = Math.min(1, Math.max(0, (t - t0) / ms)); scrollTo({top: y0 + (y1 - y0) * k * k * (3 - 2 * k), behavior: 'instant'});
        k < 1 ? requestAnimationFrame(paso) : fin(); };
      requestAnimationFrame(paso); })""", [hasta, margen, segundos * 1000])


def recorre_saldo(page: Page, segundos: float) -> None:
    c = page.locator("#saldo [role=slider], .saldo [role=slider], [role=slider]").first.bounding_box()
    y = c["y"] + c["height"] * 0.45
    mira(page, c["x"] + c["width"] * 0.12, y)
    mira(page, c["x"] + c["width"] * 0.93, y, segundos)
    page.wait_for_timeout(500)


def tendencias(page: Page, clip: Clip) -> None:
    page.goto(f"{page.url_app}/trends")
    page.wait_for_timeout(1000)
    with clip:
        page.wait_for_timeout(700)
        ve(page, ".jumps > details:nth-child(5) > summary", pulsa=True)
        page.wait_for_timeout(700)
        c = page.locator("#chart-flows").bounding_box()
        mira(page, c["x"] + c["width"] * 0.3, c["y"] + c["height"] * 0.55, 0.5)
        mira(page, c["x"] + c["width"] * 0.8, c["y"] + c["height"] * 0.55, 1.4)
        baja(page, "#cambiando")
        fila = page.locator("#cambiando tr:nth-child(3)").bounding_box()
        mira(page, fila["x"] + fila["width"] * 0.8, fila["y"] + fila["height"] * 0.55)
        clip.fija()
        page.wait_for_timeout(2200)


def solvencia(page: Page, clip: Clip) -> None:
    page.goto(f"{page.url_app}/trends")
    page.wait_for_timeout(1000)
    page.click("#solvencia > summary")
    baja(page, ".solv-head", margen=32)
    page.wait_for_timeout(600)
    clip.fija()
    with clip:
        page.wait_for_timeout(900)
        for fila in (2, 5):
            c = page.locator(f"#jump-panel .solv-row:nth-child({fila})").bounding_box()
            mira(page, c["x"] + c["width"] * 0.9, c["y"] + c["height"] * 0.4, 0.8)
            page.wait_for_timeout(400)
        como = "#jump-panel details.mini-fold summary"
        baja(page, como, margen=140)
        ve(page, como, pulsa=True, segundos=0.6)
        page.wait_for_timeout(2600)


def inversiones(page: Page, clip: Clip) -> None:
    page.goto(f"{page.url_app}/investments")
    page.wait_for_timeout(1200)
    primera, segunda = page.locator("canvas").nth(0), page.locator("canvas").nth(1)
    with clip:
        page.wait_for_timeout(1000)
        baja(page, primera.bounding_box()["y"] - 150)
        c = primera.bounding_box()
        mira(page, c["x"] + c["width"] * 0.2, c["y"] + c["height"] * 0.5, 0.5)
        mira(page, c["x"] + c["width"] * 0.86, c["y"] + c["height"] * 0.5, 1.6)
        clip.fija()
        page.wait_for_timeout(500)
        baja(page, page.evaluate("scrollY") + segunda.bounding_box()["y"] - 200)
        c = segunda.bounding_box()
        mira(page, c["x"] + c["width"] * 0.4, c["y"] + c["height"] * 0.6, 0.4)
        mira(page, c["x"] + c["width"] * 0.97, c["y"] + c["height"] * 0.6, 1.2)
        page.wait_for_timeout(1000)


def pregunta(page: Page, clip: Clip, idioma: str) -> None:
    page.goto(f"{page.url_app}/chat")
    page.wait_for_timeout(1000)
    with clip:
        page.wait_for_timeout(500)
        ve(page, "#chat-q", pulsa=True)
        page.keyboard.type(GUION[idioma][0], delay=30)
        page.wait_for_timeout(300)
        ve(page, "#chat-form button", pulsa=True, segundos=0.5)
        page.wait_for_selector(".chat-a")
        page.wait_for_timeout(700)
        clip.fija()
        page.wait_for_timeout(2300)


def resumen(page: Page, clip: Clip) -> None:
    page.goto(f"{page.url_app}/?demo=1")
    page.wait_for_timeout(1200)
    clip.fija()
    with clip:
        page.wait_for_timeout(700)
        recorre_saldo(page, 2.2)
        baja(page, ".flujo")
        page.wait_for_timeout(300)
        ve(page, ".flujo [data-cat-row] .cat-pick", pulsa=True)
        page.wait_for_timeout(1500)
        ve(page, ".flujo [data-cat-row]:nth-child(5) .cat-pick", pulsa=True)
        page.wait_for_timeout(1700)


def importar(page: Page, clip: Clip, idioma: str) -> None:
    nombre, texto = extracto(idioma)
    textos = ("Harbour Bank", "Everyday") if idioma == "en" else ("Banco del Puerto", "Nómina")
    page.goto(f"{page.url_app}/pipeline")
    page.wait_for_timeout(800)
    with clip:
        page.wait_for_timeout(700)
        ve(page, "#dropzone")
        page.evaluate("document.getElementById('dropzone').classList.add('over')")
        page.wait_for_timeout(500)
        page.set_input_files("#upload-input", {"name": nombre, "mimeType": "text/csv", "buffer": texto.encode()})
        page.wait_for_selector("#job-panel a.btn, #job-panel a[href*=banco], #banco", timeout=20000)
        page.wait_for_timeout(1000)
        if not page.query_selector("#banco"):
            ve(page, "#job-panel a[href*=banco]", pulsa=True)
            page.wait_for_selector("#banco")
        clip.fija()
        page.wait_for_timeout(900)
        ve(page, ".notice.ok")
        page.wait_for_timeout(900)
        baja(page, "#banco > .actions", margen=page.viewport_size["height"] - 90)
        page.wait_for_timeout(600)
        for campo, valor in zip(("banco", "cuenta"), textos, strict=True):
            ve(page, f"input[name={campo}]", pulsa=True, segundos=0.5)
            page.keyboard.type(valor, delay=45)
        page.keyboard.press("Tab")
        page.wait_for_timeout(600)
        ve(page, "#banco > .actions .btn", pulsa=True)
        page.wait_for_timeout(2500)


def movil(page: Page, clip: Clip) -> None:
    page.goto(f"{page.url_app}/?demo=1")
    page.wait_for_timeout(1200)
    clip.fija()
    with clip:
        page.wait_for_timeout(800)
        baja(page, 330)
        recorre_saldo(page, 2)
        baja(page, ".flujo", margen=70)
        page.wait_for_timeout(1800)


def foto(page: Page, nombre: str, ruta: str, selector: str, margen: int = 24, pulsa: str = "") -> None:
    page.goto(page.url_app + ruta)
    page.wait_for_timeout(1200)
    if pulsa:
        page.click(pulsa)
        page.wait_for_timeout(600)
    baja(page, selector, margen=margen)
    page.evaluate("document.querySelector('html > div').remove()")  # el puntero pintado
    page.wait_for_timeout(600)
    page.screenshot(path=RAIZ / "docs/img" / f"foto-{nombre}.jpg", quality=80, type="jpeg")


def compartir(page: Page, fin: str) -> None:
    img = (RAIZ / "docs/img").as_uri()
    with tempfile.TemporaryDirectory() as t:
        (Path(t) / "h.html").write_text(
            f'<body style="margin:0;background:#0e3b2e;overflow:hidden"><img src="{img}/portada{fin}.svg#quieta" style="width:1200px;display:block">'
            f'<img src="{img}/clip-movil{fin}-fija.jpg" style="position:absolute;left:800px;top:84px;width:320px;border-radius:28px;outline:8px solid #06241b">', "utf-8")
        page.goto((Path(t) / "h.html").as_uri())
        page.wait_for_timeout(500)
        page.screenshot(path=RAIZ / "docs/img" / f"compartir{fin}.png")


@contextmanager
def app(idioma: str, **entorno: str) -> Iterator[str]:
    """La demo recién hecha, en su carpeta y con su puerto."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        puerto = s.getsockname()[1]
    url = f"http://127.0.0.1:{puerto}"
    with tempfile.TemporaryDirectory() as t:
        (Path(t) / "config").mkdir()
        for f in (RAIZ / "config").glob("*.yaml"):
            shutil.copy(f, Path(t) / "config")
        servidor = subprocess.Popen([RAIZ / ".venv/bin/moooney", "web", "--port", str(puerto)], cwd=t, env=os.environ | {"MOOONEY_IDIOMA": idioma, "MOOONEY_HOME": t} | entorno,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(120):
                try:
                    urllib.request.urlopen(url).close()
                    break
                except OSError:
                    time.sleep(0.5)
            yield url
        finally:
            servidor.terminate()
            servidor.wait()


def graba(idioma: str, solo: str) -> None:
    fin = "" if idioma == "es" else f"-{idioma}"
    with sync_playwright() as p:
        navegador = p.chromium.launch(args=["--force-device-scale-factor=2"])

        def pagina(url: str, ancho: int, alto: int, oscuro: bool = False, foto: bool = False) -> Page:
            c = navegador.new_context(viewport={"width": ancho, "height": alto}, color_scheme="dark" if oscuro else "light", device_scale_factor=2 if foto else 1)
            c.add_init_script(RATON)
            pag = c.new_page()
            pag.url_app = url
            if foto:
                return pag
            # la grabación sale a la escala de la ventana, no a la que emula la página: 0 le deja la suya
            c.new_cdp_session(pag).send("Emulation.setDeviceMetricsOverride", {"width": ancho, "height": alto, "deviceScaleFactor": 0, "mobile": False})
            return pag

        with app(idioma, MOOONEY_OFFLINE="1") as url:
            if solo in ("", "resumen"):
                for tema in ("claro", "oscuro"):
                    pag = pagina(url, 1120, 700, tema == "oscuro")
                    resumen(pag, Clip(pag, f"clip-resumen-{tema}{fin}", 1000))
            if solo in ("", "movil"):
                pag = pagina(url, 390, 720)
                movil(pag, Clip(pag, f"clip-movil{fin}", 400))
            for clip, oscuro in ((tendencias, False), (solvencia, True), (inversiones, False)):
                if solo in ("", clip.__name__):
                    pag = pagina(url, *CERCA, oscuro)
                    clip(pag, Clip(pag, f"clip-{clip.__name__}{fin}", 1000))
            if solo in ("", "fotos"):
                clara, oscura = pagina(url, *MOVIL, foto=True), pagina(url, *MOVIL, True, foto=True)
                foto(clara, f"tendencias{fin}", "/trends", "#cambiando")
                foto(clara, f"inversiones{fin}", "/investments", "canvas", margen=205)
                foto(oscura, f"solvencia{fin}", "/trends", ".solv-head", pulsa="#solvencia > summary")
            if solo in ("", "importar"):  # la última: desde aquí ya no es la demo
                pag = pagina(url, *CERCA)
                importar(pag, Clip(pag, f"clip-importar{fin}", 1000), idioma)
        if solo in ("", "pregunta", "fotos"):
            Modelo.idioma = idioma
            modelo = ThreadingHTTPServer(("127.0.0.1", 0), Modelo)
            threading.Thread(target=modelo.serve_forever, daemon=True).start()
            with app(idioma, MOOONEY_OFFLINE="0", LITELLM_BASE_URL=f"http://127.0.0.1:{modelo.server_port}/v1", LITELLM_API_KEY="",
                     MOOONEY_LLM_MODEL="guion-de-la-demo" if idioma == "es" else "demo-script") as url:
                if solo != "fotos":
                    pag = pagina(url, *CERCA, True)
                    pregunta(pag, Clip(pag, f"clip-pregunta{fin}", 1000), idioma)
                if solo != "pregunta":
                    pag = pagina(url, *MOVIL, True, foto=True)
                    pag.goto(f"{url}/chat")
                    pag.fill("#chat-q", GUION[idioma][0])
                    pag.click("#chat-form button")
                    pag.wait_for_selector(".chat-a")
                    pag.wait_for_timeout(1000)
                    foto(pag, f"pregunta{fin}", "/chat", "#chat-log")
            modelo.shutdown()
        if solo in ("", "compartir"):
            compartir(navegador.new_page(viewport={"width": 1200, "height": 630}, device_scale_factor=1), fin)
        navegador.close()


if __name__ == "__main__":
    for idioma in sys.argv[1:2] or ["es", "en"]:
        graba(idioma, "".join(sys.argv[2:3]))
