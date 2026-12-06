"""`autodev release`: monta a PASTA-REPOSITÓRIO do AutoDev, pronta para git, para o Netlify e para rodar em qualquer máquina.

Sai (tudo gerado por código, de novo a cada execução): README, LICENSE, CONTRIBUTING, CODE_OF_CONDUCT, SECURITY, .env.example, .gitignore,
.github/ (modelos de issue/PR e testes automáticos), bin/, autodev/ (o programa, com os testes), docs/, launchers/ (Linux e Windows),
site/ (fonte da página: início, manual, comunidade), scripts/ (gera pacotes e site) e netlify.toml.
NÃO sai nenhum pacote pronto: o Netlify (ou `python3 scripts/build-packages.py && node scripts/build-site.mjs`) gera os pacotes, a versão e os
hashes a partir do repositório a cada build, então o link de download nunca fica velho.
Regras por código: recusa pasta existente que não é de uma montagem anterior; varre o que vai sair atrás de chave de API e caminho pessoal e
RECUSA montar se achar (a mensagem nunca repete o segredo). Nada é enviado para a internet: publicar é um passo do dono."""
from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Dict, List, Optional

from autodev.paths import REPO_ROOT as ROOT
MARKER = ".autodev-release"
MANAGED = ("README.md", "VERSION", "LICENSE", "CONTRIBUTING.md", "CODE_OF_CONDUCT.md", "SECURITY.md", ".env.example", "netlify.toml", ".gitignore", ".github",
           "bin", "autodev", "launchers", "site", "docs", "scripts", "build", "dist")
_PATTERNS = shutil.ignore_patterns("__pycache__", "*.pyc", ".autodev", ".worktrees", "*.log")


def IGNORE(directory, names):
    """Padrões fixos + os ponteiros transitórios dos caminhos antigos (nunca vão para o repositório)."""
    from autodev.delivery import legacy
    skip = set(_PATTERNS(directory, names))
    skip |= {n for n in names if n.endswith(".py") and legacy.is_shim(Path(directory) / n)}
    skip |= {n for n in names if n.startswith(".") and (n.endswith(".old") or n.endswith(".tmp"))}
    return skip
SECRETS = {
    "chave Groq": re.compile(r"gsk_[A-Za-z0-9]{20,}"),
    "chave Anthropic": re.compile(r"sk-ant-[A-Za-z0-9_\-]{20,}"),
    "chave sk-": re.compile(r"\bsk-[A-Za-z0-9]{24,}"),
    "chave Google": re.compile(r"AIza[0-9A-Za-z_\-]{30,}"),
    "caminho pessoal": re.compile(r"/home/" r"pedro|dilis" r"gs"),
}
TEXT = {".example", ".mjs", ".py", ".md", ".html", ".sh", ".bat", ".toml", ".txt", ".jsonl", ".json", ".js", ".mjs", ".cjs", ".css", ".svg", ".yml", ".yaml", ""}


class ReleaseError(Exception):
    pass


def scan(base: Path) -> List[str]:
    """Achados como 'arquivo: tipo' (nunca o trecho do segredo)."""
    out = []
    for f in sorted(base.rglob("*")):
        if not f.is_file() or f.suffix.lower() not in TEXT or "__pycache__" in f.parts or ".git" in f.parts:
            continue
        try:
            t = f.read_text(errors="ignore")
        except OSError:
            continue
        for nome, rx in SECRETS.items():
            if rx.search(t):
                out.append(f"{f.relative_to(base)}: {nome}")
    return out


def _crlf(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\n", "\r\n")


def build(out: Path, src_root: Optional[Path] = None) -> Dict[str, str]:
    from autodev.delivery import packaging
    src = Path(src_root or ROOT).resolve(); out = Path(out).resolve()
    pkg = src / "autodev"
    if not pkg.is_dir() or not any(pkg.rglob("*.py")):
        raise ReleaseError(f"não achei o pacote autodev em {src}")
    achados = scan(pkg)
    if achados:
        raise ReleaseError("recusei montar: achei segredo/caminho pessoal em " + "; ".join(achados[:8]))
    if out.exists() and any(out.iterdir()) and not (out / MARKER).exists() and {p.name for p in out.iterdir()} - {".git"}:
        raise ReleaseError(f"{out} já existe e não é uma montagem do AutoDev (nada foi apagado). Escolha outra pasta.")
    tpl = pkg / "templates" / "release"
    if not tpl.is_dir():
        raise ReleaseError(f"faltam os modelos em {tpl}")
    out.mkdir(parents=True, exist_ok=True)
    for name in MANAGED:                                    # só o que é nosso; .git e o resto ficam
        p = out / name
        shutil.rmtree(p) if p.is_dir() else p.unlink(missing_ok=True)
    shutil.copytree(pkg, out / "autodev", ignore=IGNORE)
    (out / "bin").mkdir()
    for n in ("autodev", "autodev-app"):
        shutil.copy2(src / "bin" / n, out / "bin" / n); (out / "bin" / n).chmod(0o755)
    (out / "docs").mkdir()
    for n in ("COMANDOS.txt", "AGENTS.md", "ARCHITECTURE.md"):
        origem = next((c for c in (src / n, src / "docs" / n) if c.exists()), None)      # no workspace na raiz; no repositório já montado em docs/
        if origem:
            shutil.copy2(origem, out / "docs" / n)
    (out / "launchers").mkdir()
    for f in sorted((tpl / "launchers").iterdir()):
        data = f.read_text()
        data = _crlf(data) if f.suffix in (".bat", ".txt") else data.replace("\r\n", "\n")
        (out / "launchers" / f.name).write_bytes(data.encode())
        if f.suffix == ".sh":
            (out / "launchers" / f.name).chmod(0o755)
    shutil.copytree(tpl / "site", out / "site")
    shutil.copytree(tpl / "scripts", out / "scripts")
    shutil.copytree(tpl / "github", out / ".github")
    for f in sorted((tpl / "root").iterdir()):
        shutil.copy2(f, out / f.name)
    shutil.copy2(tpl / "README.md", out / "README.md")
    shutil.copy2(tpl / "netlify.toml", out / "netlify.toml")
    shutil.copy2(tpl / ".env.example", out / ".env.example")
    shutil.copy2(tpl / "dot-gitignore", out / ".gitignore")
    (out / "scripts" / "build-packages.py").chmod(0o755)
    (out / MARKER).write_text("montado por `autodev release`; pode ser refeito a qualquer hora\n")
    depois = scan(out)
    if depois:
        raise ReleaseError("recusei: o resultado final tem segredo/caminho pessoal em " + "; ".join(depois[:8]))
    return {"out": str(out), "version": packaging.version(out)}
