"""Base comum dos motores: o resultado de uma chamada (`AgentResult`), a classificação de falha de infraestrutura (cota/modelo/rede),
o contexto da chamada em curso, o esfriamento de modelos sem cota e o `kill_all`. Todo motor (agy, Groq, DeepSeek, SenseNova, Claude) depende
SÓ deste arquivo — quem decide qual motor chamar é `agent.py`, que depende dos motores (por isso a base fica separada: sem ciclo)."""
from __future__ import annotations

import os
import re
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional


@dataclass
class AgentResult:
    ok: bool
    text: str
    seconds: float
    tokens: int = 0
    error: str = ""
    tools: int = 0
    quota: bool = False        # falhou por cota/limite de uso (não adianta repetir já)
    retry_after: int = 0       # segundos até a cota voltar, quando o provedor diz
    model: str = ""            # modelo que de fato respondeu (pode ser um reserva)
    infra: str = ""            # quota | modelo | rede: falha de infraestrutura (a tarefa não tem culpa)
    cost: float = 0.0          # US$ gastos (provedores pagos por token, como o DeepSeek)


_ACTIVE: List[subprocess.Popen] = []
_LOCK = threading.Lock()
LOOP_LIMIT = 5              # repetições idênticas (comando+saída) seguidas que o vigia tolera
_STOP = threading.Event()   # ligado por kill_all(): nenhum agente novo nasce depois de "Parar"


QUOTA_RE = re.compile(r"quota|rate.?limit|resource.?exhausted|too many requests|\b429\b|usage limit|exceeded your", re.I)
# Falhas de INFRAESTRUTURA (não são culpa da tarefa): modelo momentaneamente "desconhecido", serviço fora, rede. Nunca contam como falha da tarefa.
MODEL_RE = re.compile(r"invalid model selection|not recognized as a known model|model .{0,60}(not found|not available|unavailable)", re.I)
NET_RE = re.compile(r"authentication failed or timed out|overloaded|service unavailable|\b50[234]\b|ECONNRESET|ETIMEDOUT|ENOTFOUND|EAI_AGAIN|temporar|try again later|connection (reset|refused|closed)", re.I)


def classify_infra(text: str) -> str:
    """'quota' | 'modelo' | 'rede' | '' — por que não adianta repetir já."""
    if QUOTA_RE.search(text or ""):
        return "quota"
    if MODEL_RE.search(text or ""):
        return "modelo"
    if NET_RE.search(text or ""):
        return "rede"
    return ""


def retry_after_seconds(text: str) -> int:
    """'Resets in 4m10s' / 'retry in 30s' / 'in 1h 5m' -> segundos (0 se não houver)."""
    m = re.search(r"(?:resets?|retry|try again|available)[^0-9]{0,20}((?:\d+\s*[hms]\s*)+)", text or "", re.I)
    if not m:
        return 0
    mult = {"h": 3600, "m": 60, "s": 1}
    return sum(int(n) * mult[u.lower()] for n, u in re.findall(r"(\d+)\s*([hms])", m.group(1), re.I))


_DEFAULT_WAIT = {"quota": 300, "modelo": 60, "rede": 30}


def _quota_result(msg: str, t0: float, partial: str = "", tools: int = 0) -> "AgentResult":
    kind = classify_infra(msg) or "quota"
    return AgentResult(False, partial, time.time() - t0, error=msg, tools=tools, quota=True, infra=kind,
                       retry_after=retry_after_seconds(msg) or _DEFAULT_WAIT[kind])


_CTX = threading.local()


def set_context(phase: Optional[str] = None, attempt: int = 1, task: Optional[str] = None, gate: Optional[Callable] = None) -> None:
    """O runner diz em que fase/tentativa está: a política de modelos usa isso (ex.: o Groq só vai na frente nas primeiras tentativas)."""
    _CTX.v = {"phase": phase, "attempt": attempt, "task": task, "gate": gate}      # gate: conferência do "terminei" (groq_agent._loop)


def clear_context() -> None:
    _CTX.v = {}


def get_context() -> Dict:
    return getattr(_CTX, "v", {}) or {}


# Modelo SEM COTA não é chamado de novo até o reset que o provedor informou (antes: toda chamada tentava o Claude, levava 429 e só então caía no
# Gemini — uma chamada de rede perdida por turno). Só em memória: cada trabalhador reaprende no 1º 429; testes não vazam estado.
_COOL: Dict[str, float] = {}
_COOL_AT: Dict[str, float] = {}      # quando cada espera começou: um ping posterior que deu ok (pings.py) solta o modelo na hora
COOL_MAX = 24 * 3600            # no máximo 1 dia sem tentar: se o aviso estava errado, o modelo é re-testado


def cool(model: str, seconds: float) -> None:
    _COOL[model] = time.time() + min(max(float(seconds), 30.0), COOL_MAX)
    _COOL_AT[model] = time.time()


recovery_probe: Optional[Callable[[str, float], bool]] = None   # preenchido por agent.py com pings.recovered_since (a base não conhece o ping)


def cooling(model: str, now: Optional[float] = None) -> float:
    """Segundos até o modelo poder ser tentado de novo (0 = livre)."""
    left = max(0.0, _COOL.get(model, 0.0) - (now or time.time()))
    if left and recovery_probe and recovery_probe(model, _COOL_AT.get(model, 0.0)):   # um ping que deu ok solta o modelo na hora
        _COOL.pop(model, None)
        return 0.0
    return left


def clear_cooling(prefix: str = "") -> None:
    for m in [m for m in _COOL if m.startswith(prefix)]:
        _COOL.pop(m, None)
        _COOL_AT.pop(m, None)


def reset() -> None:
    _STOP.clear()
    _COOL.clear()
    _COOL_AT.clear()


def kill_all() -> None:
    """Mata os agentes em andamento (usado ao parar o run: eles rodam em sessão própria e ficariam órfãos)."""
    _STOP.set()
    with _LOCK:
        procs = list(_ACTIVE)
    for p in procs:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
