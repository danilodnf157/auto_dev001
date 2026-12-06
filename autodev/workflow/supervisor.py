"""PILOTO AUTOMÁTICO — o AutoDev se retoma sozinho; o dono só é chamado quando reiniciar não adianta.

Antes, quando o trabalho parava (teto de 6 h, queda de rede, travamento, avaliação que não andou) ele ficava parado ESPERANDO um clique
("Continuar a fila", "Resolver sozinho"). Agora uma thread no app lê o estado real e decide por CÓDIGO (função pura `decide`, testada):

  1. TRAVOU: o trabalhador está vivo mas não escreve evento/linha ao vivo há STALL_S (um agente tem teto de 15 min) -> reinicia.
  2. PAROU COM TRABALHO PENDENTE (teto, queda, quebra, interrupção, 'sem avanço'): retoma após uma espera crescente (10 s, 1, 3, 10, 20 min);
     se a causa foi 'faltou uma etapa/sem avanço' ou há tarefa falha que não depende do dono, reabre antes (o mesmo que 'Resolver sozinho').
  3. CÓDIGO NOVO: o trabalhador compara o carimbo do código ao nascer e, ENTRE UMA TAREFA E OUTRA, sai sozinho (`reload_codigo`); retoma em segundos.
  4. DISJUNTOR: MAX_FUTILE reinícios seguidos SEM nenhum progresso (nem tarefa concluída, nem requisito atendido) = pausa e explica o motivo.
     É o único caso em que a tela pede você, e o texto diz exatamente o que não andou.
  5. PARAR é do dono: o botão Parar pausa o piloto (não briga com ele); Iniciar/Reiniciar/Retomar o religa."""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from autodev.paths import PKG_DIR

STALL_S = 30 * 60
QUOTA_STALL_S = 3 * 3600 + 20 * 60        # esperando cota o trabalhador fica mudo até MAX_QUOTA_WAIT (3 h): não é travamento
BACKOFF = [10, 60, 180, 600, 1200]
MAX_FUTILE = 5
RELOAD_DELAY = 3
TICK_S = 15
HISTORY = 12


def code_stamp() -> float:
    """Carimbo do código do AutoDev (maior mtime dos .py): muda quando eu (ou o dono) melhoro o harness."""
    try:
        return max(f.stat().st_mtime for f in PKG_DIR.rglob("*.py") if "tests" not in f.relative_to(PKG_DIR).parts)
    except (OSError, ValueError):
        return 0.0


# ---------------------------------------------------------------- estado por projeto
def _file(state_dir: Path) -> Path:
    return Path(state_dir) / "autopilot.json"


def load(state_dir: Path) -> Dict[str, Any]:
    try:
        d = json.loads(_file(state_dir).read_text())
    except (OSError, ValueError):
        d = {}
    d = d if isinstance(d, dict) else {}
    return {"paused": bool(d.get("paused")), "reason": str(d.get("reason", "")), "restarts": list(d.get("restarts", []))[-HISTORY:], "note": str(d.get("note", ""))}


def save(state_dir: Path, d: Dict[str, Any]) -> None:
    try:
        Path(state_dir).mkdir(parents=True, exist_ok=True)
        tmp = _file(state_dir).with_suffix(".tmp")
        tmp.write_text(json.dumps({**d, "restarts": d.get("restarts", [])[-HISTORY:]}, ensure_ascii=False))
        tmp.replace(_file(state_dir))
    except OSError:
        pass


def pause(state_dir: Path, reason: str) -> None:
    d = load(state_dir); d.update(paused=True, reason=reason); save(state_dir, d)


def resume(state_dir: Path) -> None:
    d = load(state_dir)
    if d["paused"] or d["reason"]:
        d.update(paused=False, reason="", restarts=[]); save(state_dir, d)          # recomeço limpo: o disjuntor zera


def record_restart(state_dir: Path, why: str, progress: int, now: Optional[float] = None) -> None:
    d = load(state_dir)
    d["restarts"].append({"t": round(now or time.time(), 1), "why": why[:160], "progress": progress})
    d["note"] = why[:200]
    save(state_dir, d)


# ---------------------------------------------------------------- decisão (função pura)
def futile_count(restarts: List[Dict[str, Any]], progress: int) -> int:
    """Quantos reinícios SEGUIDOS (do mais recente para trás) não trouxeram progresso em relação ao progresso de agora.
    Recarga de código não conta: não é uma tentativa de consertar nada."""
    n = 0
    for r in reversed(restarts):
        if str(r.get("why", "")).startswith("reload"):
            continue
        if r.get("progress") != progress:
            break
        n += 1
    return n


def decide(c: Dict[str, Any]) -> Dict[str, Any]:
    """`c`: on, paused, running, silent_s, work_left, stop_kind, failed_auto, down_s, restarts, progress.
    Devolve {action: none|wait|start|resolve_start|restart|pause, why, in?}."""
    if not c.get("on", True):
        return {"action": "none", "why": "piloto automático desligado"}
    if c.get("paused"):
        return {"action": "none", "why": "pausado"}
    if c.get("running"):
        s = c.get("silent_s")
        if s is not None and s > (QUOTA_STALL_S if c.get("waiting_quota") else STALL_S):
            return {"action": "restart", "why": f"travado: nenhuma atividade há {int(s // 60)} min"}
        return {"action": "none", "why": "trabalhando"}
    if not c.get("work_left"):
        return {"action": "none", "why": "nada pendente"}
    kind = c.get("stop_kind", "")
    futile = futile_count(c.get("restarts", []), c.get("progress", 0))
    if futile >= MAX_FUTILE:
        return {"action": "pause", "why": f"reiniciei {futile} vezes seguidas sem nenhum avanço (parei por: {kind or '?'}); preciso que você olhe o que travou"}
    delay = RELOAD_DELAY if kind == "recarga" else BACKOFF[min(futile, len(BACKOFF) - 1)]
    left = delay - float(c.get("down_s", 0))
    if left > 0:
        return {"action": "wait", "in": int(left) + 1, "why": f"retomo sozinho em {int(left) + 1}s (parei por: {kind or '?'})"}
    reopen = kind == "precisa" or (c.get("failed_auto", 0) > 0 and kind in ("terminou", "precisa", "crash"))
    return {"action": "resolve_start" if reopen else "start", "why": f"{'reload' if kind == 'recarga' else 'retomada'}: {kind or 'parou'}"}


# ---------------------------------------------------------------- leitura do estado real
def silent_seconds(state_dir: Path, now: Optional[float] = None) -> Optional[float]:
    """Segundos desde a última escrita do trabalhador (eventos, linhas ao vivo, estado). None = nunca escreveu."""
    now = now or time.time()
    ts = []
    for n in ("live.jsonl", "events.jsonl", "status.json", "runner.log"):
        try:
            ts.append((Path(state_dir) / n).stat().st_mtime)
        except OSError:
            pass
    return max(0.0, now - max(ts)) if ts else None


def progress_of(store, reqs: Optional[Dict[str, Any]]) -> int:
    from autodev.workflow import requirements
    return store.counts().get("done", 0) + (requirements.coverage(reqs)["atendidos"] if reqs else 0)


def waiting_quota(state_dir: Path) -> bool:
    """O trabalhador está esperando cota/rede voltar (status.json: active.cota)?"""
    try:
        return bool((json.loads((Path(state_dir) / "status.json").read_text()).get("active") or {}).get("cota"))
    except (OSError, ValueError, AttributeError):
        return False


def work_left(project, store, reqs: Optional[Dict[str, Any]]) -> bool:
    """Ainda há o que fazer: tarefa pendente/falha reabrível, sugestão do dono por ler, ou pedido com requisito core sem atender."""
    from autodev.workflow import requirements
    from autodev.workflow import suggestions
    c = store.counts()
    if c.get("pending", 0) or c.get("running", 0) or suggestions.pending(project):
        return True
    if reqs and (project.state_dir / "goal.txt").exists():
        return not requirements.coverage(reqs)["done"]
    return False


# ---------------------------------------------------------------- thread no app
class Supervisor:
    def __init__(self, handler, tick_s: float = TICK_S):
        self.h, self.tick_s = handler, tick_s
        self._down: Dict[str, float] = {}
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.last_error = ""

    def context(self, name: str, now: Optional[float] = None) -> Dict[str, Any]:
        from autodev.knowledge import diagnose
        from autodev.workflow import requirements
        from autodev.engines import runopts
        from autodev.core.store import Store
        now = now or time.time()
        p = self.h.project(name)
        store = Store(p.state_dir, p.name)
        reqs = requirements.load(p)
        run = self.h.runner(p)
        ap = load(p.state_dir)
        if run["running"]:
            self._down.pop(name, None)
        else:
            self._down.setdefault(name, now)
        stop = diagnose.stop_reason(store.tail_events(300), run["running"])
        failed_auto = sum(1 for t in store.tasks() if t["status"] == "failed" and not diagnose.diagnose(t)["precisa_de_voce"])
        return {"on": runopts.autopilot(), "paused": ap["paused"], "running": run["running"], "silent_s": silent_seconds(p.state_dir, now) if run["running"] else None, "waiting_quota": waiting_quota(p.state_dir),
                "work_left": work_left(p, store, reqs), "stop_kind": stop.get("kind", ""), "failed_auto": failed_auto,
                "down_s": now - self._down.get(name, now), "restarts": ap["restarts"], "progress": progress_of(store, reqs), "started": run.get("since") or 0}

    def tick(self, now: Optional[float] = None) -> List[str]:
        """Um passo para cada projeto que JÁ foi iniciado alguma vez. Devolve as ações tomadas (para log e teste)."""
        acts: List[str] = []
        now = now or time.time()
        for name in list(self.h.projects()):
            try:
                p = self.h.project(name)
                if not (p.state_dir / "app_run.json").exists():
                    continue                                          # nunca iniciado: não é função do piloto começar
                c = self.context(name, now)
                d = decide(c)
                if d["action"] in ("none", "wait"):
                    continue
                if d["action"] == "pause":
                    pause(p.state_dir, d["why"])
                    self.h.event(name, "piloto_pausado", motivo=d["why"][:300])
                    acts.append(f"{name}:pause")
                    continue
                record_restart(p.state_dir, d["why"], c["progress"], now)
                self.h.event(name, "piloto_retomou", acao=d["action"], motivo=d["why"][:200])
                if d["action"] == "restart":
                    self.h.restart(name, by_pilot=True)
                elif d["action"] == "resolve_start":
                    self.h.resolve(name, by_pilot=True)                 # by_pilot: não zera o disjuntor (só o dono zera)
                else:
                    self.h.start(name, by_pilot=True)
                self._down.pop(name, None)
                acts.append(f"{name}:{d['action']}")
            except Exception as e:                                     # o piloto nunca derruba o app
                self.last_error = f"{type(e).__name__}: {e}"[:200]
        return acts

    def info(self, name: str, now: Optional[float] = None) -> Dict[str, Any]:
        """Para a tela: o que o piloto está fazendo com este projeto."""
        from autodev.engines import runopts
        try:
            c = self.context(name, now)
        except Exception:
            return {"on": runopts.autopilot(), "paused": False}
        d = decide(c)
        ap = load(self.h.project(name).state_dir)
        recent = [r for r in ap["restarts"] if (now or time.time()) - r.get("t", 0) < 6 * 3600]
        return {"on": c["on"], "paused": c["paused"], "reason": ap["reason"], "acao": d["action"], "texto": d["why"], "em": d.get("in", 0),
                "retomadas_6h": len(recent), "ultima": ap["note"], "limite": MAX_FUTILE}

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()

        def loop():
            while not self._stop.wait(self.tick_s):
                self.tick()
        self._thread = threading.Thread(target=loop, daemon=True, name="autodev-supervisor")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
