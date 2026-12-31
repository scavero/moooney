"""La web pública (GitHub Pages), presentación y demo: solo datos inventados, enlaces relativos y nada del entorno."""

import json
import os
import re
from pathlib import Path

import pytest

from moooney.web import snapshot
from moooney.web.snapshot import build_snapshot, canonical, file_for

REPO_CONFIG = Path(__file__).resolve().parent.parent / "config"


def test_canonical_ordena_y_quita_vacios():
    assert canonical("/transactions?month=2026-10&category=Ocio&flow=") == "/transactions?category=Ocio&month=2026-10"
    assert canonical("/transactions?key=PAGO%20MOVIL&amp;month=2026-10") == "/transactions?key=PAGO MOVIL&month=2026-10"
    assert file_for("/") == "index.html" and file_for("/trends") == "trends.html"
    assert file_for("/transactions/export.csv?month=2026-10").endswith(".csv")


def test_snapshot_relativo_y_sin_nada_del_entorno(tmp_path, monkeypatch):
    monkeypatch.setenv("LITELLM_API_KEY", "sk-secreto-que-no-debe-salir")
    monkeypatch.setenv("LITELLM_BASE_URL", "https://proxy-secreto.invalid/v1")
    monkeypatch.setenv("MOOONEY_IDIOMA", "en")  # el idioma de quien la genera no cambia nada
    cwd = Path.cwd()
    sitio = tmp_path / "site"
    out = sitio / "demo"
    monkeypatch.setattr(snapshot, "MAX_PAGES", 650)  # todas las sembradas (cada tipo de página, cada mes) y parte de sus enlaces
    r = build_snapshot(sitio, repo_config=REPO_CONFIG)
    # deja el proceso como estaba
    assert Path.cwd() == cwd and os.environ["LITELLM_API_KEY"] == "sk-secreto-que-no-debe-salir"
    assert "MOOONEY_OFFLINE" not in os.environ

    assert r.pages > 100 and (out / "index.html").exists() and (sitio / ".nojekyll").exists()
    pages = json.loads(re.search(r"=\s*(\{.*\});", (out / "static" / "pages.js").read_text(encoding="utf-8")).group(1))
    assert pages["/"] == "index.html" and "/?month=2026-05" in pages
    assert all((out / f).exists() for f in pages.values())

    index = (out / "index.html").read_text(encoding="utf-8")
    assert "Demo de solo lectura" in index and 'hx-boost="false"' in index
    assert 'src="static/snapshot.js"' in index
    # la frase con que empieza el README es la que se ve en la demo y en la presentación
    frase = "Vas camino de ahorrar 45 € este mes"
    assert all(frase in t.replace("\xa0", " ").replace("\u202f", " ") for t in (
        index, (REPO_CONFIG.parent / "README.es.md").read_text(encoding="utf-8"), (sitio / "es" / "index.html").read_text(encoding="utf-8")))
    # la otra lengua, en su carpeta: se va y se vuelve a la misma página, y si allí no está, a su sección
    en = out / "en"
    assert 'href="en/index.html" lang="en"' in index and 'href="../index.html" lang="es"' in (en / "index.html").read_text(encoding="utf-8")
    assert f'href="../{pages["/?month=2026-05"]}" lang="es"' in (en / pages["/?month=2026-05"]).read_text(encoding="utf-8")
    comercio = next(f for k, f in pages.items() if k.startswith("/transactions?key=") and not (en / f).exists())
    assert 'href="en/transactions.html"' in (out / comercio).read_text(encoding="utf-8")
    movs = (en / "transactions.html").read_text(encoding="utf-8")
    assert "Tesco" in movs and "Mercadona" not in movs and "Food → groceries" in movs and "Mercadona" in (out / "transactions.html").read_text(encoding="utf-8")
    assert "MOOONEY_IDIOMA" not in (en / "settings.html").read_text(encoding="utf-8") and os.environ["MOOONEY_IDIOMA"] == "en"
    for f in out.rglob("*.html"):
        text = f.read_text(encoding="utf-8")
        assert "#idioma-" not in text and all((f.parent / x).exists() for x in re.findall(r'<a href="([^"#]*)" lang="', text)), f.name
        assert not re.search(r'(href|src)="/', text), f.name  # todo relativo: vale en cualquier carpeta
        assert "/sw.js" not in text and 'rel="manifest"' not in text, f.name
        assert "secreto" not in text and str(tmp_path) not in text
    ajustes = (out / "settings.html").read_text(encoding="utf-8")
    assert "http://localhost:11434/v1" in ajustes and "hx-post=\"/settings/test\" hx-trigger" not in ajustes
    pipeline = (out / "pipeline.html").read_text(encoding="utf-8")
    assert "Empezar de cero" in pipeline and "Desactivado en la demo" in pipeline
    assert "jobs/reset" not in pipeline  # en la demo el botón no lanza nada
    for css in (out / "static").rglob("*.css"):
        assert "url(/" not in css.read_text(encoding="utf-8").replace("'", "").replace('"', ""), css.name
    _revisa_presentacion(sitio)


def _revisa_presentacion(sitio):
    paginas = {"en": sitio / "index.html", "es": sitio / "es" / "index.html"}
    formas = {}
    for codigo, pagina in paginas.items():
        texto = pagina.read_text(encoding="utf-8")
        assert f'<html lang="{codigo}">' in texto
        enlaces = re.findall(r'(?:href|src|srcset)="([^"]+)"', texto)
        for enlace in enlaces:
            if enlace.startswith(snapshot.SITIO):  # canonical y hreflang
                enlace = "/" + enlace.removeprefix(snapshot.SITIO)
            elif enlace.startswith("https://"):
                assert enlace.startswith(("https://github.com/scavero/moooney", "https://docs.astral.sh/uv/", "https://git-scm.com/")), enlace
                if "/blob/main/" in enlace:
                    assert (REPO_CONFIG.parent / enlace.split("/blob/main/")[1].partition("#")[0]).is_file(), enlace
                continue
            ruta, _, ancla = enlace.partition("#")
            destino = sitio / ruta[1:] if ruta.startswith("/") else pagina.parent / ruta if ruta else pagina
            destino = destino / "index.html" if destino.is_dir() else destino
            assert destino.is_file(), f"{codigo}: {enlace}"
            assert not ancla or f'id="{ancla}"' in destino.read_text(encoding="utf-8"), f"{codigo}: {enlace}"
        assert not re.search(r'<(?:script|img|source|iframe)[^>]*(?:src|srcset)="https?:', texto)  # nada de terceros
        imagen = re.search(r'og:image" content="([^"]+)"', texto)[1]
        assert (sitio / imagen.removeprefix(snapshot.SITIO)).read_bytes().startswith(b"\x89PNG")
        formas[codigo] = re.findall(r'<(/?\w+)(?:[^>]*?class="([^"]*)")?', texto.partition("<body>")[2])
    assert formas["en"] == formas["es"] and len(formas["en"]) > 100
    # la demo enlaza a «Instalar» en su idioma
    assert 'href="../es/index.html#install"' in (sitio / "demo" / "trends.html").read_text(encoding="utf-8")
    assert 'href="../../index.html#install"' in (sitio / "demo" / "en" / "trends.html").read_text(encoding="utf-8")
    # las direcciones que tenía la demo llevan a la nueva: las secciones, con su página; el resto, con 404.html
    for vieja in ("trends.html", "en/index.html", "en/trends.html"):
        nueva = re.search(r'content="0; url=([^"]+)"', (sitio / vieja).read_text(encoding="utf-8"))[1]
        assert ((sitio / vieja).parent / nueva).resolve() == (sitio / "demo" / vieja).resolve() and (sitio / "demo" / vieja).is_file()
    assert "location.replace('/demo/'" in (sitio / "404.html").read_text(encoding="utf-8")


def test_sin_el_repositorio_lo_dice_y_no_borra_nada(tmp_path, monkeypatch):
    monkeypatch.setattr(snapshot, "IMAGENES", tmp_path / "no-esta")
    (tmp_path / "nota.txt").write_text("sigue aquí", encoding="utf-8")
    with pytest.raises(FileNotFoundError, match="repositorio clonado"):
        build_snapshot(tmp_path, repo_config=REPO_CONFIG)
    assert (tmp_path / "nota.txt").exists()
