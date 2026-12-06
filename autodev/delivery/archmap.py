"""O MAPA DO CÓDIGO, gerado das docstrings: cada pasta e cada módulo com uma linha que diz o que ele é. `autodev map` imprime; o bloco entre os marcadores de
docs/ARCHITECTURE.md é este mesmo texto e um teste falha se os dois divergirem (o mapa nunca envelhece). Para mudar uma linha, mude a docstring do módulo."""
from __future__ import annotations

import ast
from pathlib import Path
from typing import Dict, List

from autodev.paths import PKG_DIR

BEGIN, END = "<!-- MAPA:INICIO (gerado por `autodev map`; não edite à mão) -->", "<!-- MAPA:FIM -->"
LAYERS = ["core", "engines", "knowledge", "quality", "workflow", "delivery", "app"]
TOP = ["cli.py", "paths.py"]


def _doc(path: Path) -> str:
    try:
        return (ast.get_docstring(ast.parse(path.read_text())) or "").strip()
    except (OSError, SyntaxError):
        return ""


def one_line(doc: str, limit: int = 130) -> str:
    first = " ".join(doc.split("\n\n")[0].split())
    cut = first.find(". ")
    s = first[: cut + 1] if 0 < cut < limit else first
    return s if len(s) <= limit else s[: limit - 1].rstrip() + "…"


def _modules(folder: Path) -> List[Path]:
    return sorted(p for p in folder.glob("*.py") if p.name != "__init__.py")


def render() -> str:
    out: List[str] = []
    out.append("**Raiz do pacote** (`autodev/`)\n")
    for n in TOP:
        out.append(f"- `{n}` — {one_line(_doc(PKG_DIR / n))}")
    for layer in LAYERS:
        folder = PKG_DIR / layer
        out.append(f"\n**`{layer}/`** — {one_line(_doc(folder / '__init__.py'))}\n")
        for m in _modules(folder):
            out.append(f"- `{m.name}` — {one_line(_doc(m))}")
        for sub in sorted(p for p in folder.iterdir() if p.is_dir() and (p / "__init__.py").exists()):
            out.append(f"- `{sub.name}/` — {one_line(_doc(sub / '__init__.py'))}")
            for m in _modules(sub):
                out.append(f"  - `{m.name}` — {one_line(_doc(m))}")
    return "\n".join(out) + "\n"


def embed(doc_text: str) -> str:
    """Troca o bloco entre os marcadores pelo mapa de agora."""
    a, b = doc_text.index(BEGIN), doc_text.index(END)
    return doc_text[: a + len(BEGIN)] + "\n\n" + render() + "\n" + doc_text[b:]


def check(doc_path: Path) -> Dict[str, str]:
    """{} se o documento está em dia; senão {"motivo": ...}."""
    try:
        t = doc_path.read_text()
        return {} if embed(t) == t else {"motivo": "o bloco do mapa está desatualizado: rode `autodev map --write`"}
    except (OSError, ValueError):
        return {"motivo": f"{doc_path} não existe ou não tem os marcadores do mapa"}
