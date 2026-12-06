"""A tela do app está em vários arquivos (`app/ui/index.html`, `ui.css`, `js/*.js`); os testes que conferem a tela leem o conjunto por aqui."""
import re
from pathlib import Path

UI_DIR = Path(__file__).resolve().parents[1] / "app" / "ui"


def html() -> str:
    return (UI_DIR / "index.html").read_text(encoding="utf-8")


def css() -> str:
    return (UI_DIR / "ui.css").read_text(encoding="utf-8")


def js() -> str:
    """Os scripts na ordem em que o index.html os carrega."""
    names = re.findall(r'<script src="/ui/js/([\w.-]+)"', html())
    return "\n".join((UI_DIR / "js" / n).read_text(encoding="utf-8") for n in names)


def source() -> str:
    """index.html + CSS + JS, nessa ordem (o que antes era um arquivo só)."""
    return html() + "\n" + css() + "\n" + js()
