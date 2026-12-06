"""PINGS: verificação ATIVA de cota. Ninguém "acha" que um modelo está sem cota: o código pergunta ao provedor.

Problema real (26/11): a barra lateral dizia "Gemini sem cota · volta em 4d 11h", mas o Gemini 4 Neon respondia normalmente. O aviso vinha de um erro
429 antigo no log e só sumia quando uma TAREFA usasse aquele modelo (que o trabalhador evitava justamente por achar que estava sem cota).

Agora:
  - `ping_model`: chamada mínima ao `agy` ("Responda apenas: ok") numa pasta vazia. Resultado: ok | quota (com o "Resets in" atual) | erro.
    Modelo sem cota responde na hora e sem gastar token; modelo com cota custa ~10 mil tokens (por isso só se verifica quem está marcado
    como esgotado, a cada 20 min, ou quando o dono manda "Verificar agora").
  - o resultado vai para `~/.autodev/pings.json` e vale mais que o log antigo: ping ok depois do erro = disponível (a tela e o trabalhador
    soltam o modelo na hora); ping com quota = a tela mostra o reset ATUAL.
  - chaves Groq/SenseNova marcadas como inválidas ou em espera são testadas no mesmo ritmo (teste de 1 token); voltando, saem da espera.
  - `Pinger`: thread do app; nunca derruba o app; só pinga o que está marcado como esgotado e vencido."""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from autodev.core.project import home

EVERY = 20 * 60               # intervalo mínimo entre pings do mesmo alvo marcado como esgotado
TICK_S = 60
PING_TIMEOUT = 90
PROMPT = "Responda apenas: ok"
MODEL_RE = re.compile(r"[A-Za-z0-9][\w./:\-]{2,79}")
CLAUDE_PROBE = "claude-sonnet-5-5-low"                  # a cota do Claude é única; o esforço baixo é o ping mais barato
MANUAL = ["gemini-4-neon-high", "gemini-3.8-flash-high", CLAUDE_PROBE]       # "Verificar agora": os modelos do agy que o AutoDev usa


def manual() -> List[str]:
    """Modelos conferidos por "Verificar agora". Sem Gemini (assinatura cancelada) só o Claude — e só se ele está ligado (desligado = zero Claude)."""
    from autodev.engines.claude import claudemotor
    from autodev.engines import runopts
    claude = [CLAUDE_PROBE] if claudemotor.load()["enabled"] else []
    return [m for m in MANUAL if m != CLAUDE_PROBE] + claude if runopts.gemini_on() else claude


def file() -> Path:
    return home() / "pings.json"


_cache: Dict[str, Any] = {"m": -1.0, "d": {}}


def load() -> Dict[str, Dict[str, Any]]:
    try:
        m = file().stat().st_mtime
        if m != _cache["m"]:
            d = json.loads(file().read_text())
            _cache.update(m=m, d=d if isinstance(d, dict) else {})
        return _cache["d"]
    except (OSError, ValueError):
        return {}


def last(model: str) -> Optional[Dict[str, Any]]:
    return load().get(model)


def record(model: str, res: Dict[str, Any]) -> None:
    d = dict(load())
    d[model] = {**res, "t": res.get("t") or time.time()}
    try:
        file().parent.mkdir(parents=True, exist_ok=True)
        tmp = file().with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False))
        tmp.replace(file())
        _cache["m"] = -1.0
    except OSError:
        pass


def recovered_since(model: str, since: float) -> bool:
    """Um ping posterior a `since` provou que o modelo responde?"""
    p = last(model)
    return bool(p and p.get("ok") and p.get("t", 0) > since)


def due(model: str, now: Optional[float] = None, every: float = EVERY) -> bool:
    p = last(model)
    return not p or (now or time.time()) - p.get("t", 0) >= every


ON_CHANGE: List[Callable[[], None]] = []      # quem mostra o resultado (usage: a barra lateral) se registra aqui; o ping não conhece quem o usa


def _changed() -> None:
    for f in ON_CHANGE:
        f()


# ---------------- o ping em si ----------------
def ping_model(model: str, timeout: float = PING_TIMEOUT) -> Dict[str, Any]:
    """Uma chamada mínima (Claude: pelo Claude Code; resto: agy). Devolve {ok, status: ok|quota|erro, reset_s?, tokens, ms, error}. Nunca levanta."""
    from autodev.engines.base import classify_infra, retry_after_seconds
    t0 = time.time()
    out: Dict[str, Any] = {"ok": False, "status": "erro", "tokens": 0, "t": t0, "error": ""}
    if model.startswith("claude"):
        from autodev.engines.claude import claudemotor
        r = claudemotor.test_connection(model, timeout)
        out.update(ok=r["ok"], status="ok" if r["ok"] else "quota" if r["quota"] else "erro", tokens=r["tokens"], ms=r["ms"], error=r["erro"][:240])
        if r["quota"]:
            out["reset_s"] = r["retry_after"]
        return out
    try:
        with tempfile.TemporaryDirectory(prefix="autodev-ping-") as d:
            p = subprocess.Popen(["agy", "--output-format", "stream-json", "--dangerously-skip-permissions", "--model", model, "-p", PROMPT],
                                 cwd=d, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
            try:
                so, se = p.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
                p.communicate()
                out["error"] = f"sem resposta em {int(timeout)}s"
                out["ms"] = int((time.time() - t0) * 1000)
                return out
    except OSError as e:
        out["error"] = f"não consegui rodar o agy: {e}"[:200]
        return out
    result = None
    for ln in so.splitlines():
        try:
            e = json.loads(ln)
        except ValueError:
            continue
        if e.get("event") == "result":
            result = e.get("result") or {}
    out["ms"] = int((time.time() - t0) * 1000)
    if result is not None:
        out["tokens"] = int((result.get("usage") or {}).get("total_tokens") or 0)
        if result.get("status") == "SUCCESS":
            out.update(ok=True, status="ok")
            return out
        msg = str(result.get("error") or result.get("status") or "")
    else:
        msg = (se or "saiu sem resultado").strip()[-300:]
    out["error"] = msg[:240]
    if classify_infra(msg) == "quota":
        out.update(status="quota", reset_s=retry_after_seconds(msg) or 0)
    return out


def apply(model: str, res: Dict[str, Any]) -> None:
    """Efeitos do ping fora do arquivo: Claude tem arquivo próprio de espera (a tela e o trabalhador leem)."""
    from autodev.engines import base
    from autodev.engines.claude import claudemotor
    if claudemotor.is_claude(model):
        if res.get("ok"):
            claudemotor.clear_cool()
        elif res.get("status") == "quota":
            claudemotor.mark_cool(min(max(res.get("reset_s") or 300, 60), base.COOL_MAX))
    if res.get("ok"):
        base.clear_cooling(model)                         # este processo; o trabalhador confere o arquivo em `base.cooling`


def run_one(model: str, ping=None) -> Dict[str, Any]:
    res = (ping or ping_model)(model)
    record(model, res)
    apply(model, res)
    return res


# ---------------- chaves dos provedores ----------------
def ping_providers(force: bool = False) -> Dict[str, Any]:
    """Testa (1 token) as chaves Groq/SenseNova inválidas ou em espera; com `force`, todas. Chave que volta a responder sai da espera sozinha."""
    from autodev.engines.groq import groqkeys
    from autodev.engines.sense import sensekeys
    out: Dict[str, Any] = {}
    now = time.time()
    s = sensekeys.state()
    for k in sensekeys.load()["keys"]:
        e = s.get(k["id"], {})
        waiting = e.get("dead") or any((p or {}).get("cool_until", 0) > now for p in (e.get("pools") or {}).values())
        if force or waiting:
            r = sensekeys.test_key(k["id"])
            ok = bool(r.get("ok"))
            if ok:
                sensekeys._upd(lambda st, kid=k["id"]: [st.setdefault(kid, {}).update(dead=False, last_error=""), [p.update(cool_until=0, fails=0) for p in (st.get(kid, {}).get("pools") or {}).values()]])
            out["sense:" + k["id"]] = {"ok": ok, "t": time.time(), "label": k["label"], "error": r.get("erro", "")}
    g = groqkeys.state()
    for k in groqkeys.load()["keys"]:
        e = g.get(k["id"], {})
        waiting = e.get("dead") or e.get("cool_until", 0) > now
        if force or waiting:
            r = groqkeys.test_key(k["id"])
            if r.get("ok"):
                groqkeys._state_update(lambda st, kid=k["id"]: st.setdefault(kid, {}).update(cool_until=0, dead=False, last_error=""))
            out["groq:" + k["id"]] = {"ok": bool(r.get("ok")), "t": time.time(), "label": k["label"], "error": r.get("erro", "")}
    from autodev.engines.deepseek import deepseekkeys
    if deepseekkeys.load()["keys"]:                          # saldo do DeepSeek: chamada GRÁTIS (nenhum token); libera a chave que foi recarregada
        out.update(deepseekkeys.refresh_balances(force=force))
    return out


# ---------------- thread no app ----------------
class Pinger:
    def __init__(self, handler, tick_s: float = TICK_S, ping=None):
        self.h, self.tick_s, self.ping = handler, tick_s, ping
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self.running = False
        self.last_error = ""
        self.last_providers: Dict[str, Any] = {}

    def targets(self, now: Optional[float] = None) -> List[str]:
        """Modelos marcados como esgotados (log, espera do Claude) cujo último ping já venceu."""
        from autodev.engines.claude import claudemotor
        now = now or time.time()
        from autodev.engines import runopts
        models = {x["model"] for x in (self.h.usage().get("exhausted") or []) if x.get("model") and x["model"] != "?"
                  and (runopts.gemini_on() or not x["model"].startswith("gemini"))}
        if claudemotor.cool_left(now) > 0:
            models.add(CLAUDE_PROBE)
        if not claudemotor.load()["enabled"]:                    # desligado = zero Claude, inclusive em ping
            models = {m for m in models if not m.startswith("claude")}
        return sorted(m for m in models if due(m, now))

    def tick(self, now: Optional[float] = None) -> List[str]:
        done: List[str] = []
        if not self._lock.acquire(blocking=False):
            return done
        try:
            self.running = True
            try:
                for m in self.targets(now):
                    run_one(m, self.ping)
                    done.append(m)
                if done:
                    _changed()                             # a barra lateral reflete o ping já no próximo ciclo
                prov = ping_providers()
                if prov:
                    self.last_providers = {**self.last_providers, **prov}
            except Exception as e:
                self.last_error = f"{type(e).__name__}: {e}"[:200]
        finally:
            self.running = False
            self._lock.release()
        return done

    def run_now(self, models: Optional[List[str]] = None) -> bool:
        """'Verificar agora': todos os modelos usados + todas as chaves, em segundo plano. False se já está rodando."""
        if self._lock.locked():
            return False
        ms = [m for m in (models or manual()) if isinstance(m, str) and MODEL_RE.fullmatch(m)][:8] or manual()       # vira argumento de linha de comando: formato validado

        def job() -> None:
            with self._lock:
                self.running = True
                try:
                    for m in ms:
                        run_one(m, self.ping)
                    self.last_providers = ping_providers(force=True)
                    _changed()
                except Exception as e:
                    self.last_error = f"{type(e).__name__}: {e}"[:200]
                finally:
                    self.running = False
        threading.Thread(target=job, daemon=True, name="autodev-ping-now").start()
        time.sleep(0.05)
        return True

    def view(self) -> Dict[str, Any]:
        now = time.time()
        d = load()
        rows = []
        base = manual()
        from autodev.engines.claude import claudemotor
        from autodev.engines import runopts
        gem, cl = runopts.gemini_on(), claudemotor.load()["enabled"]
        for m in dict.fromkeys(base + [k for k in d if k not in base and (gem or not k.startswith("gemini")) and (cl or not k.startswith("claude"))]):
            p = d.get(m)
            rows.append({"model": m, "status": (p or {}).get("status", "nunca"), "ok": bool(p and p.get("ok")), "ha_s": int(now - p["t"]) if p else None,
                         "reset_s": (p or {}).get("reset_s") or 0, "tokens": (p or {}).get("tokens", 0), "ms": (p or {}).get("ms", 0), "erro": (p or {}).get("error", "")})
        return {"modelos": rows, "chaves": self.last_providers, "rodando": self.running, "a_cada_min": EVERY // 60, "erro": self.last_error, "now": now}

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()

        def loop() -> None:
            self._stop.wait(5)                              # deixa o app subir; depois verifica logo o que estiver marcado
            while not self._stop.is_set():
                self.tick()
                self._stop.wait(self.tick_s)
        self._thread = threading.Thread(target=loop, daemon=True, name="autodev-pinger")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
