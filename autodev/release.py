"""`autodev release`: monta a PASTA-REPOSITÓRIO do AutoDev, pronta para git, para o Netlify e para rodar em qualquer máquina.

Sai (tudo gerado por código, de novo a cada execução):
  README.md, VERSION, .gitignore, netlify.toml, bin/, autodev/ (o pacote, com os testes), docs/,
  launchers/ (Linux e Windows), site/ (página de download) e site/downloads/ (autodev-linux.tar.gz, autodev-windows.zip, SHA256SUMS.txt).
Regras por código: recusa pasta existente que não é de uma montagem anterior; varre o que vai sair atrás de chave de API e caminho pessoal e
RECUSA montar se achar (a mensagem nunca repete o segredo); pacotes reproduzíveis (mesmo conteúdo = mesmo hash).
Nada é enviado para a internet: publicar é um passo do dono (README, seção Netlify)."""
from __future__ import annotations

import gzip
import hashlib
import io
import re
import shutil
import tarfile
import time
import zipfile
from pathlib import Path
from typing import Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
MARKER = ".autodev-release"
MANAGED = ("README.md", "VERSION", "netlify.toml", ".gitignore", "bin", "autodev", "launchers", "site", "docs")
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", ".autodev", ".worktrees", "*.log")
TOP = "autodev-launcher"
EPOCH = (2026, 1, 1, 0, 0, 0)
SECRETS = {
    "chave Groq": re.compile(r"gsk_[A-Za-z0-9]{20,}"),
    "chave Anthropic": re.compile(r"sk-ant-[A-Za-z0-9_\-]{20,}"),
    "chave sk-": re.compile(r"\bsk-[A-Za-z0-9]{24,}"),
    "chave Google": re.compile(r"AIza[0-9A-Za-z_\-]{30,}"),
    "caminho pessoal": re.compile(r"/home/" r"pedro|dilis" r"gs"),
}
TEXT = {".py", ".md", ".html", ".sh", ".bat", ".toml", ".txt", ".jsonl", ".json", ".js", ".mjs", ".cjs", ".css", ".svg", ".yml", ".yaml", ""}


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


def _version(pkg: Path) -> str:
    h = hashlib.sha256()
    for f in sorted(pkg.rglob("*")):
        if f.is_file() and "__pycache__" not in f.parts and f.suffix != ".pyc":
            h.update(f.relative_to(pkg).as_posix().encode()); h.update(f.read_bytes())
    return f"{time.strftime('%Y.%m.%d')}-{h.hexdigest()[:8]}"


def _files(out: Path, win: bool) -> Dict[str, Path]:
    """arquivo (caminho dentro do pacote) -> origem."""
    m: Dict[str, Path] = {}
    for d in ("autodev", "bin", "docs"):
        for f in sorted((out / d).rglob("*")):
            if f.is_file() and "__pycache__" not in f.parts and f.suffix != ".pyc":
                m[f.relative_to(out).as_posix()] = f
    m["README.md"] = out / "README.md"; m["VERSION"] = out / "VERSION"
    if win:
        for n in ("Iniciar-AutoDev.bat", "Testar-Produtos.bat"):
            m[n] = out / "launchers" / n
        m["LEIA-ME-WINDOWS.txt"] = out / "launchers" / "LEIA-ME-WINDOWS.txt"
    else:
        for n in ("Iniciar-AutoDev.sh", "Testar-Produtos.sh", "instalar-atalho.sh"):
            m[n] = out / "launchers" / n
    return m


def _exec(rel: str, f: Path) -> bool:
    return rel.endswith(".sh") or rel.startswith("bin/") or f.stat().st_mode & 0o111 != 0 and f.suffix == ".sh"


def _tar(out: Path, dest: Path) -> None:
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.PAX_FORMAT) as t:
        for rel, f in _files(out, win=False).items():
            ti = tarfile.TarInfo(f"{TOP}/{rel}"); data = f.read_bytes()
            ti.size, ti.mtime, ti.uname, ti.gname = len(data), time.mktime(EPOCH + (0, 0, -1)), "root", "root"
            ti.mode = 0o755 if _exec(rel, f) else 0o644
            t.addfile(ti, io.BytesIO(data))
    with open(dest, "wb") as fh, gzip.GzipFile(fileobj=fh, mode="wb", mtime=0) as gz:
        gz.write(raw.getvalue())


def _zip(out: Path, dest: Path) -> None:
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        for rel, f in _files(out, win=True).items():
            zi = zipfile.ZipInfo(f"{TOP}/{rel}", EPOCH); zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = (0o755 if _exec(rel, f) else 0o644) << 16
            z.writestr(zi, f.read_bytes())


def _size(p: Path) -> str:
    n = p.stat().st_size
    return f"{n / 1024 / 1024:.1f} MB" if n >= 1024 * 1024 else f"{max(1, n // 1024)} KB"


def build(out: Path, src_root: Optional[Path] = None) -> Dict[str, str]:
    src = Path(src_root or ROOT).resolve(); out = Path(out).resolve()
    pkg = src / "autodev"
    if not (pkg / "__init__.py").exists() and not any(pkg.glob("*.py")):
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
    for n in ("COMANDOS.txt", "AGENTS.md"):
        if (src / n).exists():
            shutil.copy2(src / n, out / "docs" / n)
    (out / "launchers").mkdir()
    for f in sorted((tpl / "launchers").iterdir()):
        data = f.read_text()
        data = _crlf(data) if f.suffix in (".bat", ".txt") else data.replace("\r\n", "\n")
        (out / "launchers" / f.name).write_bytes(data.encode())
        if f.suffix == ".sh":
            (out / "launchers" / f.name).chmod(0o755)
    version = _version(out / "autodev")
    (out / "VERSION").write_text(version + "\n")
    shutil.copy2(tpl / "README.md", out / "README.md")
    shutil.copy2(tpl / "netlify.toml", out / "netlify.toml")
    shutil.copy2(tpl / "dot-gitignore", out / ".gitignore")
    (out / "site" / "downloads").mkdir(parents=True)
    dl = out / "site" / "downloads"
    _tar(out, dl / "autodev-linux.tar.gz"); _zip(out, dl / "autodev-windows.zip")
    sums = {n: hashlib.sha256((dl / n).read_bytes()).hexdigest() for n in ("autodev-linux.tar.gz", "autodev-windows.zip")}
    (dl / "SHA256SUMS.txt").write_text("".join(f"{h}  {n}\n" for n, h in sums.items()))
    html = (tpl / "site" / "index.html").read_text()
    for k, v in {"VERSION": version, "LINUX_SHA": sums["autodev-linux.tar.gz"], "WINDOWS_SHA": sums["autodev-windows.zip"],
                 "LINUX_SIZE": _size(dl / "autodev-linux.tar.gz"), "WINDOWS_SIZE": _size(dl / "autodev-windows.zip")}.items():
        html = html.replace("{{" + k + "}}", v)
    (out / "site" / "index.html").write_text(html)
    (out / MARKER).write_text("montado por `autodev release`; pode ser refeito a qualquer hora\n")
    depois = scan(out)
    if depois:
        raise ReleaseError("recusei: o resultado final tem segredo/caminho pessoal em " + "; ".join(depois[:8]))
    return {"out": str(out), "version": version, **{n: h for n, h in sums.items()}}
