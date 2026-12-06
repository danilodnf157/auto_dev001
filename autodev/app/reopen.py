"""O CONTRATO DE "REABRIR APP": a trava do pedido (só a tela do próprio app), a marca da execução (`STARTED`, que a tela espera mudar) e o comando que
relança o app do jeito que estava. Sozinho para que `routes` e `lifecycle` o usem sem se importarem."""
from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import List


REOPEN_INTENT = "reopen-app"  # cabeçalho que só a tela do próprio app manda (outra página, em outro site, não consegue reiniciar o app)


STARTED = time.time()         # marca desta execução: a tela espera ela MUDAR para saber que o app novo subiu


def relaunch_argv(port: int, auto: bool, root: Path) -> List[str]:
    """Comando que recoloca o app de pé do jeito que estava: mesma porta (a aba aberta reconecta sozinha), mesma raiz, sem abrir outra aba."""
    return [sys.executable, "-m", "autodev.cli", "app", "--port", str(port), "--no-browser", "--root", str(root)] + ([] if auto else ["--no-auto"])


def reopen_allowed(host: str, intent: str, port: int) -> bool:
    return intent == REOPEN_INTENT and (host or "").lower() in (f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}")
