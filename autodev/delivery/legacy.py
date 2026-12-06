"""PONTEIROS DOS CAMINHOS ANTIGOS: antes da arquitetura em camadas cada módulo era solto em `autodev/` (`autodev.runner`, `autodev.agent`...). Uma instalação em uso tem
processos vivos (trabalhadores, o app) que ainda importam pelo nome antigo; `write_shims` deixa um arquivo-ponteiro em cada caminho antigo que devolve o módulo NOVO (o mesmo
objeto: `autodev.agent is autodev.engines.agent`). São transitórios: `autodev shims --remove` os apaga quando nenhum processo antigo resta. Nunca vão para o repositório (`release` os ignora)."""
from __future__ import annotations

import importlib
import sys
import types
from pathlib import Path
from typing import Dict, List

MARKER = "AUTODEV-SHIM"

LEGACY: Dict[str, str] = {}      # nome antigo -> módulo novo
for _pkg, _names in {
    "core": "project store verify editing testcheck toolchain assets",
    "engines": "agent runopts credits keyvault pings usage modelmem",
    "engines.groq": "groqkeys groq_agent groqbrain",
    "engines.deepseek": "deepseekkeys deepseek_agent",
    "engines.sense": "sensekeys sense_agent",
    "engines.claude": "claudemotor claude_agent",
    "knowledge": "memory learning diagnose context",
    "quality": "visual probe uiquality uxaudit uxtasks invariants",
    "workflow": "requirements priority planner suggestions feedback supervisor orchestrator report blackbox runner bench",
    "delivery": "release packaging play",
}.items():
    for _n in _names.split():
        LEGACY[_n] = f"autodev.{_pkg}.{_n}"

# funções que MUDARAM de módulo na refatoração: (módulo antigo, nome) -> (módulo novo, nome). O ponteiro as encontra mesmo assim.
MOVED: Dict[tuple, tuple] = {
    ("groqkeys", "adjust_chain"): ("autodev.engines.groq.groqbrain", "adjust_chain"),
    ("groqkeys", "view"): ("autodev.engines.groq.groqbrain", "view"),
    ("claude_agent", "test_connection"): ("autodev.engines.claude.claudemotor", "test_connection"),
    ("memory", "handoff"): ("autodev.workflow.handoff", "handoff"),
    ("memory", "ledger"): ("autodev.workflow.handoff", "ledger"),
}


class _Proxy(types.ModuleType):
    """O módulo novo + as funções que mudaram de lugar. Atributos comuns vão direto ao módulo novo (mesmo estado)."""
    def __init__(self, real: types.ModuleType, extra: Dict[str, object]):
        super().__init__(real.__name__)
        object.__setattr__(self, "_real", real)
        object.__setattr__(self, "_extra", extra)

    def __getattr__(self, name: str):
        real = object.__getattribute__(self, "_real")
        if hasattr(real, name):
            return getattr(real, name)
        extra = object.__getattribute__(self, "_extra")
        if name in extra:
            return extra[name]
        raise AttributeError(name)

    def __setattr__(self, name: str, value) -> None:
        setattr(object.__getattribute__(self, "_real"), name, value)


def alias(fullname: str) -> None:
    """Chamado pelo arquivo-ponteiro: `sys.modules['autodev.agent']` passa a ser o módulo novo."""
    old = fullname.rsplit(".", 1)[-1]
    real = importlib.import_module(LEGACY[old])
    extra = {name: getattr(importlib.import_module(mod), new_name) for (o, name), (mod, new_name) in MOVED.items() if o == old}
    sys.modules[fullname] = _Proxy(real, extra) if extra else real


def is_shim(path: Path) -> bool:
    try:
        return MARKER in path.read_text()[:300]
    except OSError:
        return False


def shim_text(old: str) -> str:
    return (f'"""Ponteiro transitório: `autodev.{old}` agora é `{LEGACY[old]}` (veja ARCHITECTURE.md, "Caminhos antigos")."""\n'
            f"# {MARKER}: gerado por `autodev shims --write`; apague com `autodev shims --remove`\n"
            f"from autodev.delivery.legacy import alias as _alias\n\n_alias(__name__)\n")


def write_shims(pkg_dir: Path) -> List[str]:
    """Um ponteiro por módulo antigo, escrito por troca atômica (um processo lendo o arquivo nunca vê metade dele). Substitui o módulo antigo que ainda estiver lá."""
    done = []
    for old in sorted(LEGACY):
        target = pkg_dir / f"{old}.py"
        tmp = pkg_dir / f".{old}.shim.tmp"
        tmp.write_text(shim_text(old))
        tmp.replace(target)
        done.append(old)
    return done


def remove_shims(pkg_dir: Path) -> List[str]:
    gone = []
    for p in sorted(pkg_dir.glob("*.py")):
        if is_shim(p):
            p.unlink(); gone.append(p.stem)
    return gone
