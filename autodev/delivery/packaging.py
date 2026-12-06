"""Pacotes de download (Linux .tar.gz, Windows .zip) feitos A PARTIR DO PRÓPRIO REPOSITÓRIO, a cada build.

É isto que faz o link de download ser "um organismo vivo": o Netlify roda `python3 scripts/build-packages.py` em cada `git push`,
os pacotes, o SHA-256 e a versão saem do código que está no repositório naquele momento, e a página mostra os valores novos.
Nenhum pacote fica guardado no git (nunca fica velho).
Só biblioteca padrão e compatível com Python 3.8+ (a imagem de build do Netlify pode ser mais velha que a sua máquina).
Reproduzível: mesmo conteúdo + mesmo commit = mesmos bytes = mesmo hash."""
from __future__ import annotations

import gzip
import hashlib
import io
import json
import subprocess
import tarfile
import time
import zipfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple

TOP = "autodev-launcher"
EPOCH = (2026, 1, 1, 0, 0, 0)
SHARED_DIRS = ("autodev", "bin", "docs")
SHARED_FILES = ("README.md", "LICENSE")
LINUX = ("Iniciar-AutoDev.sh", "Testar-Produtos.sh", "instalar-atalho.sh")
WINDOWS = ("Iniciar-AutoDev.bat", "Testar-Produtos.bat", "LEIA-ME-WINDOWS.txt")
Entry = Tuple[str, bytes, bool]          # (caminho no pacote, conteúdo, executável?)


def _is_junk(p: Path) -> bool:
    return "__pycache__" in p.parts or p.suffix == ".pyc" or ".autodev" in p.parts


def _shared(root: Path) -> List[Entry]:
    out: List[Entry] = []
    for d in SHARED_DIRS:
        base = root / d
        if not base.is_dir():
            continue
        for f in sorted(base.rglob("*")):
            if f.is_file() and not _is_junk(f.relative_to(root)):
                rel = f.relative_to(root).as_posix()
                out.append((rel, f.read_bytes(), rel.startswith("bin/") or rel.endswith(".sh")))
    for n in SHARED_FILES:
        if (root / n).is_file():
            out.append((n, (root / n).read_bytes(), False))
    return out


def _launchers(root: Path, names) -> List[Entry]:
    return [(n, (root / "launchers" / n).read_bytes(), n.endswith(".sh")) for n in names if (root / "launchers" / n).is_file()]


def _commit_date(root: Path) -> str:
    try:
        r = subprocess.run(["git", "-C", str(root), "log", "-1", "--format=%cs"], capture_output=True, text=True, timeout=10)
        d = r.stdout.strip()
        if r.returncode == 0 and len(d) == 10:
            return d.replace("-", ".")
    except (OSError, subprocess.SubprocessError):
        pass
    return time.strftime("%Y.%m.%d")


def version(root: Path) -> str:
    """AAAA.MM.DD (data do último commit) + 8 letras do conteúdo de TUDO que vai nos pacotes."""
    h = hashlib.sha256()
    for name, data, ex in sorted(_shared(root) + _launchers(root, LINUX + WINDOWS)):
        h.update(name.encode()); h.update(b"\0"); h.update(data); h.update(b"\1" if ex else b"\0")
    return f"{_commit_date(root)}-{h.hexdigest()[:8]}"


def _tar(entries: List[Entry], dest: Path) -> None:
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.PAX_FORMAT) as t:
        for name, data, ex in entries:
            ti = tarfile.TarInfo(f"{TOP}/{name}")
            ti.size, ti.mtime, ti.uname, ti.gname, ti.mode = len(data), time.mktime(EPOCH + (0, 0, -1)), "root", "root", 0o755 if ex else 0o644
            t.addfile(ti, io.BytesIO(data))
    with open(str(dest), "wb") as fh:
        with gzip.GzipFile(fileobj=fh, mode="wb", mtime=0) as gz:
            gz.write(raw.getvalue())


def _zip(entries: List[Entry], dest: Path) -> None:
    with zipfile.ZipFile(str(dest), "w", zipfile.ZIP_DEFLATED) as z:
        for name, data, ex in entries:
            zi = zipfile.ZipInfo(f"{TOP}/{name}", EPOCH)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = (0o755 if ex else 0o644) << 16
            z.writestr(zi, data)


def _size(n: int) -> str:
    return f"{n / 1024 / 1024:.1f} MB" if n >= 1024 * 1024 else f"{max(1, n // 1024)} KB"


def build(root: Path, dest: Path) -> Dict:
    """Gera dest/autodev-linux.tar.gz, dest/autodev-windows.zip, dest/SHA256SUMS.txt e dest/meta.json. Devolve o meta."""
    root, dest = Path(root).resolve(), Path(dest).resolve()
    if not (root / "autodev" / "cli.py").is_file():
        raise SystemExit(f"não achei autodev/cli.py em {root}")
    ver = version(root)
    dest.mkdir(parents=True, exist_ok=True)
    vfile: Entry = ("VERSION", (ver + "\n").encode(), False)
    shared = _shared(root)
    _tar(shared + _launchers(root, LINUX) + [vfile], dest / "autodev-linux.tar.gz")
    _zip(shared + _launchers(root, WINDOWS) + [vfile], dest / "autodev-windows.zip")
    files = {}
    for n in ("autodev-linux.tar.gz", "autodev-windows.zip"):
        b = (dest / n).read_bytes()
        files[n] = {"sha256": hashlib.sha256(b).hexdigest(), "bytes": len(b), "size": _size(len(b))}
    (dest / "SHA256SUMS.txt").write_text("".join(f"{v['sha256']}  {n}\n" for n, v in files.items()))
    meta = {"version": ver, "files": files}
    (dest / "meta.json").write_text(json.dumps(meta, indent=1) + "\n")
    return meta
