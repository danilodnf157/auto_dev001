"""CHAVES GROQ: várias chaves em rodízio para o Groq assumir o papel do Gemini quando ele acaba.

O que é medido/guardado (nada autodeclarado):
  - `~/.autodev/groq.json` (permissão 600, FORA de qualquer repositório): chaves, liga/desliga, modo e modelo.
  - `~/.autodev/groq_state.json`: por chave, quando ela volta de um 429 (lido do `retry-after`/mensagem do próprio Groq),
    se o Groq a recusou (401), quantos usos/tokens, e o limite de tokens/min que o Groq informou no último teste.
  - Rodízio: sempre a chave usável usada há MAIS tempo (compartilhado entre o app e os trabalhadores via arquivo + flock).
Importante: o Groq aplica o limite por ORGANIZAÇÃO, não por chave. Chaves da mesma conta dividem a mesma cota; só chaves de
contas/organizações diferentes somam. O código não tem como saber isso: o teste mostra o limite real de cada chave.
Chave nunca vai para log, evento, transcrição nem resposta do app (só mascarada: gsk_…ab12)."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .project import home

DEFAULT_MODEL = "openai/gpt-oss-120b"
DEFAULT_MODELS = ["openai/gpt-oss-120b", "llama-3.3-70b-versatile", "openai/gpt-oss-20b"]     # do mais forte ao mais fraco; cada modelo tem limite próprio no Groq
MODEL_RE = re.compile(r"[\w./:\-]{3,80}")
USES = ("fallback", "primary")
KEY_RE = re.compile(r"gsk_[A-Za-z0-9]{16,}")
MIN_TPM_OK = 30000            # abaixo disso o pacote de uma tarefa do AutoDev costuma não caber em 1 minuto


def base_url() -> str:
    return os.environ.get("AUTODEV_GROQ_BASE", "https://api.groq.com/openai/v1").rstrip("/")


def cfg_file() -> Path:
    return home() / "groq.json"


def state_file() -> Path:
    return home() / "groq_state.json"


_SECRET = re.compile(r"\b(gsk_|sk-)[A-Za-z0-9_\-]{16,}")


def redact(text: Any) -> str:
    """Mascara qualquer chave de provedor (Groq gsk_…, SenseNova sk-…) em texto que vá para log, evento ou tela."""
    return _SECRET.sub(lambda m: m.group(1) + "…", str(text))


def mask(key: str) -> str:
    return "gsk_…" + key[-4:]


def key_id(key: str) -> str:
    return "k" + hashlib.sha256(key.encode()).hexdigest()[:8]


# ---------------- configuração (com as chaves) ----------------
def _write_private(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=1)
    os.chmod(tmp, 0o600)
    tmp.replace(path)


def load() -> Dict[str, Any]:
    try:
        d = json.loads(cfg_file().read_text())
    except (OSError, ValueError):
        d = {}
    keys = [k for k in d.get("keys", []) if isinstance(k, dict) and isinstance(k.get("key"), str) and KEY_RE.fullmatch(k["key"])]
    raw = d.get("models") if isinstance(d.get("models"), list) else ([d["model"]] if isinstance(d.get("model"), str) else [])
    models = [m for m in dict.fromkeys(x for x in raw if isinstance(x, str) and MODEL_RE.fullmatch(x))][:6] or list(DEFAULT_MODELS)
    return {"enabled": bool(d.get("enabled", False)), "use": d.get("use") if d.get("use") in USES else "fallback", "models": models, "model": models[0],
            "keys": [{"id": key_id(k["key"]), "key": k["key"], "label": str(k.get("label") or "")[:40], "added": k.get("added", 0)} for k in keys]}


def save(d: Dict[str, Any]) -> None:
    _write_private(cfg_file(), {"enabled": d["enabled"], "use": d["use"], "models": d["models"],
                                "keys": [{"key": k["key"], "label": k.get("label", ""), "added": k.get("added", 0)} for k in d["keys"]]})


def add_keys(text: str) -> Dict[str, Any]:
    """Aceita texto colado com várias chaves (uma por linha, separadas por vírgula, ou um arquivo .js/.txt inteiro)."""
    found = KEY_RE.findall(text or "")
    d = load()
    have = {k["key"] for k in d["keys"]}
    added = dup = 0
    for k in dict.fromkeys(found):                      # sem repetidas dentro do próprio texto
        if k in have:
            dup += 1
            continue
        d["keys"].append({"id": key_id(k), "key": k, "label": f"chave {len(d['keys']) + 1}", "added": time.time()})
        added += 1
    if added:
        save(d)
    return {"added": added, "duplicadas": dup, "encontradas": len(found)}


def remove_key(kid: str) -> bool:
    d = load()
    n = len(d["keys"])
    d["keys"] = [k for k in d["keys"] if k["id"] != kid]
    if len(d["keys"]) == n:
        return False
    save(d)
    _state_update(lambda s: s.pop(kid, None))
    return True


def set_options(enabled: Optional[bool] = None, use: Optional[str] = None, model: Optional[str] = None, models: Optional[List[str]] = None) -> Dict[str, Any]:
    d = load()
    if enabled is not None:
        d["enabled"] = bool(enabled)
    if use is not None:
        if use not in USES:
            raise ValueError("modo inválido (use 'fallback' ou 'primary')")
        d["use"] = use
    if models is not None:
        ms = [str(m).strip() for m in models if str(m).strip()]
        if not ms or len(ms) > 6 or not all(MODEL_RE.fullmatch(m) for m in ms):
            raise ValueError("lista de modelos inválida (de 1 a 6 nomes, sem espaços)")
        d["models"] = list(dict.fromkeys(ms))
    if model is not None:
        model = model.strip()
        if not MODEL_RE.fullmatch(model):
            raise ValueError("nome de modelo inválido")
        d["models"] = [model] + [m for m in d["models"] if m != model]
    d["model"] = d["models"][0]
    save(d)
    return d


# ---------------- estado por chave (compartilhado entre processos) ----------------
def _state_update(fn: Callable[[Dict[str, Any]], Any], path: Optional[Path] = None) -> Any:
    f = path or state_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    lock = f.with_suffix(".lock")
    with open(lock, "a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        try:
            try:
                s = json.loads(f.read_text())
                s = s if isinstance(s, dict) else {}
            except (OSError, ValueError):
                s = {}
            out = fn(s)
            _write_private(f, s)
            return out
        finally:
            fcntl.flock(lk, fcntl.LOCK_UN)


def state() -> Dict[str, Any]:
    try:
        s = json.loads(state_file().read_text())
        return s if isinstance(s, dict) else {}
    except (OSError, ValueError):
        return {}


def pick(exclude: Optional[set] = None, now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """A chave usável usada há mais tempo (rodízio). Já marca como usada, para outro trabalhador pegar a seguinte."""
    now = now or time.time()
    keys = load()["keys"]
    exclude = exclude or set()

    def choose(s: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        ok = [k for k in keys if k["id"] not in exclude and not s.get(k["id"], {}).get("dead") and s.get(k["id"], {}).get("cool_until", 0) <= now]
        if not ok:
            return None
        k = min(ok, key=lambda k: (s.get(k["id"], {}).get("last_used", 0), k["added"]))
        s.setdefault(k["id"], {})["last_used"] = now
        return k
    return _state_update(choose)


def _pair(s: Dict[str, Any], kid: str, model: str) -> Dict[str, Any]:
    return s.setdefault(kid, {}).setdefault("models", {}).setdefault(model, {})


def cooldown(kid: str, seconds: float, reason: str, now: Optional[float] = None, model: Optional[str] = None) -> None:
    """Espera de uma chave (sem `model`) ou só do par chave+modelo: o Groq limita POR MODELO, então os outros modelos da chave seguem livres."""
    now = now or time.time()
    reason = redact(reason)[:200]

    def f(s: Dict[str, Any]) -> None:
        tgt = _pair(s, kid, model) if model else s.setdefault(kid, {})
        tgt.update(cool_until=now + max(1.0, seconds), last_error=reason)
    _state_update(f)


def mark_model_bad(kid: str, model: str, seconds: float, reason: str) -> None:
    _state_update(lambda s: _pair(s, kid, model).update(bad_until=time.time() + seconds, last_error=redact(reason)[:200]))


def learn_limit(kid: str, model: str, tpm: int) -> None:
    """O Groq disse (413) qual é o limite de tokens/min deste par: passa a valer para o planejamento."""
    _state_update(lambda s: _pair(s, kid, model).update(tpm=int(tpm), tpm_rem=None))


def parse_dur(text: str) -> float:
    mult = {"ms": 0.001, "s": 1, "m": 60, "h": 3600}
    return sum(float(n) * mult[u.lower()] for n, u in _DUR.findall(text or ""))


def update_cpt(chars: int, prompt_tokens: int) -> None:
    """Calibra caracteres por token com a contagem REAL do Groq (média móvel)."""
    if chars < 400 or prompt_tokens < 50:
        return
    r = max(1.5, min(6.0, chars / prompt_tokens))
    _state_update(lambda s: s.setdefault("_meta", {}).update(cpt=round(0.7 * s.get("_meta", {}).get("cpt", r) + 0.3 * r, 3)))


def kill(kid: str, reason: str) -> None:
    _state_update(lambda s: s.setdefault(kid, {}).update(dead=True, last_error=redact(reason)[:200]))


def note_ok(kid: str, tokens: int, headers: Optional[Dict[str, str]] = None, model: Optional[str] = None) -> None:
    """Uso bem-sucedido + os limites que o Groq informou nesta resposta (por par chave+modelo quando há modelo)."""
    h = headers or {}
    now = time.time()

    def num(name: str) -> Optional[int]:
        try:
            return int(h.get(name, ""))
        except ValueError:
            return None

    def f(s: Dict[str, Any]) -> None:
        e = s.setdefault(kid, {})
        e["uses"] = e.get("uses", 0) + 1
        e["tokens"] = e.get("tokens", 0) + int(tokens or 0)
        e["last_error"] = ""
        e["dead"] = False
        for src, dst in (("x-ratelimit-limit-tokens", "tpm"), ("x-ratelimit-limit-requests", "rpd")):
            if num(src) is not None:
                e[dst] = num(src)
        if model:
            p = _pair(s, kid, model)
            p["bad_until"] = 0
            for src, dst in (("x-ratelimit-limit-tokens", "tpm"), ("x-ratelimit-remaining-tokens", "tpm_rem"), ("x-ratelimit-limit-requests", "rpd"), ("x-ratelimit-remaining-requests", "rpd_rem")):
                if num(src) is not None:
                    p[dst] = num(src)
            if "x-ratelimit-reset-tokens" in h:
                p["tpm_reset"] = now + parse_dur(h["x-ratelimit-reset-tokens"])
            if "x-ratelimit-reset-requests" in h:
                p["rpd_reset"] = now + parse_dur(h["x-ratelimit-reset-requests"])
    _state_update(f)


def soonest(now: Optional[float] = None) -> Optional[float]:
    """Segundos até alguma chave não recusada ter algum modelo livre de novo (None = não há chave que volte)."""
    now = now or time.time()
    s = state()
    d = load()
    waits = []
    for k in d["keys"]:
        e = s.get(k["id"], {})
        if e.get("dead"):
            continue
        pm = e.get("models", {})
        mw = [max(pm.get(m, {}).get("cool_until", 0), pm.get(m, {}).get("bad_until", 0)) - now for m in d["models"]]
        waits.append(max(0.0, e.get("cool_until", 0) - now, min(mw) if mw else 0.0))
    return min(waits) if waits else None


def available() -> bool:
    d = load()
    s = state()
    return d["enabled"] and any(not s.get(k["id"], {}).get("dead") for k in d["keys"])


def adjust_chain(chain: List[str]) -> List[str]:
    """Põe o Groq na cadeia de modelos. Modo 'primary': na FRENTE só em fase elegível e dentro das tentativas que o cérebro concede
    (groqbrain.groq_first); nas demais chamadas (planejar/avaliar/triar, tentativas tardias) entra só no FIM, como reserva."""
    if not chain or not available() or any(m.startswith("groq:") for m in chain):
        return chain
    from . import agent, groqbrain
    gm = "groq:" + load()["model"]
    ctx = agent.get_context()
    phase, att = ctx.get("phase"), ctx.get("attempt", 1)
    if chain[0].startswith("gemini") and groqbrain.groq_first(phase, att):
        return [gm] + chain
    if groqbrain.small_front(phase, att, ctx.get("chars")) and not chain[0].startswith(("groq:", "claude")) and groqbrain.groq_attempts(phase) >= 1:
        cap = groqbrain.front_capacity()                                # trabalho pequeno: o Groq grátis vai primeiro SE o pacote cabe no limite medido
        if cap is None or groqbrain.estimate_tokens(ctx["chars"]) <= 0.6 * cap:
            return [gm] + chain
    return chain + [gm]


def view(now: Optional[float] = None) -> Dict[str, Any]:
    """O que o app mostra: tudo, menos a chave inteira."""
    from . import groqbrain
    now = now or time.time()
    d, s = load(), state()
    keys = []
    for k in d["keys"]:
        e = s.get(k["id"], {})
        pm = e.get("models", {})
        mods = {m: {"tpm": pm.get(m, {}).get("tpm"), "rem": pm.get(m, {}).get("tpm_rem"), "espera": max(0, int(max(pm.get(m, {}).get("cool_until", 0), pm.get(m, {}).get("bad_until", 0)) - now))} for m in d["models"]}
        wait = max(0, int(e.get("cool_until", 0) - now))
        if not wait and d["models"] and all(mods[m]["espera"] for m in d["models"]):
            wait = min(mods[m]["espera"] for m in d["models"])
        status = "invalida" if e.get("dead") else "espera" if wait else "ok"
        keys.append({"id": k["id"], "label": k["label"], "mask": mask(k["key"]), "status": status, "espera": wait, "modelos": mods,
                     "erro": e.get("last_error", ""), "usos": e.get("uses", 0), "tokens": e.get("tokens", 0), "tpm": e.get("tpm"), "rpd": e.get("rpd")})
    return {"enabled": d["enabled"], "use": d["use"], "model": d["model"], "models": d["models"], "keys": keys, "arquivo": str(cfg_file()), "now": now,
            "aprendizado": groqbrain.stats(), "chars_por_token": groqbrain.cpt(),
            "tpm_max": groqbrain.front_capacity(), "na_frente": groqbrain.front_capable(), "tpm_minimo_na_frente": groqbrain.MIN_FRONT_TPM}


# ---------------- HTTP (stdlib) ----------------
def http(method: str, path: str, key: str, payload: Optional[Dict[str, Any]] = None, timeout: float = 60, base: Optional[str] = None) -> Tuple[int, Dict[str, str], str]:
    """(status, cabeçalhos em minúsculas, corpo). status 0 = falha de rede. Nunca levanta. `base`: outro provedor compatível com a API OpenAI."""
    req = urllib.request.Request((base or base_url()) + path, method=method, data=json.dumps(payload).encode() if payload is not None else None,
                                 headers={"Authorization": "Bearer " + key, "Content-Type": "application/json", "User-Agent": "autodev/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        try:
            body = e.read().decode("utf-8", "replace")
        finally:
            e.close()
        return e.code, {k.lower(): v for k, v in e.headers.items()}, body
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return 0, {}, f"{type(e).__name__}: {e}"


_DUR = re.compile(r"(\d+(?:\.\d+)?)\s*(ms|h|m|s)(?![a-z])", re.I)


def wait_seconds(headers: Dict[str, str], body: str, default: float = 60.0) -> float:
    """Quanto esperar depois de um 429: `retry-after` (s) ou 'try again in 1m26.4s' da mensagem."""
    try:
        return max(1.0, float(headers.get("retry-after", "")))
    except ValueError:
        pass
    m = re.search(r"try again in ((?:\d+(?:\.\d+)?\s*(?:ms|h|m|s)\s*)+)", body or "", re.I)
    if m:
        mult = {"ms": 0.001, "s": 1, "m": 60, "h": 3600}
        total = sum(float(n) * mult[u.lower()] for n, u in _DUR.findall(m.group(1)))
        if total > 0:
            return max(1.0, total)
    return default


def error_text(body: str, status: int) -> str:
    try:
        e = json.loads(body).get("error") or {}
        return redact(f"{e.get('message') or body[:200]} ({e.get('code') or e.get('type') or status})")[:300]
    except (ValueError, AttributeError):
        return redact(body[:200] or f"HTTP {status}")


def test_key(kid: str) -> Dict[str, Any]:
    """'Testar conexão': lista os modelos (prova que a chave vale) e faz 1 chamada mínima para ler o limite real de tokens/min."""
    d = load()
    k = next((x for x in d["keys"] if x["id"] == kid), None)
    if not k:
        return {"ok": False, "erro": "chave não encontrada"}
    st, h, body = http("GET", "/models", k["key"], timeout=20)
    if st != 200:
        if st == 401:
            kill(kid, "o Groq recusou a chave (401)")
        elif st == 429:
            cooldown(kid, wait_seconds(h, body), "limite atingido no teste")
        return {"ok": False, "status": st, "erro": error_text(body, st) if st else redact(body)}
    try:
        ids = [m.get("id") for m in json.loads(body).get("data", [])]
    except ValueError:
        ids = []
    has = d["model"] in ids
    st2, h2, body2 = http("POST", "/chat/completions", k["key"], {"model": d["model"], "messages": [{"role": "user", "content": "oi"}], "max_tokens": 1}, timeout=30)
    if st2 == 200:
        note_ok(kid, 0, h2, d["model"])
        tpm = h2.get("x-ratelimit-limit-tokens")
        out = {"ok": True, "modelos": len(ids), "tem_modelo": has, "tpm": int(tpm) if (tpm or "").isdigit() else None}
        if out["tpm"] is not None and out["tpm"] < MIN_TPM_OK:
            out["aviso"] = f"Este limite ({out['tpm']} tokens/min) é pequeno para tarefas do AutoDev; elas tendem a cair para o próximo modelo."
        return out
    if st2 == 429:
        cooldown(kid, wait_seconds(h2, body2), "limite atingido no teste")
    return {"ok": st2 == 429, "modelos": len(ids), "tem_modelo": has, "status": st2, "erro": error_text(body2, st2) if st2 else redact(body2)}
