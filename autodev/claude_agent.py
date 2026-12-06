"""CLAUDE CODE COMO MOTOR: o Claude do AutoDev é o `claude` desta máquina, em modo sem tela (`claude -p`), e não mais o Claude revendido pelo `agy`.

Por que mudou (29/11/2026): o interruptor "Claude" chamava o `agy`, que respondia "Third-party quota reached" — o Claude nunca trabalhava.

Duas formas de entrar, escolhidas na tela Motores > Claude (`~/.autodev/anthropic.json`, permissão 600, fora do git):
  - `login` (padrão): a assinatura em que o Claude Code já está logado nesta máquina; as variáveis ANTHROPIC_* são retiradas do ambiente;
  - `api`: uma chave `sk-ant-…` colada na tela, paga por token; roda com `--bare` (autentica só pela chave) e com teto de US$ por chamada.

Regras por código:
  - o processo filho nasce com ambiente limpo (sem CLAUDECODE/CLAUDE_CODE_* herdados), sem configurações/ganchos/MCP do usuário e sem salvar sessão;
  - ferramentas: Read/Edit/Write/Grep/Glob/Bash já aprovadas dentro do worktree; qualquer outra coisa que pediria confirmação é negada;
  - o uso REAL do plano (janela de 5 h e semana) vem do próprio Claude Code (`rate_limit_event`) e é guardado para a tela;
  - login ou chave recusados tiram o Claude das cadeias por 1 h, com o erro real à vista, em vez de falhar calado a cada turno."""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import agent
from .project import home

AUTH_MODES = ("login", "api")
KEY_RE = re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}")
TOOLS = "Read,Edit,Write,Grep,Glob,Bash"
BROKEN_FOR = 3600               # login/chave recusados: quanto tempo o Claude fica fora antes de ser testado de novo
API_CALL_BUDGET = 1.00          # US$ por chamada no modo chave de API (corta antes de virar susto)
AUTH_RE = re.compile(r"invalid (api key|x-api-key|bearer)|authentication_error|permission_error|not logged in|please run /login|oauth token (has )?(expired|revoked)|"
                     r"failed to authenticate|credit balance is too low|\b401\b|\b403\b", re.I)
LIMIT_RE = re.compile(r"hit your .{0,20}limit|usage limit|rate.?limit|\b429\b|quota|out of extra usage", re.I)

SYSTEM = ("Você é um agente de programação autônomo. Trabalhe SOMENTE no diretório atual, usando as ferramentas. "
          "Seja econômico: use Grep para achar antes de ler, leia só o trecho necessário, não releia o que já leu e pare assim que o objetivo estiver provado. "
          "Não peça confirmação nem faça perguntas: execute. "
          "Ao terminar, responda com o resultado final em texto.")


# ---------------- credencial ----------------
def auth_file() -> Path:
    return home() / "anthropic.json"


def load_auth() -> Dict[str, str]:
    try:
        d = json.loads(auth_file().read_text())
    except (OSError, ValueError):
        d = {}
    d = d if isinstance(d, dict) else {}
    key = str(d.get("key") or "")
    mode = d.get("auth") if d.get("auth") in AUTH_MODES else "login"
    return {"auth": mode, "key": key}


def set_auth(auth: Optional[str] = None, key: Optional[str] = None) -> Dict[str, str]:
    """`key=""` apaga a chave (e volta para o login). Colar uma chave nova passa a usá-la."""
    d = load_auth()
    if key is not None:
        key = key.strip()
        if key and not KEY_RE.fullmatch(key):
            raise ValueError("isso não parece uma chave da Anthropic (começa com sk-ant-)")
        d["key"] = key
        d["auth"] = "api" if key else "login"
    if auth is not None:
        if auth not in AUTH_MODES:
            raise ValueError("conta deve ser login ou api")
        if auth == "api" and not d["key"]:
            raise ValueError("cole primeiro a chave de API (sk-ant-…)")
        d["auth"] = auth
    f = auth_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(json.dumps(d))
    tmp.replace(f)
    clear_broken()
    return d


def take_keys(text: str) -> Tuple[List[str], str]:
    """Separa as chaves da Anthropic de um texto colado; devolve (chaves, texto sem elas) para os outros provedores não as confundirem com `sk-`."""
    return KEY_RE.findall(text or ""), KEY_RE.sub(" ", text or "")


def mask(key: str) -> str:
    return "sk-ant-…" + key[-4:] if key else ""


def redact(text: Any) -> str:
    return KEY_RE.sub("sk-ant-…", str(text))


# ---------------- estado: conexão recusada e uso do plano ----------------
def broken_file() -> Path:
    return home() / "claude_broken.json"


def limit_file() -> Path:
    return home() / "claude_limit.json"


def _read_json(f: Path) -> Dict[str, Any]:
    try:
        d = json.loads(f.read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json(f: Path, d: Dict[str, Any]) -> None:
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(d, ensure_ascii=False))
    except OSError:
        pass


def mark_broken(error: str) -> None:
    _write_json(broken_file(), {"t": time.time(), "error": redact(error)[:300]})


def clear_broken() -> None:
    try:
        broken_file().unlink()
    except OSError:
        pass


def broken(now: Optional[float] = None) -> str:
    d = _read_json(broken_file())
    return str(d.get("error") or "") if (now or time.time()) - float(d.get("t") or 0) < BROKEN_FOR else ""


def note_limit(info: Dict[str, Any]) -> None:
    windows = {}
    for name, w in (info.get("unifiedWindows") or {}).items():
        if isinstance(w, dict) and isinstance(w.get("utilization"), (int, float)):
            u = float(w["utilization"])
            windows[name] = {"pct": round(u * 100 if u <= 1.5 else u, 1), "resets": int(w.get("resetsAt") or 0), "status": w.get("status", "")}
    old = _read_json(limit_file()).get("windows") or {}
    _write_json(limit_file(), {"t": time.time(), "status": info.get("status", ""), "windows": {**old, **windows}})


def plan_usage(now: Optional[float] = None) -> Dict[str, Any]:
    """Uso do plano como o Claude Code informou por último; janela que já virou some (o número ficou velho)."""
    d = _read_json(limit_file())
    now = now or time.time()
    return {"t": d.get("t"), "windows": {k: v for k, v in (d.get("windows") or {}).items() if v.get("resets", 0) > now}}


# ---------------- ambiente e linha de comando ----------------
def cli_path() -> Optional[str]:
    return shutil.which("claude")


def child_env() -> Dict[str, str]:
    """Ambiente do filho: nada herdado de uma sessão do Claude Code (o app pode ter sido aberto de dentro de uma) nem credencial perdida no shell."""
    env = {k: v for k, v in os.environ.items() if k == "CLAUDE_CONFIG_DIR" or not (k.startswith("CLAUDE") or k.startswith("ANTHROPIC_"))}
    a = load_auth()
    if a["auth"] == "api" and a["key"]:
        env["ANTHROPIC_API_KEY"] = a["key"]
    return env


def split_model(model: str) -> Tuple[str, str]:
    """`claude-sonnet-5-5-medium` (nome interno do AutoDev) -> (`claude-sonnet-5-5`, `medium`)."""
    m = re.match(r"^(claude-.+?)(?:-(low|medium|high|xhigh|max))?$", model or "")
    return (m.group(1), m.group(2) or "medium") if m else (model, "medium")


def command(model: str, tools: str = TOOLS, system: str = SYSTEM) -> List[str]:
    name, effort = split_model(model)
    cmd = [cli_path() or "claude", "-p", "--output-format", "stream-json", "--verbose", "--model", name, "--effort", effort,
           "--setting-sources", "", "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence",
           "--permission-mode", "acceptEdits", "--permission-prompts", "none", "--tools", tools, "--system-prompt", system]
    if tools:
        cmd += ["--allowedTools", tools]
    if load_auth()["auth"] == "api":
        cmd += ["--bare", "--max-budget-usd", f"{API_CALL_BUDGET:.2f}"]
    return cmd


# ---------------- leitura do stream ----------------
def new_tokens(u: Dict[str, Any]) -> int:
    """Tokens NOVOS: entrada, escrita de cache e saída. Leitura de cache não conta no teto (custa uma fração e inflaria o número)."""
    return sum(int(u.get(k) or 0) for k in ("input_tokens", "cache_creation_input_tokens", "output_tokens"))


def _target(args: Any) -> str:
    if not isinstance(args, dict):
        return str(args)
    return str(args.get("command") or args.get("file_path") or args.get("pattern") or args.get("path") or json.dumps(args, ensure_ascii=False))


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(str(c.get("text", "")) for c in content or [] if isinstance(c, dict))


class _Stream:
    """Traduz as linhas do `claude -p` para os eventos curtos do painel ao vivo e junta o resultado."""
    def __init__(self, emit: Callable[[Dict], None]):
        self.emit = emit
        self.result: Optional[Dict[str, Any]] = None
        self.texts: List[str] = []
        self.usage: Dict[str, Dict[str, Any]] = {}
        self.calls: Dict[str, Tuple[str, str, float]] = {}
        self.tools = 0
        self.rejected_until = 0
        self.last_sig, self.repeats, self.looped = None, 0, ""

    def feed(self, ev: Dict[str, Any]) -> None:
        kind = ev.get("type")
        if kind == "system" and ev.get("subtype") == "init":
            self.emit({"tipo": "inicio", "resumo": f"agente iniciado (Claude Code · {ev.get('model')})"})
        elif kind == "rate_limit_event":
            info = ev.get("rate_limit_info") or {}
            note_limit(info)
            if info.get("status") == "rejected":
                self.rejected_until = int(info.get("resetsAt") or 0)
        elif kind == "assistant":
            msg = ev.get("message") or {}
            mid = msg.get("id") or str(len(self.usage))
            if mid not in self.usage and msg.get("usage"):
                self.usage[mid] = msg["usage"]
                self.emit({"tipo": "pensamento", "resumo": f"modelo respondeu ({msg.get('model', 'claude')})", "tokens": new_tokens(msg["usage"])})
            for c in msg.get("content") or []:
                if c.get("type") == "text" and c.get("text"):
                    self.texts.append(c["text"])
                elif c.get("type") == "tool_use":
                    name, target = c.get("name", "?"), _target(c.get("input"))
                    self.calls[c.get("id", "")] = (name, target, time.time(), c.get("input"))
                    self.tools += 1
                    self.emit({"tipo": "ferramenta", "ferramenta": name, "resumo": target[:400], "estado": "rodando"})
        elif kind == "user":
            for c in (ev.get("message") or {}).get("content") or []:
                if not isinstance(c, dict) or c.get("type") != "tool_result":
                    continue
                name, target, t0, args = self.calls.pop(c.get("tool_use_id", ""), ("?", "", time.time(), None))
                out = _text_of(c.get("content"))
                self.emit({"tipo": "ferramenta", "ferramenta": name, "resumo": target[:200], "estado": "feito", "saida": redact(out)[:700], "seg": round(time.time() - t0, 1)})
                sig = call_signature(name, args, out)
                self.repeats = self.repeats + 1 if sig == self.last_sig else 1
                self.last_sig = sig
                if self.repeats >= agent.LOOP_LIMIT:
                    self.looped = f"laço detectado: {self.repeats}x o mesmo comando com a mesma saída ({target[:90]})"
        elif kind == "result":
            self.result = ev

    def tokens(self) -> int:
        u = (self.result or {}).get("usage")
        return new_tokens(u) if u else sum(new_tokens(x) for x in self.usage.values())


def call_signature(name: str, args, out: str):
    """Identidade de uma chamada para o vigia de laço: os argumentos inteiros, não só o arquivo (5 edições certas no mesmo arquivo não são laço)."""
    return (name, json.dumps(args, sort_keys=True, ensure_ascii=False, default=str), out)


def _kill(p: subprocess.Popen) -> None:
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def _fail(msg: str, t0: float, s: _Stream, on_event, model: str) -> "agent.AgentResult":
    """Classifica a falha: limite do plano (espera o reset), conta recusada (sai por 1 h), rede, ou erro do próprio trabalho."""
    msg = redact(msg).strip()[:400] or "o Claude Code saiu sem resultado"
    emit = (lambda e: on_event(e) if on_event else None)
    partial, tools, tokens = "\n".join(s.texts), s.tools, s.tokens()
    wait = max(0, int(s.rejected_until - time.time())) if s.rejected_until else 0
    if s.rejected_until or LIMIT_RE.search(msg):
        emit({"tipo": "erro", "resumo": f"quota indisponível em {model}: {msg[:160]}"})
        return agent.AgentResult(False, partial, time.time() - t0, tokens, error=msg, tools=tools, quota=True, infra="quota",
                                 retry_after=wait or agent.retry_after_seconds(msg) or 900)
    if AUTH_RE.search(msg):
        mark_broken(msg)
        emit({"tipo": "erro", "resumo": f"Claude: conta recusada — {msg[:160]} (veja Motores > Claude)"})
        return agent.AgentResult(False, partial, time.time() - t0, tokens, error=f"claude: conta recusada: {msg}", tools=tools, quota=True, infra="modelo", retry_after=BROKEN_FOR)
    kind = agent.classify_infra(msg)
    emit({"tipo": "erro", "resumo": f"falha no Claude: {msg[:200]}"})
    return agent.AgentResult(False, partial, time.time() - t0, tokens, error=msg, tools=tools, quota=bool(kind), infra=kind, retry_after=60 if kind else 0)


def call_claude(prompt: str, cwd: Path, model: str, timeout: int = 900, on_event: Optional[Callable[[Dict], None]] = None,
                tools: str = TOOLS, system: str = SYSTEM) -> "agent.AgentResult":
    t0 = time.time()

    def emit(e: Dict) -> None:
        if on_event:
            try:
                on_event(e)
            except Exception:
                pass

    s = _Stream(emit)
    if agent._STOP.is_set():
        return agent.AgentResult(False, "", 0, error="interrompido pelo usuário")
    try:
        p = subprocess.Popen(command(model, tools, system), cwd=str(cwd), env=child_env(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True, start_new_session=True, bufsize=1)
    except OSError as e:
        msg = f"claude: não consegui rodar o Claude Code ({e}); instale-o e faça login com `claude`"
        mark_broken(msg)
        return agent.AgentResult(False, "", 0, error=msg, quota=True, infra="modelo", retry_after=BROKEN_FOR)
    with agent._LOCK:
        agent._ACTIVE.append(p)
    errbuf: List[str] = []

    def feed_stdin() -> None:
        try:
            p.stdin.write(prompt)
            p.stdin.close()
        except (OSError, ValueError):
            pass
    threading.Thread(target=feed_stdin, daemon=True).start()
    reader = threading.Thread(target=lambda: errbuf.append(p.stderr.read()), daemon=True)
    reader.start()
    timer = threading.Timer(timeout, lambda: _kill(p))
    timer.start()
    plain: List[str] = []
    try:
        for line in p.stdout:
            try:
                ev = json.loads(line)
            except ValueError:
                plain.append(line.strip())
                continue
            if isinstance(ev, dict):
                s.feed(ev)
            if s.looped:
                _kill(p)
                break
        p.wait()
        reader.join(timeout=2)
    finally:
        timer.cancel()
        for pipe in (p.stdout, p.stderr):
            try:
                pipe.close()
            except Exception:
                pass
        with agent._LOCK:
            if p in agent._ACTIVE:
                agent._ACTIVE.remove(p)
    partial = "\n".join(s.texts)
    if agent._STOP.is_set():
        return agent.AgentResult(False, partial, time.time() - t0, s.tokens(), error="interrompido pelo usuário", tools=s.tools)
    if s.looped:
        emit({"tipo": "erro", "resumo": s.looped})
        return agent.AgentResult(False, partial, time.time() - t0, s.tokens(), error=s.looped, tools=s.tools)
    if time.time() - t0 >= timeout:
        return agent.AgentResult(False, partial, time.time() - t0, s.tokens(), error=f"timeout de {timeout}s", tools=s.tools)
    r = s.result
    if r is None:
        return _fail((errbuf[0] if errbuf else "") or "\n".join(plain)[-400:] or f"saiu sem resultado (exit {p.returncode})", t0, s, on_event, model)
    if r.get("is_error") or r.get("subtype") != "success":
        return _fail(str(r.get("result") or "; ".join(map(str, r.get("errors") or [])) or r.get("subtype") or ""), t0, s, on_event, model)
    clear_broken()
    text = str(r.get("result") or partial)
    if text.strip():
        emit({"tipo": "resposta", "resumo": text.strip()[:1200]})
    cost = float(r.get("total_cost_usd") or 0.0) if load_auth()["auth"] == "api" else 0.0      # na assinatura não há cobrança por chamada
    return agent.AgentResult(True, text, time.time() - t0, s.tokens(), tools=s.tools, cost=cost)


# ---------------- testar conexão e tela ----------------
def test_connection(model: str = "claude-sonnet-5-5-low", timeout: int = 90) -> Dict[str, Any]:
    """Chamada mínima de verdade (poucos mil tokens), sem ferramentas, numa pasta vazia. Devolve o erro real quando falha."""
    if not cli_path():
        return {"ok": False, "erro": "o Claude Code (comando `claude`) não está instalado nesta máquina", "ms": 0, "tokens": 0, "quota": False, "retry_after": 0}
    from . import claudemotor
    with tempfile.TemporaryDirectory(prefix="autodev-claude-") as d:
        r = call_claude("Responda apenas: ok", Path(d), model, timeout, tools="", system="Responda em uma palavra.")
    claudemotor.note(model, r.tokens, "teste", r.ok)
    return {"ok": r.ok, "erro": "" if r.ok else r.error, "ms": int(r.seconds * 1000), "tokens": r.tokens, "quota": r.infra == "quota",
            "retry_after": r.retry_after, "modelo": split_model(model)[0]}


_ACCOUNT: Dict[str, Any] = {"t": 0.0, "v": None}


def login_info(ttl: float = 60.0) -> Dict[str, Any]:
    """`claude auth status` (não gasta token). Só os campos que a tela mostra: nunca e-mail nem organização."""
    if _ACCOUNT["v"] is not None and time.time() - _ACCOUNT["t"] < ttl:
        return _ACCOUNT["v"]
    out = {"logged": False, "plan": ""}
    if cli_path():
        env = {k: v for k, v in child_env().items() if not k.startswith("ANTHROPIC_")}
        try:
            r = subprocess.run([cli_path(), "auth", "status"], capture_output=True, text=True, timeout=15, env=env)
            d = json.loads(r.stdout)
            out = {"logged": bool(d.get("loggedIn")), "plan": str(d.get("planTier") or d.get("subscriptionType") or "")}
        except (OSError, ValueError, subprocess.SubprocessError, AttributeError):
            pass
    _ACCOUNT.update(t=time.time(), v=out)
    return out


def view(now: Optional[float] = None) -> Dict[str, Any]:
    a = load_auth()
    return {"cli": bool(cli_path()), "auth": a["auth"], "chave": mask(a["key"]), "login": login_info(), "erro": broken(now),
            "plano": plan_usage(now), "arquivo": str(auth_file())}
