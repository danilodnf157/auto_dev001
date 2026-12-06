"""OPÇÕES DE EXECUÇÃO (globais): "continuar sem parar até a cota acabar".
Padrão: o trabalhador respeita um teto generoso (250 turnos / 6 h). Com `unlimited`, não há teto de turnos nem de tempo: ele só para quando
termina, quando não avança em 2 rodadas, quando o dono manda parar ou quando TODOS os motores ficam sem cota (e o tempo de espera passa de 3 h).
Vale para os trabalhadores que iniciarem depois da mudança (o que já está rodando mantém o teto com que nasceu)."""
from __future__ import annotations

import json
from typing import List

from autodev.core.project import home

DEFAULT_ARGS = ["--max-turns", "250", "--hours", "6"]
UNLIMITED_ARGS = ["--max-turns", "1000000"]


def _file():
    return home() / "run.json"


def unlimited() -> bool:
    try:
        return bool(json.loads(_file().read_text()).get("unlimited", False))
    except (OSError, ValueError, AttributeError):
        return False


def _read() -> dict:
    try:
        d = json.loads(_file().read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(**kv) -> None:
    _file().parent.mkdir(parents=True, exist_ok=True)
    _file().write_text(json.dumps({**_read(), **kv}))


def set_unlimited(on: bool) -> bool:
    _write(unlimited=bool(on))
    return bool(on)


def autopilot() -> bool:
    """Piloto automático (autodev/workflow/supervisor.py): retoma e reinicia sozinho. LIGADO por padrão: a ideia é não depender de clique."""
    return bool(_read().get("autopilot", True))


def set_autopilot(on: bool) -> bool:
    _write(autopilot=bool(on))
    return bool(on)


def gemini_on() -> bool:
    """Assinatura do Gemini em uso? Desligado: nenhum modelo `gemini-*` entra em cadeia, ping ou alerta (a assinatura foi cancelada)."""
    return bool(_read().get("gemini", True))


def set_gemini(on: bool) -> bool:
    _write(gemini=bool(on))
    return bool(on)


def budget_args() -> List[str]:
    return list(UNLIMITED_ARGS if unlimited() else DEFAULT_ARGS)
