"""CLAUDE COMO MOTOR OPCIONAL — desligado por padrão; ligado, entra só onde cada token dele rende mais, com teto diário MEDIDO.
Quem responde é o Claude Code desta máquina (`claude_agent.py`: assinatura logada ou chave de API), não o `agy`.

Por que assim (números reais do gamecraft): ~2/3 dos tokens são tarefas de teste e código que um modelo barato resolve de primeira (o Gemini Flash
passou 106 de 118 tentativas de código); o Claude Sonnet foi bem em poucas chamadas (código 1/1, pesquisa 10/10) mas cada turno custa ~100 mil tokens.
Então ele NÃO vai na frente de tudo. Cinco regras, todas por código:

  1. DESLIGADO = zero Claude: nenhuma cadeia de modelos (plano, código, reserva) o inclui e nenhum token dele é gasto.
  2. LIGADO, modo "economia" (recomendado): o Claude entra (a) em JULGAMENTO de alto valor e contexto pequeno — avaliar requisitos e triar falhas —
     e (b) como SEGUNDO degrau do código, só depois que o Gemini Flash falhou nas 2 tentativas dele (escalada, nunca na frente).
     Modo "forte": também vai primeiro no código (build/repair) e usa esforço alto em avaliar/triar. Teste e pesquisa nunca ficam com ele.
  3. ESFORÇO MENOR: `medium` em tudo (modelo `claude-sonnet-5-5-medium`); `high` só em avaliar/triar no modo forte. Opus nunca.
  4. TETO DIÁRIO: tokens novos do Claude nas últimas 24 h (medidos pelo Claude Code, gravados em `~/.autodev/claude_use.jsonl`). Estourou o teto
     (ou restam menos que MIN_CALL) = o Claude sai de todas as cadeias até a janela andar; o trabalho segue com os outros motores, sem esperar.
  5. MEDIDO: cada tentativa vira veredito no livro-razão (`routing.json`, motor `claude`). Com 6+ amostras numa fase e acerto abaixo de 25%
     ele sai dela por 24 h — não adianta pagar caro por quem não resolve."""
from __future__ import annotations

import json
import time
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from autodev.core.project import home

MODES = ("economia", "forte")
DEFAULT = {"enabled": False, "mode": "economia", "daily_cap": 1_200_000}
CAP_MIN, CAP_MAX = 100_000, 1_000_000_000
MIN_CALL = 60_000            # restando menos que isso, uma chamada típica (~100 mil) não cabe: nem tenta
WINDOW = 86400
BASE = "claude-sonnet-5-5"
STRATEGIC = ("assess_turn", "triage_turn")
EXECUTORS = ("builder", "repairer")
MIN_SAMPLES, RETIRE_BELOW, RETRY_AFTER = 6, 0.25, 24 * 3600
SAFE_STRONG = "gemini-4-neon-high"          # no lugar do Claude quando ele está fora


def cfg_file() -> Path:
    return home() / "claude.json"


def use_file() -> Path:
    return home() / "claude_use.jsonl"


def cool_file() -> Path:
    return home() / "claude_cool.json"


def mark_cool(seconds: float) -> None:
    """O trabalhador viu 429 do Claude: grava até quando, para a TELA (o app é outro processo e não enxerga a memória do trabalhador)."""
    try:
        cool_file().parent.mkdir(parents=True, exist_ok=True)
        cool_file().write_text(json.dumps({"until": time.time() + seconds}))
    except OSError:
        pass


def clear_cool() -> None:
    try:
        cool_file().unlink()
    except OSError:
        pass


def cool_left(now: Optional[float] = None) -> float:
    try:
        return max(0.0, float(json.loads(cool_file().read_text()).get("until", 0)) - (now or time.time()))
    except (OSError, ValueError, TypeError):
        return 0.0


def is_claude(model: Optional[str]) -> bool:
    return bool(model) and str(model).startswith("claude")


def load() -> Dict[str, Any]:
    try:
        d = json.loads(cfg_file().read_text())
    except (OSError, ValueError):
        d = {}
    d = d if isinstance(d, dict) else {}
    out = {**DEFAULT, **{k: d[k] for k in DEFAULT if k in d}}
    out["enabled"] = bool(out["enabled"])
    out["mode"] = out["mode"] if out["mode"] in MODES else DEFAULT["mode"]
    try:
        out["daily_cap"] = int(out["daily_cap"])
    except (TypeError, ValueError):
        out["daily_cap"] = DEFAULT["daily_cap"]
    return out


def set_options(enabled: Optional[bool] = None, mode: Optional[str] = None, daily_cap: Optional[int] = None) -> Dict[str, Any]:
    d = load()
    if enabled is not None:
        d["enabled"] = bool(enabled)
    if mode is not None:
        if mode not in MODES:
            raise ValueError("modo deve ser economia ou forte")
        d["mode"] = mode
    if daily_cap is not None:
        n = int(daily_cap)
        if not (CAP_MIN <= n <= CAP_MAX):
            raise ValueError(f"teto fora do razoável (entre {CAP_MIN:,} e {CAP_MAX:,} tokens por dia)".replace(",", "."))
        d["daily_cap"] = n
    cfg_file().parent.mkdir(parents=True, exist_ok=True)
    cfg_file().write_text(json.dumps(d))
    if enabled:
        from autodev.engines import base
        base.clear_cooling("claude")        # ligar de novo = tentar de novo, mesmo que antes tenha dado 429
        clear_cool()
        from autodev.engines.claude import claude_agent
        claude_agent.clear_broken()
    return d


# ---------------- consumo medido ----------------
def note(model: str, tokens: int, phase: Optional[str], ok: bool) -> None:
    """Chamado a cada resposta de um modelo Claude (qualquer fase): é a base do teto diário."""
    if not is_claude(model):
        return
    try:
        f = use_file()
        f.parent.mkdir(parents=True, exist_ok=True)
        with f.open("a") as fh:
            fh.write(json.dumps({"t": round(time.time(), 1), "tokens": int(tokens or 0), "phase": phase or "?", "model": model, "ok": bool(ok)}) + "\n")
        if f.stat().st_size > 400_000:                       # poda: guarda só as últimas 48 h
            keep = [ln for ln in f.read_text().splitlines() if _t(ln) > time.time() - 2 * WINDOW]
            f.write_text("\n".join(keep) + "\n")
    except OSError:
        pass


def _t(line: str) -> float:
    try:
        return float(json.loads(line).get("t", 0))
    except ValueError:
        return 0.0


def usage(now: Optional[float] = None) -> Dict[str, Any]:
    now = now or time.time()
    total, by_phase = 0, {}
    try:
        for ln in use_file().read_text().splitlines():
            try:
                e = json.loads(ln)
            except ValueError:
                continue
            if now - float(e.get("t", 0)) < WINDOW:
                total += int(e.get("tokens") or 0)
                by_phase[e.get("phase", "?")] = by_phase.get(e.get("phase", "?"), 0) + int(e.get("tokens") or 0)
    except OSError:
        pass
    return {"total": total, "by_phase": by_phase}


# ---------------- decisão: o Claude entra agora? ----------------
def worth(phase: Optional[str], now: Optional[float] = None) -> bool:
    """O livro-razão mostra que ele resolve nesta fase? (sem amostra suficiente = sim, dá o benefício da dúvida)"""
    if not phase:
        return True
    from autodev.engines.groq import groqbrain
    now = now or time.time()
    n, rate, t = groqbrain._rate(groqbrain._led(), phase, "claude")
    if n < MIN_SAMPLES or rate >= RETIRE_BELOW:
        return True
    return now - t > RETRY_AFTER            # reprovado: só volta a ser testado depois de 24 h


def usable(phase: Optional[str] = None, now: Optional[float] = None) -> Tuple[bool, str]:
    c = load()
    if not c["enabled"]:
        return False, "desligado"
    from autodev.engines.claude import claude_agent
    if claude_agent.broken(now):
        return False, "conta recusada (teste a conexão)"
    left = c["daily_cap"] - usage(now)["total"]
    if left < MIN_CALL:
        return False, "teto diário atingido"
    if phase in EXECUTORS and not worth(phase, now):
        return False, f"não resolveu em {phase} nas últimas tentativas"
    return True, ""


def _name(effort: str) -> str:
    return f"{BASE}-{effort}"


def _effort(phase: Optional[str]) -> str:
    return "high" if (load()["mode"] == "forte" and phase in STRATEGIC) else "medium"


def _drop(models: List[str]) -> List[str]:
    out = [m for m in models if not is_claude(m)]
    return out or [SAFE_STRONG]


def model_for(cfg_model: str, label: str) -> str:
    """Modelo do planejador/avaliador/triador. Desligado: o forte do Gemini. Ligado: Claude só em avaliar/triar (julgamento caro e
    de contexto pequeno); planejar (contexto enorme, lê o repositório todo) fica com o Gemini e o Claude vai só de reserva."""
    if not is_claude(cfg_model):
        return cfg_model
    ok, _ = usable(label)
    if not ok:
        return SAFE_STRONG
    if label in STRATEGIC:
        return _name(_effort(label))
    return SAFE_STRONG if load()["mode"] == "economia" else _name("medium")


def shape_chain(chain: List[str], phase: Optional[str]) -> List[str]:
    """Cadeia de reservas montada por `agent.model_chain`. O modelo pedido (primeiro) é respeitado; os Claude que entraram como RESERVA
    saem se ele está desligado/sem teto, e ficam no esforço certo se está ligado."""
    if len(chain) < 2:
        return chain
    ok, _ = usable(phase)
    rest = [m for m in chain[1:] if not is_claude(m)]
    if not ok:
        return [chain[0]] + rest
    return [chain[0]] + [(_name(_effort(phase)) if is_claude(m) else m) for m in chain[1:]]


def ladder(models: List[str], key: str, pinned: bool = False) -> List[str]:
    """Degraus de modelo (cada um tem `attempts_per_model` tentativas) para a fase `key` (test|build|research...). `pinned` = tarefa fixou os seus."""
    base = [m for m in models if not is_claude(m)]
    ok, _ = usable("builder" if key == "build" else key)
    if pinned:
        return list(models) if ok else (base or [SAFE_STRONG])
    if not ok or key != "build" or not base:
        return base or [SAFE_STRONG]
    c = _name("medium")
    return [c] + base if load()["mode"] == "forte" else [base[0], c] + base[1:]


# ---------------- tela ----------------
def summary(now: Optional[float] = None) -> Dict[str, Any]:
    from autodev.engines import base
    from autodev.engines.claude import claude_agent
    from autodev.engines.groq import groqbrain
    now = now or time.time()
    c, u = load(), usage(now)
    ok, why = usable(None, now)
    cool = max([cool_left(now)] + [base.cooling(m, now) for m in (_name("high"), _name("medium"), _name("low"))])
    led = groqbrain._led()
    phases = {}
    for ph in EXECUTORS + ("tester",):
        nc, rc, _ = groqbrain._rate(led, ph, "claude")
        phases[ph] = {"claude": [round(rc * nc), nc], "usa": worth(ph, now)}
    if not c["enabled"]:
        estado = "desligado: nenhum token do Claude é gasto"
    elif cool > 0:
        estado = f"limite do plano atingido (volta em ~{int(cool // 3600)}h{int(cool % 3600 // 60):02d}); o trabalho segue com os outros motores"
    elif not ok:
        estado = f"fora das cadeias: {why}"
    else:
        estado = "ligado" + (": avalia e tria; no código só entra se o motor barato falhar" if c["mode"] == "economia" else ": vai na frente no código e avalia com esforço alto")
    return {**c, "usado_24h": u["total"], "restante": max(0, c["daily_cap"] - u["total"]), "por_fase": u["by_phase"], "estado": estado,
            "ativo": bool(c["enabled"] and ok and cool <= 0), "sem_cota_s": int(cool), "fases": phases, "min_call": MIN_CALL,
            "modelo": BASE, "conexao": claude_agent.view(now)}


# ---------------- testar conexão ----------------
def test_connection(model: str = "claude-sonnet-5-5-low", timeout: int = 90) -> Dict[str, Any]:
    """Chamada mínima de verdade (poucos mil tokens), sem ferramentas, numa pasta vazia. Devolve o erro real quando falha."""
    from autodev.engines.claude import claude_agent
    if not claude_agent.cli_path():
        return {"ok": False, "erro": "o Claude Code (comando `claude`) não está instalado nesta máquina", "ms": 0, "tokens": 0, "quota": False, "retry_after": 0}
    with tempfile.TemporaryDirectory(prefix="autodev-claude-") as d:
        r = claude_agent.call_claude("Responda apenas: ok", Path(d), model, timeout, tools="", system="Responda em uma palavra.")
    note(model, r.tokens, "teste", r.ok)
    return {"ok": r.ok, "erro": "" if r.ok else r.error, "ms": int(r.seconds * 1000), "tokens": r.tokens, "quota": r.infra == "quota",
            "retry_after": r.retry_after, "modelo": claude_agent.split_model(model)[0]}
