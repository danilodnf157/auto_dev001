"""Constantes e utilitários do app que todos os módulos de `app` usam (posição dos arquivos, processo vivo?, leitura incremental de log)."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional, Tuple

from autodev.paths import PKG_DIR, REPO_ROOT, TEMPLATES

ROOT = REPO_ROOT
PKG_PARENT = ROOT      # pasta que contém o pacote `autodev` (os projetos podem estar em outra raiz)
UI_DIR = PKG_DIR / "app" / "ui"
UI = UI_DIR / "index.html"
WIDGET = TEMPLATES / "feedback" / "autodev-feedback.js"


def _alive(pid: Optional[int]) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
        stat = Path(f"/proc/{pid}/stat").read_text().split(")")[-1].split()[0]
        return stat != "Z"
    except (ProcessLookupError, PermissionError, FileNotFoundError, OSError):
        return False


def _read_from(path: Path, offset: int, first_tail: int = 60000, cap: int = 400000) -> Tuple[str, int]:
    """Lê o arquivo a partir de um offset (só linhas completas). offset<0 = só o final."""
    if not path.exists():
        return "", 0
    size = path.stat().st_size
    with path.open("rb") as f:
        if offset < 0:
            offset = max(0, size - first_tail)
            f.seek(offset)
            if offset:
                f.readline()
                offset = f.tell()
        else:
            offset = min(offset, size)
            f.seek(offset)
        data = f.read(cap)
    cut = data.rfind(b"\n") + 1
    return data[:cut].decode("utf-8", "replace"), offset + cut
