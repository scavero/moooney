# /// script
# requires-python = ">=3.12"
# dependencies = ["playwright"]
# ///
"""Graba los clips del README en cada idioma, docs/img/clip-*.webp: uv run docs/img/graba.py [es|en [resumen|importar|movil]]

Arranca la demo (datos inventados) en una carpeta temporal, la maneja como una persona y guarda lo que se ve.
Necesita ffmpeg y el Chromium de Playwright (`uvx playwright install chromium-headless-shell`).
"""

import base64
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import date, timedelta
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

RAIZ = Path(__file__).resolve().parents[2]
with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    PUERTO = s.getsockname()[1]
URL = f"http://127.0.0.1:{PUERTO}"
# el puntero no sale en la grabación y se pinta aparte (en el móvil, un dedo); los avisos propios de la demo distraen
RATON = """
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


class Clip:
    """Guarda cada imagen que pinta el navegador con su hora; ffmpeg respeta esos tiempos."""

    def __init__(self, page: Page, nombre: str, ancho: int):
        self.page, self.nombre, self.ancho, self.fotos = page, nombre, ancho, []
        self.dir = Path(tempfile.mkdtemp())
        self.cdp = page.context.new_cdp_session(page)
        self.cdp.on("Page.screencastFrame", self.foto)

    def foto(self, e: dict) -> None:
        f = self.dir / f"{len(self.fotos):05}.png"
        f.write_bytes(base64.b64decode(e["data"]))
        self.fotos.append((f, e["metadata"]["timestamp"]))
        self.cdp.send("Page.screencastFrameAck", {"sessionId": e["sessionId"]})

    def fija(self) -> None:
        """La imagen quieta, para quien tiene desactivadas las animaciones."""
        self.page.screenshot(path=RAIZ / "docs/img" / f"{self.nombre}-fija.jpg", quality=85, type="jpeg")

    def __enter__(self) -> "Clip":
        self.cdp.send("Page.startScreencast", {"format": "png", "maxWidth": 4000, "maxHeight": 4000})
        return self

    def __exit__(self, tipo, *_) -> None:
        self.cdp.send("Page.stopScreencast")
        if not tipo:
            finales = [t for _, t in self.fotos[1:]] + [time.time()]
            lista = self.dir / "lista.txt"
            lista.write_text("".join(f"file '{f}'\nduration {max(b - a, 0.001):.4f}\n" for (f, a), b in zip(self.fotos, finales, strict=True)))
            destino = RAIZ / "docs/img" / f"{self.nombre}.webp"
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", lista, "-vf",
                            f"fps=20,scale={self.ancho}:-2:flags=lanczos", "-c:v", "libwebp_anim", "-quality", "72",
                            "-compression_level", "1", "-loop", "0", destino], check=True)
            print(destino.name, len(self.fotos), "imágenes,", round(finales[-1] - self.fotos[0][1], 1), "s,", destino.stat().st_size // 1024, "KB")
        shutil.rmtree(self.dir)


def mira(page: Page, x: float, y: float, segundos: float = 0.7) -> None:
    """Lleva el ratón hasta ahí con salida y llegada suaves."""
    x0, y0 = getattr(page, "raton", (page.viewport_size["width"] * 0.6, page.viewport_size["height"] * 0.9))
    pasos = max(2, int(segundos * 40))
    for i in range(1, pasos + 1):
        t = i / pasos
        t = t * t * (3 - 2 * t)
        page.mouse.move(x0 + (x - x0) * t, y0 + (y - y0) * t)
        page.wait_for_timeout(1000 / 40)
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


def resumen(page: Page, clip: Clip) -> None:
    page.goto(URL)
    page.wait_for_timeout(1200)
    clip.fija()
    with clip:
        page.wait_for_timeout(900)
        recorre_saldo(page, 2.4)
        baja(page, ".flujo")
        page.wait_for_timeout(500)
        ve(page, ".flujo [data-cat-row] .cat-pick", pulsa=True)
        page.wait_for_timeout(1800)
        ve(page, ".flujo [data-cat-row]:nth-child(5) .cat-pick", pulsa=True)
        page.wait_for_timeout(1800)
        baja(page, 0)
        page.wait_for_timeout(900)


def importar(page: Page, clip: Clip, idioma: str) -> None:
    nombre, texto = extracto(idioma)
    textos = ("Harbour Bank", "Everyday") if idioma == "en" else ("Banco del Puerto", "Nómina")
    page.goto(f"{URL}/pipeline")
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
        page.wait_for_timeout(1400)
        ve(page, ".notice.ok")
        page.wait_for_timeout(1200)
        baja(page, "#banco > .actions", margen=page.viewport_size["height"] - 90)
        page.wait_for_timeout(600)
        for campo, valor in zip(("banco", "cuenta"), textos, strict=True):
            ve(page, f"input[name={campo}]", pulsa=True, segundos=0.5)
            page.keyboard.type(valor, delay=45)
        page.keyboard.press("Tab")
        page.wait_for_timeout(600)
        ve(page, "#banco > .actions .btn", pulsa=True)
        page.wait_for_timeout(3500)


def movil(page: Page, clip: Clip) -> None:
    page.goto(URL)
    page.wait_for_timeout(1200)
    clip.fija()
    with clip:
        page.wait_for_timeout(800)
        baja(page, 330)
        recorre_saldo(page, 2)
        baja(page, ".flujo", margen=70)
        page.wait_for_timeout(1200)
        baja(page, 0, segundos=1.2)
        page.wait_for_timeout(600)


def graba(idioma: str, solo: str) -> None:
    with tempfile.TemporaryDirectory() as t, sync_playwright() as p:
        (Path(t) / "config").mkdir()
        for f in (RAIZ / "config").glob("*.yaml"):
            shutil.copy(f, Path(t) / "config")
        entorno = os.environ | {"MOOONEY_IDIOMA": idioma, "MOOONEY_OFFLINE": "1"}
        servidor = subprocess.Popen([RAIZ / ".venv/bin/moooney", "web", "--port", str(PUERTO)], cwd=t, env=entorno,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(120):
                try:
                    urllib.request.urlopen(URL).close()
                    break
                except OSError:
                    time.sleep(0.5)
            navegador = p.chromium.launch(args=["--force-device-scale-factor=2"])

            def pagina(ancho: int, alto: int, oscuro: bool = False) -> Page:
                c = navegador.new_context(viewport={"width": ancho, "height": alto}, color_scheme="dark" if oscuro else "light")
                c.add_init_script(RATON)
                pag = c.new_page()
                # la grabación sale a la escala de la ventana, no a la que emula la página: 0 le deja la suya
                c.new_cdp_session(pag).send("Emulation.setDeviceMetricsOverride", {"width": ancho, "height": alto, "deviceScaleFactor": 0, "mobile": False})
                return pag

            fin = "" if idioma == "es" else f"-{idioma}"
            if solo in ("", "resumen"):
                for tema in ("claro", "oscuro"):
                    pag = pagina(1120, 700, tema == "oscuro")
                    resumen(pag, Clip(pag, f"clip-resumen-{tema}{fin}", 1200))
            if solo in ("", "movil"):
                pag = pagina(390, 720)
                movil(pag, Clip(pag, f"clip-movil{fin}", 480))
            if solo in ("", "importar"):  # la última: desde aquí ya no es la demo
                pag = pagina(1120, 700)
                importar(pag, Clip(pag, f"clip-importar{fin}", 1200), idioma)
            navegador.close()
        finally:
            servidor.terminate()
            servidor.wait()


if __name__ == "__main__":
    for idioma in sys.argv[1:2] or ["es", "en"]:
        graba(idioma, "".join(sys.argv[2:3]))
