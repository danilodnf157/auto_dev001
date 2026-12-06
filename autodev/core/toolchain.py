"""FERRAMENTAS DO AMBIENTE: o app aberto pelo ícone não lê o `.bashrc`, então enxerga o `node` velho do sistema e não o do nvm.

Caso real (29/11/2026): o app via o Node 12; toda suíte "já falhava antes da tarefa" com `node: bad option: --test`, tarefas caíam em série e
a triagem gastava modelo pago num problema que era só de PATH. Regra por código: se o `node` do PATH é velho (sem `node --test`) e há um novo
instalado pelo nvm, a pasta dele entra na frente do PATH do processo (e dos filhos). Nada muda no sistema."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import MutableMapping, Optional, Tuple

MIN_NODE = (18, 0, 0)          # primeiro com `node --test` estável


def _version(text: str) -> Tuple[int, int, int]:
    m = re.search(r"v?(\d+)\.(\d+)\.(\d+)", text or "")
    return (int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else (0, 0, 0)


def _node_version(exe: Optional[str]) -> Tuple[int, int, int]:
    if not exe:
        return (0, 0, 0)
    try:
        return _version(subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=10).stdout)
    except (OSError, subprocess.SubprocessError):
        return (0, 0, 0)


def ensure_node(env: Optional[MutableMapping[str, str]] = None) -> Optional[str]:
    """Devolve a pasta posta na frente do PATH, ou None se não precisou (ou não há Node novo instalado)."""
    env = os.environ if env is None else env
    if _node_version(shutil.which("node", path=env.get("PATH", ""))) >= MIN_NODE:
        return None
    nvm = Path(env.get("NVM_DIR") or Path(env.get("HOME") or Path.home()) / ".nvm")
    found = sorted((_version(d.name), d / "bin") for d in (nvm / "versions" / "node").glob("v*") if (d / "bin" / "node").exists())
    found = [f for f in found if f[0] >= MIN_NODE]
    if not found:
        return None
    try:                                                        # o `nvm alias default` é o Node que o dono usa no terminal
        alias = (nvm / "alias" / "default").read_text().strip().lstrip("v")
    except OSError:
        alias = ""
    chosen = [f for f in found if re.fullmatch(r"\d+(\.\d+){0,2}", alias) and (".".join(map(str, f[0])) + ".").startswith(alias + ".")]
    best = str((chosen or found)[-1][1])
    env["PATH"] = best + os.pathsep + env.get("PATH", "")
    return best
