"""Web estática de la demo (GitHub Pages): solo datos inventados, enlaces relativos y nada del entorno."""

import json
import os
import re
from pathlib import Path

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
    out = tmp_path / "site"
    monkeypatch.setattr(snapshot, "MAX_PAGES", 650)  # todas las sembradas (cada tipo de página, cada mes) y parte de sus enlaces
    r = build_snapshot(out, repo_config=REPO_CONFIG)
    # deja el proceso como estaba
    assert Path.cwd() == cwd and os.environ["LITELLM_API_KEY"] == "sk-secreto-que-no-debe-salir"
    assert "MOOONEY_OFFLINE" not in os.environ

    assert r.pages > 100 and (out / "index.html").exists() and (out / ".nojekyll").exists()
    pages = json.loads(re.search(r"=\s*(\{.*\});", (out / "static" / "pages.js").read_text(encoding="utf-8")).group(1))
    assert pages["/"] == "index.html" and "/?month=2026-05" in pages
    assert all((out / f).exists() for f in pages.values())

    index = (out / "index.html").read_text(encoding="utf-8")
    assert "Demo de solo lectura" in index and 'hx-boost="false"' in index
    assert 'src="static/snapshot.js"' in index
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
        assert not re.search(r'(href|src)="/', text), f.name  # todo relativo: vale en /moooney/
        assert "/sw.js" not in text and 'rel="manifest"' not in text, f.name
        assert "secreto" not in text and str(tmp_path) not in text
    ajustes = (out / "settings.html").read_text(encoding="utf-8")
    assert "http://localhost:11434/v1" in ajustes and "hx-post=\"/settings/test\" hx-trigger" not in ajustes
    pipeline = (out / "pipeline.html").read_text(encoding="utf-8")
    assert "Empezar de cero" in pipeline and "Desactivado en la demo" in pipeline
    assert "jobs/reset" not in pipeline  # en la demo el botón no lanza nada
    for css in (out / "static").rglob("*.css"):
        assert "url(/" not in css.read_text(encoding="utf-8").replace("'", "").replace('"', ""), css.name
