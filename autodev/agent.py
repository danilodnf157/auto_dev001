"""Chamada ao agente (`agy`) em STREAMING: cada ferramenta que ele usa e cada mensagem chegam ao vivo (on_event).
Um turno = um processo novo, sem memória: o contexto vem do pacote."""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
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


def cooling(model: str, now: Optional[float] = None) -> float:
    """Segundos até o modelo poder ser tentado de novo (0 = livre)."""
    left = max(0.0, _COOL.get(model, 0.0) - (now or time.time()))
    if left:
        from . import pings
        if pings.recovered_since(model, _COOL_AT.get(model, 0.0)):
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


def _short(v, n: int) -> str:
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
    return s if len(s) <= n else s[:n] + "…"


def _summarize(ev: Dict) -> Optional[Dict]:
    """Evento cru do agy -> linha curta para o painel ao vivo."""
    kind = ev.get("event")
    if kind == "init":
        i = ev.get("init", {})
        return {"tipo": "inicio", "resumo": f"agente iniciado ({i.get('model')})"}
    if kind != "step_update":
        return None
    s = ev.get("step_update", {})
    st, typ = s.get("state"), s.get("step_type")
    if typ == "tool":
        info = s.get("tool_info", {}) or {}
        name = s.get("tool_name") or info.get("name") or "?"
        params = info.get("parameters", {}) or {}
        alvo = params.get("CommandLine") or params.get("Path") or params.get("AbsolutePath") or params.get("TargetFile") or params.get("Url") or params.get("Query") or params.get("DirectoryPath") or params
        if st == "ACTIVE":
            return {"tipo": "ferramenta", "ferramenta": name, "resumo": _short(alvo, 400), "estado": "rodando"}
        if st == "DONE":
            return {"tipo": "ferramenta", "ferramenta": name, "resumo": _short(alvo, 200), "estado": "feito",
                    "saida": _short(info.get("output", ""), 700), "seg": round(s.get("duration_seconds") or 0, 1)}
    if typ == "agent_response" and st == "DONE":
        u = s.get("usage") or {}
        step = int(u.get("total_tokens") or (u.get("input_tokens", 0) or 0) + (u.get("output_tokens", 0) or 0))
        return {"tipo": "pensamento", "resumo": f"modelo respondeu ({u.get('output_tokens', 0)} tokens, {round(s.get('duration_seconds') or 0, 1)}s)", "tokens": step}
    return None


def call_agy(prompt: str, cwd: Path, model: str, timeout: int = 900,
             on_event: Optional[Callable[[Dict], None]] = None) -> AgentResult:
    cmd = ["agy", "--output-format", "stream-json", "--dangerously-skip-permissions", "--model", model, "-p", prompt]
    t0 = time.time()
    last_err = ""
    for attempt in range(2):  # uma repetição só para falha transitória (rede, cota momentânea)
        if _STOP.is_set():
            return AgentResult(False, "", time.time() - t0, error="interrompido pelo usuário")
        try:
            p = subprocess.Popen(cmd, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 text=True, start_new_session=True, bufsize=1)
        except FileNotFoundError:
            return AgentResult(False, "", 0, error="comando `agy` não encontrado no PATH")
        with _LOCK:
            _ACTIVE.append(p)
        errbuf: List[str] = []
        threading.Thread(target=lambda: errbuf.append(p.stderr.read()), daemon=True).start()
        timer = threading.Timer(timeout, lambda: os.killpg(p.pid, signal.SIGKILL))
        timer.start()
        result, tools, partial = None, 0, []
        last_sig, repeats, looped = None, 0, ""
        try:
            for line in p.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if ev.get("event") == "result":
                    result = ev.get("result", {})
                s = ev.get("step_update", {})
                if s.get("text_delta"):
                    partial.append(s["text_delta"])
                if s.get("step_type") == "tool" and s.get("state") == "ACTIVE":
                    tools += 1
                brief = _summarize(ev)
                if brief and brief.get("estado") == "feito":       # VIGIA: mesmo comando, mesma saída, de novo e de novo = laço
                    sig = (brief.get("ferramenta"), brief.get("resumo"), brief.get("saida"))
                    repeats = repeats + 1 if sig == last_sig else 1
                    last_sig = sig
                    if repeats >= LOOP_LIMIT and not looped:
                        looped = f"laço detectado: {repeats}x o mesmo comando com a mesma saída ({_short(brief.get('resumo'), 90)})"
                        try:
                            os.killpg(p.pid, signal.SIGKILL)
                        except (ProcessLookupError, PermissionError):
                            pass
                if brief and on_event:
                    try:
                        on_event(brief)
                    except Exception:
                        pass
            p.wait()
        finally:
            timer.cancel()
            for pipe in (p.stdout, p.stderr):
                try:
                    pipe.close()
                except Exception:
                    pass
            with _LOCK:
                if p in _ACTIVE:
                    _ACTIVE.remove(p)
        if _STOP.is_set():
            return AgentResult(False, "".join(partial), time.time() - t0, error="interrompido pelo usuário", tools=tools)
        if looped:
            if on_event:
                on_event({"tipo": "erro", "resumo": looped})
            return AgentResult(False, "".join(partial), time.time() - t0, error=looped, tools=tools)
        err = (errbuf[0] if errbuf else "").strip()
        if time.time() - t0 >= timeout:
            return AgentResult(False, "".join(partial), time.time() - t0, error=f"timeout de {timeout}s", tools=tools)
        if result is not None:
            if result.get("status") == "SUCCESS" or (result.get("status") is None and p.returncode == 0):
                txt = (result.get("response", "") or "").strip()
                if txt and on_event:
                    try:
                        on_event({"tipo": "resposta", "resumo": txt[:1200]})
                    except Exception:
                        pass
                return AgentResult(True, result.get("response", "") or "".join(partial), time.time() - t0,
                                   (result.get("usage") or {}).get("total_tokens", 0), tools=tools)
            last_err = f"status={result.get('status')} {result.get('error', '')}"[:300]
            if classify_infra(last_err):
                if on_event:
                    on_event({"tipo": "erro", "resumo": f"{classify_infra(last_err)} indisponível em {model}: {last_err[:160]}"})
                return _quota_result(last_err, t0, "".join(partial), tools)
        else:
            last_err = (err or f"saiu sem resultado (exit {p.returncode})")[-400:]
            if classify_infra(last_err) and not looped:
                if on_event:
                    on_event({"tipo": "erro", "resumo": f"{classify_infra(last_err)} indisponível em {model}: {last_err[:160]}"})
                return _quota_result(last_err, t0, "".join(partial), tools)
        if on_event:
            on_event({"tipo": "erro", "resumo": f"falha no agente (tentativa {attempt + 1}): {last_err[:200]}"})
        time.sleep(3)
    return AgentResult(False, "", time.time() - t0, error=last_err)


# ---- política de cota: troca de modelo + espera ----
# Quando um modelo fica sem cota, o trabalho NÃO morre: tenta os reservas (Claude -> Gemini e vice-versa) e,
# se todos estiverem sem cota, espera o reset (avisando ao vivo) em vez de desistir em silêncio.
FALLBACKS: Dict[str, List[str]] = {
    "claude": ["gemini-4-neon-high", "gemini-3.8-flash-high"],
    "gemini-4": ["gemini-3.8-flash-high", "claude-sonnet-5-5-high"],
    "gemini-3": ["gemini-4-neon-high", "claude-sonnet-5-5-high"],
    "groq": ["gemini-4-neon-high", "gemini-3.8-flash-high"],
    "sense": ["gemini-4-neon-high", "gemini-3.8-flash-high"],
    "deepseek": ["gemini-4-neon-high", "gemini-3.8-flash-high"],
}
MAX_QUOTA_WAIT = 3 * 3600


def model_chain(model: str) -> List[str]:
    chain = [model]
    for prefix, alts in FALLBACKS.items():
        if model.startswith(prefix):
            chain = [model] + [m for m in alts if m != model]
            break
    from . import claudemotor, deepseekkeys, groqkeys, sensekeys  # DeepSeek (motor principal), SenseNova e Groq entram na cadeia quando o dono ligou
    chain = claudemotor.shape_chain(chain, get_context().get("phase"))      # Claude de reserva: só se o dono ligou e há teto; senão sai
    live = [m for m in chain if not cooling(m)]
    out = sensekeys.adjust_chain(groqkeys.adjust_chain(deepseekkeys.adjust_chain(live or chain)))     # todos sem cota: mantém a cadeia inteira (a política espera o reset e tenta de novo)
    from . import runopts
    return out if runopts.gemini_on() else _without_gemini(out, model, get_context().get("phase"))


def _without_gemini(chain: List[str], asked: str, phase: Optional[str]) -> List[str]:
    """Assinatura cancelada: nenhum `gemini-*` é chamado, nem como pedido nem como reserva. Porta ÚNICA de saída da cadeia: com o DeepSeek sem
    saldo, o atalho "não sobrou ninguém, devolve a cadeia toda" trazia o Gemini de volta antes de cada passo."""
    from . import claudemotor, deepseekkeys, groqkeys, sensekeys
    alive = [m for m in chain if not m.startswith("gemini")]
    if not claudemotor.is_claude(asked):
        alive.sort(key=claudemotor.is_claude)                 # o Claude entrou como reserva: continua DEPOIS dos motores baratos
    if alive:
        return alive
    if claudemotor.usable(phase)[0]:
        return [claudemotor._name(claudemotor._effort(phase))]
    out = []                                                  # todos em espera: devolve os motores ligados e a política aguarda
    for mod, prefix in ((deepseekkeys, "deepseek:"), (sensekeys, "sense:"), (groqkeys, "groq:")):
        c = mod.load()
        if c.get("enabled") and c.get("keys"):
            out.append(prefix + (c["models"]["flash"] if prefix == "deepseek:" else c["model"]))
    return out


def shown(model: str) -> str:
    """Nome para a tela ANTES da resposta: o degrau `gemini-*` da escada, com a assinatura desligada, não é quem vai responder."""
    from . import runopts
    return "" if str(model).startswith("gemini") and not runopts.gemini_on() else model


def call_model(prompt: str, cwd: Path, model: str, timeout: int = 900,
               on_event: Optional[Callable[[Dict], None]] = None) -> AgentResult:
    """`claude-*` roda no Claude Code desta máquina; `deepseek:`/`groq:`/`sense:` no laço próprio sobre a API do provedor; o resto, no `agy`."""
    if model.startswith("claude"):
        from . import claude_agent
        return claude_agent.call_claude(prompt, cwd, model, timeout, on_event)
    if model.startswith("deepseek:"):
        from . import deepseek_agent
        return deepseek_agent.call_deepseek(prompt, cwd, model, timeout, on_event)
    if model.startswith("sense:"):
        from . import sense_agent
        return sense_agent.call_sense(prompt, cwd, model, timeout, on_event)
    if model.startswith("groq:"):
        from . import groq_agent
        return groq_agent.call_groq(prompt, cwd, model, timeout, on_event)
    return call_agy(prompt, cwd, model, timeout, on_event)


def call_with_policy(prompt: str, cwd: Path, model: str, timeout: int = 900,
                     on_event: Optional[Callable[[Dict], None]] = None) -> AgentResult:
    emit = (lambda e: on_event(e) if on_event else None)
    t0 = time.time()
    _CTX.v = {**get_context(), "chars": len(prompt)}        # tamanho do pedido: trabalho pequeno vai primeiro para os motores gratuitos
    while True:
        chain, waits, last = model_chain(model), [], None
        if not chain:                                           # nenhum motor configurado/livre: é ambiente (espera), nunca culpa da tarefa
            waits, last = [300], AgentResult(False, "", 0.0, error="nenhum motor disponível agora: confira as chaves em Motores", quota=True, infra="quota")
        for i, m in enumerate(chain):
            def tag(e: Dict, _m: str = m) -> None:            # a tela mostra o modelo que de fato respondeu (não o pedido), inclusive após trocas
                if on_event:
                    on_event({**e, "modelo": e.get("modelo") or _m})
            r = call_model(prompt, cwd, m, timeout, tag if on_event else None)
            r.model = r.model or m                  # o Groq informa o modelo que de fato respondeu
            if r.quota and r.infra == "quota":
                cool(m, r.retry_after or 300)
            if m.startswith("claude"):
                from . import claudemotor
                if r.quota and r.infra == "quota":
                    claudemotor.mark_cool(min(r.retry_after or 300, COOL_MAX))
                elif r.ok:
                    claudemotor.clear_cool()
                claudemotor.note(m, r.tokens, get_context().get("phase"), r.ok)     # base do teto diário
            if r.ok or not r.quota:
                if r.ok and i > 0:
                    emit({"tipo": "cota", "resumo": f"respondeu com {m} (cota esgotada em {chain[0]})"})
                return r
            last = r
            waits.append(r.retry_after or 300)
            nxt = chain[i + 1] if i + 1 < len(chain) else None
            why = {"quota": "cota esgotada", "modelo": "modelo indisponível", "rede": "serviço/rede instável"}.get(r.infra, "indisponível")
            emit({"tipo": "cota", "resumo": f"{why} em {m}" + (f" — tentando {nxt}" if nxt else "")})
        wait = min(waits) + 5
        if _STOP.is_set() or time.time() - t0 + wait > MAX_QUOTA_WAIT:
            return last
        emit({"tipo": "cota", "resumo": f"todos os modelos indisponíveis (cota/rede) — retomo sozinho em {wait // 60}min{wait % 60:02d}s", "espera": wait})
        end = time.time() + wait
        while time.time() < end and not _STOP.is_set():
            time.sleep(min(1.0, max(0.0, end - time.time())))
        if _STOP.is_set():
            return last


# Ponto de troca para testes: o runner chama sempre `agent.run(...)`.
run: Callable[..., AgentResult] = call_with_policy
