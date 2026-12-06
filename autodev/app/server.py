"""O APLICATIVO (harness): servidor local (só 127.0.0.1, sem dependências) + painel ao vivo.
Abre com um clique, retoma o trabalho sozinho e mostra o que está acontecendo de fato (ferramentas do agente, eventos, testes)."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from .. import agent, blackbox, diagnose, learning, memory, priority, planner, requirements, suggestions, visual
from .. import claude_agent, claudemotor, credits, deepseekkeys, groqkeys, keyvault, modelmem, pings, runopts, sensekeys, supervisor, usage
from ..orchestrator import Orchestrator
from ..project import Project, ProjectError, home, known_projects, worker_is_repo_safe
from ..store import Store

ROOT = Path(__file__).resolve().parents[2]
PKG_PARENT = ROOT      # pasta que contém o pacote `autodev` (os projetos podem estar em outra raiz)
UI = Path(__file__).with_name("ui.html")
WIDGET = ROOT / "autodev" / "templates" / "feedback" / "autodev-feedback.js"


def _alive(pid: Optional[int]) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
        stat = Path(f"/proc/{pid}/stat").read_text().split(")")[-1].split()[0]
        return stat != "Z"
    except (ProcessLookupError, PermissionError, FileNotFoundError, OSError):
        return False


def _read_from(path: Path, offset: int, first_tail: int = 60000, cap: int = 400000) -> Tuple[str, int]:
    """Lê o arquivo a partir de um offset (só linhas completas). offset<0 = só o final."""
    if not path.exists():
        return "", 0
    size = path.stat().st_size
    with path.open("rb") as f:
        if offset < 0:
            offset = max(0, size - first_tail)
            f.seek(offset)
            if offset:
                f.readline()
                offset = f.tell()
        else:
            offset = min(offset, size)
            f.seek(offset)
        data = f.read(cap)
    cut = data.rfind(b"\n") + 1
    return data[:cut].decode("utf-8", "replace"), offset + cut


class Harness:
    def __init__(self, root: Path = ROOT):
        self.root = root
        self.on_reopen = None          # preenchido por serve(): pede ao servidor para terminar e se relançar
        self.procs: Dict[str, subprocess.Popen] = {}
        self.fb_dir = home() / "harness" / "feedback"
        self.err_log = home() / "harness" / "ui-errors.log"
        self.last_box = 0.0
        self.rate: Dict[str, List[float]] = {}
        self.products: Dict[str, Tuple[subprocess.Popen, int]] = {}
        self.notified: set = set()
        self.orch = Orchestrator(self)
        self.pilot = supervisor.Supervisor(self)
        self.pinger = pings.Pinger(self)

    def groq_api(self, method: str, path: str, b: Dict[str, Any]) -> Dict[str, Any]:
        """Chaves Groq (rodízio) e opção 'sem parar até a cota acabar'. Nunca devolve a chave inteira."""
        try:
            if path == "/api/runopts":
                if method == "POST":
                    if "unlimited" in b:
                        runopts.set_unlimited(bool(b.get("unlimited")))
                    if "autopilot" in b:
                        runopts.set_autopilot(bool(b.get("autopilot")))
                    if "gemini" in b:
                        runopts.set_gemini(bool(b.get("gemini")))
                        usage._cache["v"] = None
                return {"ok": True, "unlimited": runopts.unlimited(), "autopilot": runopts.autopilot(), "gemini": runopts.gemini_on()}
            if method == "POST" and path in ("/api/keys/add", "/api/groq/add", "/api/sense/add"):
                text = str(b.get("text", ""))                                   # uma caixa só: o prefixo diz o provedor (sk-ant- = Claude, gsk_ = Groq, sk- = DeepSeek/SenseNova)
                anth, text = claude_agent.take_keys(text)                       # as da Anthropic saem primeiro (também começam com sk-)
                if anth:
                    claude_agent.set_auth(key=anth[-1])
                g, n, ds = groqkeys.add_keys(text), sensekeys.add_keys(text), deepseekkeys.add_keys(text)
                if not anth and not g["encontradas"] and not n["encontradas"] and not ds["encontradas"]:
                    return {"ok": False, "erro": "não achei nenhuma chave. Anthropic começa com sk-ant-, Groq com gsk_, DeepSeek e SenseNova com sk-. Cole o texto com as chaves.", **groqkeys.view(), "sense": sensekeys.view(), "deepseek": deepseekkeys.view()}
                if anth and not (g["encontradas"] or n["encontradas"] or ds["encontradas"]):
                    return {"ok": True, "added": 1, "duplicadas": 0, "claude_novas": 1, "groq_novas": 0, "sense_novas": 0, "deepseek_novas": 0,
                            "claude": claudemotor.summary(), **groqkeys.view(), "sense": sensekeys.view(), "deepseek": deepseekkeys.view()}
                return {"ok": True, "added": g["added"] + n["added"] + ds["added"], "duplicadas": g["duplicadas"] + n["duplicadas"] + ds["duplicadas"],
                        "groq_novas": g["added"], "sense_novas": n["added"], "deepseek_novas": ds["added"],
                        **groqkeys.view(), "sense": sensekeys.view(), "deepseek": deepseekkeys.view()}
            if method == "POST" and path == "/api/deepseek/remove":
                return {"ok": deepseekkeys.remove_key(str(b.get("id", ""))), "deepseek": deepseekkeys.view()}
            if method == "POST" and path == "/api/deepseek/options":
                deepseekkeys.set_options(b.get("enabled"), b.get("use"), b.get("models") if isinstance(b.get("models"), dict) else None)
                return {"ok": True, "deepseek": deepseekkeys.view()}
            if method == "POST" and path == "/api/deepseek/test":
                ids = [str(b["id"])] if b.get("id") else [k["id"] for k in deepseekkeys.load()["keys"]]
                return {"ok": True, "testes": {i: deepseekkeys.test_key(i) for i in ids}, "deepseek": deepseekkeys.view()}
            if method == "POST" and path == "/api/deepseek/balance":                    # saldo real, de graça
                return {"ok": True, "saldos": deepseekkeys.refresh_balances(force=True), "deepseek": deepseekkeys.view()}
            if method == "POST" and path == "/api/sense/remove":
                return {"ok": sensekeys.remove_key(str(b.get("id", ""))), "sense": sensekeys.view()}
            if method == "POST" and path == "/api/sense/options":
                sensekeys.set_options(b.get("enabled"), b.get("use"), b.get("models"))
                return {"ok": True, "sense": sensekeys.view()}
            if method == "POST" and path == "/api/sense/test":
                ids = [str(b["id"])] if b.get("id") else [k["id"] for k in sensekeys.load()["keys"]]
                return {"ok": True, "testes": {i: sensekeys.test_key(i) for i in ids}, "sense": sensekeys.view()}
            if method == "POST" and path == "/api/groq/remove":
                return {"ok": groqkeys.remove_key(str(b.get("id", ""))), **groqkeys.view()}
            if method == "POST" and path == "/api/groq/options":
                groqkeys.set_options(b.get("enabled"), b.get("use"), b.get("model"), b.get("models"))
                return {"ok": True, **groqkeys.view()}
            if method == "POST" and path == "/api/groq/test":
                ids = [str(b["id"])] if b.get("id") else [k["id"] for k in groqkeys.load()["keys"]]
                return {"ok": True, "testes": {i: groqkeys.test_key(i) for i in ids}, **groqkeys.view()}
            if method == "GET" and path == "/api/groq":
                return {"ok": True, "unlimited": runopts.unlimited(), "autopilot": runopts.autopilot(), "gemini": runopts.gemini_on(), "claude": claudemotor.summary(),
                        "sense": sensekeys.view(), "deepseek": deepseekkeys.view(), "memoria": modelmem.summary(), **groqkeys.view()}
            if method == "GET" and path == "/api/credits":
                return {"ok": True, **credits.summary()}
            if path == "/api/pings":
                if method == "POST":
                    if not self.pinger.run_now(b.get("models") if isinstance(b.get("models"), list) else None):
                        return {"ok": False, "erro": "já estou verificando; aguarde o fim", **self.pinger.view()}
                return {"ok": True, **self.pinger.view()}
            if path == "/api/claude":
                if method == "POST":
                    claudemotor.set_options(b.get("enabled"), b.get("mode"), b.get("daily_cap"))
                return {"ok": True, "claude": claudemotor.summary()}
            if method == "POST" and path == "/api/claude/auth":                      # conta: assinatura logada ou chave de API (key="" remove)
                claude_agent.set_auth(b.get("auth"), b.get("key") if isinstance(b.get("key"), str) else None)
                agent.clear_cooling("claude")
                claudemotor.clear_cool()
                return {"ok": True, "claude": claudemotor.summary()}
            if method == "POST" and path == "/api/claude/test":                      # chamada real e pequena; devolve o erro verdadeiro
                claude_agent._ACCOUNT["v"] = None
                res = claude_agent.test_connection()
                if res["ok"]:
                    agent.clear_cooling("claude")
                    claudemotor.clear_cool()
                elif res["quota"]:
                    claudemotor.mark_cool(max(60, res["retry_after"]))
                return {"ok": True, "teste": res, "claude": claudemotor.summary()}
        except (ValueError, KeyError, TypeError) as e:
            return {"ok": False, "erro": str(e)}
        return {"ok": False, "erro": "rota desconhecida"}

    def usage(self) -> Dict[str, Any]:
        dirs = []
        for d in self.projects().values():
            try:
                dirs.append(Project(d).state_dir)
            except ProjectError:
                pass
        return usage.cached(dirs)

    # ---------- projetos ----------
    def projects(self) -> Dict[str, Path]:
        return known_projects(self.root)

    def project(self, name: str) -> Project:
        d = self.projects().get(name)
        if not d:
            raise ProjectError(f"projeto '{name}' não encontrado")
        return Project(d)

    def runner(self, p: Project) -> Dict[str, Any]:
        f = p.state_dir / "app_run.json"
        info = json.loads(f.read_text()) if f.exists() else {}
        pr = self.procs.get(p.name)
        if pr is not None and pr.poll() is not None:      # colhe o zumbi: processo filho terminou
            info["exit"] = pr.returncode
            self.procs.pop(p.name, None)
            info["pid"] = None
        running = _alive(info.get("pid")) and (pr is None or pr.poll() is None)
        if not running and info.get("pid") and info["pid"] not in self.notified and info.get("started") and time.time() - info["started"] > 5:
            self.notified.add(info["pid"])
            self._notify(p, info)
        return {"running": running, "pid": info.get("pid") if running else None, "since": info.get("started"),
                "cmd": info.get("cmd"), "lastExit": info.get("exit")}

    def _notify(self, p: Project, info: Dict[str, Any]) -> None:
        """Avisa no desktop quando o trabalho termina (você não precisa ficar olhando a tela)."""
        try:
            c = Store(p.state_dir, p.name).counts()
            bad = c.get("failed", 0)
            msg = f"{c.get('done', 0)} concluída(s)" + (f", {bad} falhou(aram) — veja a caixa-preta" if bad else "") + (f", {c.get('pending', 0)} na fila" if c.get("pending") else "")
            subprocess.Popen(["notify-send", "-u", "critical" if bad else "normal", f"AutoDev · {p.name} terminou", msg],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass

    # ---------- o PRODUTO que está sendo construído ----------
    def product_info(self, name: str) -> Dict[str, Any]:
        cur = self.products.get(name)
        if cur and cur[0].poll() is not None:
            self.products.pop(name, None)
            cur = None
        return {"running": bool(cur), "url": f"http://127.0.0.1:{cur[1]}/" if cur else None}

    def product_start(self, name: str) -> Dict[str, Any]:
        p = self.project(name)
        if not (p.cfg.get("product") or {}).get("serve_cmd"):
            return {"ok": False, "erro": "esta pasta não tem um produto web para abrir (use 'Abrir pasta no sistema')"}
        info = self.product_info(name)
        if info["running"]:
            return {"ok": True, **info}
        proc, port, err = visual.start_product(p)
        if not proc:
            return {"ok": False, "erro": err}
        self.products[name] = (proc, port)
        return {"ok": True, **self.product_info(name)}

    def product_stop(self, name: str) -> Dict[str, Any]:
        cur = self.products.pop(name, None)
        if cur:
            visual.stop(cur[0])
        return {"ok": True}

    def stop_all_products(self) -> None:
        for name in list(self.products):
            self.product_stop(name)

    def open_folder(self, name: str) -> Dict[str, Any]:
        p = self.project(name)
        subprocess.Popen(["xdg-open", str(p.dir)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {"ok": True}

    def retry(self, name: str, tid: str, note: str) -> Dict[str, Any]:
        p = self.project(name)
        if self.runner(p)["running"]:
            return {"ok": False, "erro": "pare o trabalho antes de reabrir uma tarefa"}
        store = Store(p.state_dir, p.name)
        t = store.get(tid)
        if not t:
            return {"ok": False, "erro": "tarefa não existe"}
        goal = t.get("goal", "")
        if note.strip():
            goal += f"\n\nORIENTAÇÃO DO USUÁRIO (vale mais que o resto): {note.strip()[:1500]}"
        store.update(tid, status="pending", attempts=0, error=None, replans=0, goal=goal)
        store.event("retry", task=tid, nota=note.strip()[:120])
        return {"ok": True}

    # ---------- controlar o processo de trabalho ----------
    def event(self, name: str, kind: str, **f: Any) -> None:
        p = self.project(name)
        Store(p.state_dir, p.name).event(kind, **f)

    def start(self, name: str, idea: Optional[str] = None, by_pilot: bool = False) -> Dict[str, Any]:
        p = self.project(name)
        if self.runner(p)["running"]:
            return {"ok": False, "erro": "já está trabalhando"}
        if not by_pilot:
            supervisor.resume(p.state_dir)                # o dono mandou iniciar: o piloto volta e o disjuntor zera
        for other, od in self.projects().items():          # duas pastas do mesmo repositório disputariam o mesmo git
            try:
                op = Project(od)
                if other != name and op.repo == p.repo:
                    r = self.runner(op)
                    if r["running"] and not worker_is_repo_safe(op.state_dir, r["pid"]):   # trabalhador antigo: não serializa o git
                        return {"ok": False, "erro": f"a pasta '{other}' (mesmo repositório git) está trabalhando com uma versão que não protege o git em paralelo; espere ou pare ela primeiro"}
            except ProjectError:
                pass
        store = Store(p.state_dir, p.name)
        if idea:
            with (p.state_dir / "ideas.jsonl").open("a") as f:
                f.write(json.dumps({"t": time.time(), "text": idea}, ensure_ascii=False) + "\n")
            args = ["do", idea]
        elif (p.state_dir / "goal.txt").exists():
            args = ["do", "--no-plan"]          # continua a fila e AVALIA se a ideia foi atendida
        elif store.ready() or store.tasks():
            args = ["run"]
        else:
            return {"ok": False, "erro": "nada para fazer: escreva uma ideia"}
        if args[0] == "do":
            args += ["--rounds", "12"]                       # pedido grande: muitas rodadas avaliar→fechar lacunas (o teto real é turnos/horas)
        args += runopts.budget_args()                         # teto generoso (250 turnos/6 h) ou, se o dono pediu, sem teto até a cota acabar
        cmd = [sys.executable, "-m", "autodev.cli", "-C", str(p.dir), *args]
        p.state_dir.mkdir(parents=True, exist_ok=True)
        log = open(p.state_dir / "runner.log", "a", buffering=1)
        log.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} $ {' '.join(cmd[2:])[:200]} ===\n")
        env = {**os.environ, "PYTHONPATH": f"{PKG_PARENT}:{os.environ.get('PYTHONPATH', '')}", "PYTHONUNBUFFERED": "1"}
        pr = subprocess.Popen(cmd, cwd=str(p.dir), stdout=log, stderr=subprocess.STDOUT, env=env, start_new_session=True)
        log.close()   # o filho já tem a sua cópia do descritor
        self.procs[p.name] = pr
        (p.state_dir / "app_run.json").write_text(json.dumps({"pid": pr.pid, "started": time.time(), "cmd": " ".join(args)[:300]}))
        store.event("app_start", comando=" ".join(args)[:120], pid=pr.pid)
        return {"ok": True, "pid": pr.pid}

    def _kill(self, pid: int) -> None:
        os.kill(pid, signal.SIGTERM)

        def hard():
            time.sleep(10)
            if _alive(pid):
                try:
                    os.killpg(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        threading.Thread(target=hard, daemon=True).start()

    def stop(self, name: str) -> Dict[str, Any]:
        """Parar é decisão do DONO: pausa o piloto automático para ele não brigar (Iniciar/Reiniciar o religa)."""
        p = self.project(name)
        supervisor.pause(p.state_dir, "parado por você")
        r = self.runner(p)
        if not r["running"]:
            return {"ok": True, "obs": "já estava parado"}
        pid = r["pid"]
        Store(p.state_dir, p.name).event("app_stop", pid=pid)
        self._kill(pid)
        return {"ok": True}

    def restart(self, name: str, by_pilot: bool = False, wait: float = 25.0) -> Dict[str, Any]:
        """Reinicia o trabalhador (para carregar código novo, destravar ou recomeçar limpo): para, espera sair e inicia de novo.
        O estado das tarefas fica salvo; a que estava rodando volta para a fila. Não pausa o piloto."""
        p = self.project(name)
        r = self.runner(p)
        if r["running"]:
            Store(p.state_dir, p.name).event("app_restart", pid=r["pid"], por="piloto" if by_pilot else "dono")
            self._kill(r["pid"])
            end = time.time() + wait
            while time.time() < end and _alive(r["pid"]):
                time.sleep(0.5)
            if _alive(r["pid"]):
                return {"ok": False, "erro": "o trabalhador não saiu a tempo; tente de novo"}
        return self.start(name, by_pilot=by_pilot)

    def new_project(self, name: str, idea: str) -> Dict[str, Any]:
        slug = re.sub(r"[^a-z0-9_-]+", "-", name.lower()).strip("-")[:40] or "projeto"
        d = self.root / "projetos" / slug
        if (d / "autodev.json").exists():
            return {"ok": False, "erro": f"o projeto '{slug}' já existe"}
        Project.init(d)
        res = self.start(slug, idea)
        return {**res, "projeto": slug}

    # ---------- pastas (workspaces), como no harness do DeepSeek ----------
    def add_folder(self, path: str) -> Dict[str, Any]:
        d = Path(os.path.expanduser(path.strip())).resolve()
        if not str(d) or str(d) == "/":
            return {"ok": False, "erro": "pasta inválida"}
        if d.exists() and not d.is_dir():
            return {"ok": False, "erro": "isso é um arquivo, não uma pasta"}
        try:
            p = Project.init(d)
        except Exception as e:
            return {"ok": False, "erro": f"não consegui preparar a pasta: {e}"}
        return {"ok": True, "projeto": p.name, "dir": str(p.dir)}

    def remove_folder(self, name: str) -> Dict[str, Any]:
        d = self.projects().get(name)
        if not d:
            return {"ok": False, "erro": "não encontrada"}
        if self.runner(Project(d))["running"]:
            return {"ok": False, "erro": "pare o trabalho antes de tirar a pasta da lista"}
        f = home() / "projects.json"
        cur = json.loads(f.read_text()) if f.exists() else []
        f.write_text(json.dumps([x for x in cur if Path(x).resolve() != Path(d).resolve()], indent=1))
        return {"ok": True, "obs": "só saiu da lista; os arquivos da pasta não foram tocados"}

    def fs(self, path: str) -> Dict[str, Any]:
        d = Path(os.path.expanduser(path or "~")).resolve()
        if not d.is_dir():
            d = d.parent if d.parent.is_dir() else Path.home()
        subs = []
        try:
            for c in sorted(d.iterdir(), key=lambda x: x.name.lower()):
                if c.is_dir() and not c.name.startswith("."):
                    subs.append({"name": c.name, "path": str(c), "project": (c / "autodev.json").exists()})
        except PermissionError:
            pass
        return {"path": str(d), "parent": str(d.parent) if d.parent != d else None, "dirs": subs[:400], "isProject": (d / "autodev.json").exists()}

    def suggest(self, name: str, text: str) -> Dict[str, Any]:
        """Caixa de sugestões: guarda na hora, mesmo com o AutoDev trabalhando; ele planeja entre uma tarefa e outra."""
        p = self.project(name)
        try:
            item = suggestions.add(p, text)
        except ValueError as e:
            return {"ok": False, "erro": str(e)}
        Store(p.state_dir, p.name).event("sugestao_recebida", id=item["id"], texto=item["text"][:160])
        return {"ok": True, "item": item, "rodando": self.runner(p)["running"]}

    def resolve(self, name: str, by_pilot: bool = False) -> Dict[str, Any]:
        """'Resolver sozinho': reabre TODAS as tarefas falhas (com a triagem e a memória atuais) e retoma o trabalho. Só o que depende de
        decisão de produto fica esperando você."""
        p = self.project(name)
        if self.runner(p)["running"]:
            return {"ok": False, "erro": "já está trabalhando"}
        store = Store(p.state_dir, p.name)
        ids = []
        for t in store.tasks():
            if t["status"] == "failed" and not diagnose.diagnose(t)["precisa_de_voce"]:
                store.update(t["id"], status="pending", attempts=0, replans=0, error=None, revives=0)
                ids.append(t["id"])
        for s in suggestions.load(p):
            if s["status"] == "erro":
                suggestions.retry(p, s["id"])
        (p.state_dir / "needs.json").unlink(missing_ok=True)
        store.event("resolver_sozinho", tarefas=",".join(ids))
        res = self.start(name, by_pilot=by_pilot)
        return {**res, "reabertas": ids}

    def memory_add(self, name: str, text: str, kind: str = "decisao") -> Dict[str, Any]:
        """O dono fixa uma decisão/regra: entra em TODA tarefa e plano daqui pra frente (e só o dono revoga)."""
        p = self.project(name)
        mid = memory.add(p.state_dir, kind if kind in ("decisao", "regra") else "decisao", text, source="dono", pin=True)
        if not mid:
            return {"ok": False, "erro": "texto curto demais (mínimo 12 caracteres)"}
        Store(p.state_dir, p.name).event("memoria_gravada", itens=mid, fonte="dono")
        return {"ok": True, "id": mid}

    def memory_revoke(self, name: str, mid: str) -> Dict[str, Any]:
        return {"ok": memory.unpin(self.project(name).state_dir, mid)}

    def suggest_retry(self, name: str, sid: str) -> Dict[str, Any]:
        return {"ok": suggestions.retry(self.project(name), sid)}

    def ideas(self, p: Project) -> List[Dict[str, Any]]:
        f = p.state_dir / "ideas.jsonl"
        return [json.loads(l) for l in f.read_text().splitlines() if l.strip()] if f.exists() else []

    def timeline(self, name: str, since: float = 0.0, limit: int = 500) -> Dict[str, Any]:
        """Conversa unificada: ideias do usuário + ferramentas do agente (ao vivo) + eventos do sistema, em ordem de tempo."""
        p = self.project(name)
        s = Store(p.state_dir, p.name)
        items: List[Dict[str, Any]] = []
        for i in self.ideas(p):
            if i["t"] >= since:
                items.append({"src": "idea", **i})
        for i in suggestions.load(p):
            if i["t"] >= since:
                items.append({"src": "idea", "kind": "sugestao", "t": i["t"], "text": f"Sugestão {i['id']}: {i['text']}"})
        gem = runopts.gemini_on()
        text, _ = _read_from(s.live_file, -1, first_tail=500000, cap=600000)
        for l in text.splitlines():
            try:
                j = json.loads(l)
            except ValueError:
                continue
            if not gem and j.get("tipo") in ("cota", "erro") and "gemini" in str(j.get("resumo", "")):
                continue                                          # aviso antigo de um motor cancelado: só polui o histórico
            if j.get("t", 0) >= since:
                items.append({"src": "live", **j})
        text, _ = _read_from(s.events_file, -1, first_tail=200000, cap=300000)
        for l in text.splitlines():
            try:
                j = json.loads(l)
                t = j.get("t") or time.mktime(time.strptime(j["ts"], "%Y-%m-%d %H:%M:%S"))
            except (ValueError, KeyError):
                continue
            if t >= since and j.get("kind") not in ("plan_turn", "assess_turn", "triage_turn", "requisitos_turn"):
                if not gem and j.get("kind") == "attempt_failed" and str(j.get("model", "")).startswith("gemini"):
                    j.pop("model")                                # era o nome do degrau, não quem respondeu
                items.append({"src": "event", "t": t, **j})
        items.sort(key=lambda x: x["t"])
        return {"items": items[-limit:], "now": time.time()}

    # ---------- leitura de estado ----------
    def state(self, name: str) -> Dict[str, Any]:
        p = self.project(name)
        store = Store(p.state_dir, p.name)
        tasks = store.tasks()
        status = json.loads(store.status_file.read_text()) if store.status_file.exists() else {}
        fbdir = p.dir / p.cfg.get("product", {}).get("feedback_dir", "feedback")
        reqs = requirements.load(p)
        try:
            needs = json.loads((p.state_dir / "needs.json").read_text()) if (p.state_dir / "needs.json").exists() else None
        except (ValueError, OSError):
            needs = None
        return {
            "stop": diagnose.stop_reason(store.tail_events(300), self.runner(p)["running"]), "autopilot": self.pilot.info(name),
            "problems": diagnose.problems(tasks, needs, suggestions.load(p)),
            "memory": [i for i in memory.load(p.state_dir) if i["kind"] in ("decisao", "regra") or i.get("pin")][-40:], "memoryTotal": len(memory.load(p.state_dir)),
            "globalMemory": len(memory.gload()), "learning": learning.summary(store), "orphans": [i["id"] for i in priority.orphans(tasks, reqs)], "suggestions": suggestions.load(p), "requirements": reqs["items"] if reqs else [], "coverage": requirements.coverage(reqs) if reqs else None, "needs": needs,
            "project": p.name, "dir": str(p.dir), "runner": self.runner(p),
            "goal": (p.state_dir / "goal.txt").read_text()[:400] if (p.state_dir / "goal.txt").exists() else "",
            "counts": store.counts(), "total": len(tasks), "active": status.get("active", {}), "suite": status.get("suite", {}),
            "tasks": [{k: t.get(k) for k in ("id", "title", "kind", "status", "attempts", "model", "error", "depends_on", "commit", "origin", "replans")} for t in tasks],   # texto longo (goal/spec) só em /api/task
            "lessons": store.lessons(6), "now": time.time(), "isProduct": bool(p.cfg.get("product")), "codeFiles": len(planner.code_files(p.dir)),
            "product": {**self.product_info(name), "canRun": bool((p.cfg.get("product") or {}).get("serve_cmd"))},
            "pendingFeedback": len([f for f in fbdir.glob("fb-*.json") if '"status": "novo"' in f.read_text()]) if fbdir.exists() else 0,
        }

    def task(self, name: str, tid: str) -> Dict[str, Any]:
        p = self.project(name)
        store = Store(p.state_dir, p.name)
        d = store.dir / "transcripts" / tid
        files = []
        for f in sorted(d.glob("*.md")) if d.exists() else []:
            txt = f.read_text(errors="ignore")
            resp = txt.split("## Resposta do agente\n", 1)[-1].split("\n## Prompt enviado", 1)[0].strip()
            files.append({"file": f.name, "head": txt.split("\n\n", 1)[0][:300], "resposta": resp[:300]})
        return {"task": store.get(tid), "transcripts": files}

    def transcript(self, name: str, tid: str, file: str) -> str:
        p = self.project(name)
        f = (p.state_dir / "transcripts" / tid / Path(file).name)
        return f.read_text(errors="ignore")[:200000] if f.exists() else "(não encontrado)"

    def doctor(self) -> Dict[str, Any]:
        def run(cmd):
            try:
                r = subprocess.run(cmd, capture_output=True, text=True, timeout=8)
                return (r.stdout + r.stderr).strip().splitlines()[0][:120] if (r.stdout + r.stderr).strip() else "ok"
            except Exception as e:
                return f"AUSENTE ({e})"
        return {"claude": run(["claude", "--version"]), **({"agy": run(["agy", "--version"])} if runopts.gemini_on() else {}),
                "node": run(["node", "--version"]), "git": run(["git", "--version"]),
                "python": sys.version.split()[0], "disco_livre_mb": shutil.disk_usage(self.root).free // 2**20,
                "projetos": {k: str(v) for k, v in self.projects().items()}, "raiz": str(self.root), "estado": str(home())}

    # ---------- caixa-preta ----------
    def blackboxes(self, name: str) -> List[Dict[str, Any]]:
        p = self.project(name)
        return [{"file": f.name, "kb": f.stat().st_size // 1024, "when": time.strftime("%d/%m %H:%M:%S", time.localtime(f.stat().st_mtime))}
                for f in sorted(blackbox.dir_for(p).glob(f"{p.name}-*.zip"), reverse=True)]

    # ---------- feedback do PRÓPRIO harness (mesmo contrato do produto) ----------
    def feedback_save(self, body: Dict[str, Any], key: str, ip: str) -> Tuple[int, Dict[str, Any]]:
        now = time.time()
        marks = [t for t in self.rate.get(ip, []) if now - t < 3600]
        if len(marks) >= 60:
            return 429, {"erro": "muitos envios"}
        self.rate[ip] = marks + [now]
        text = str(body.get("text", "")).strip()
        if not text or len(text) > 8000:
            return 400, {"erro": "texto vazio ou maior que 8000 caracteres"}
        if len(json.dumps(body.get("state", None))) > 2 * 1024 * 1024:
            return 413, {"erro": "estado grande demais"}
        shot = body.get("screenshot")
        shot = shot if isinstance(shot, str) and re.match(r"data:image/(jpeg|png|webp);base64,", shot) and len(shot) < 400000 else None
        base = {"text": text, "expected": str(body.get("expected", ""))[:2000], "page": str(body.get("page", ""))[:200],
                "screen": body.get("screen") if isinstance(body.get("screen"), dict) else {}, "state": body.get("state"), "screenshot": shot}
        self.fb_dir.mkdir(parents=True, exist_ok=True)
        sha = lambda s: hashlib.sha256(s.encode()).hexdigest()
        fid = body.get("id")
        if fid:
            if not re.fullmatch(r"fb-\d{14}-[a-f0-9]{6}", str(fid)) or not (self.fb_dir / f"{fid}.json").exists():
                return 404, {"erro": "feedback não existe"}
            cur = json.loads((self.fb_dir / f"{fid}.json").read_text())
            if not key or not hmac.compare_digest(sha(key), cur["keyHash"]):
                return 403, {"erro": "chave inválida"}
            cur.update(base); cur["updated"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            (self.fb_dir / f"{fid}.json").write_text(json.dumps(cur, indent=2, ensure_ascii=False))
            return 200, {"id": fid, "atualizado": True}
        fid = f"fb-{time.strftime('%Y%m%d%H%M%S')}-{secrets.token_hex(3)}"
        k = secrets.token_hex(16)
        rec = {"id": fid, "status": "novo", "created": time.strftime("%Y-%m-%dT%H:%M:%S"), "keyHash": sha(k), "tasks": [], **base}
        proj = (base["state"] or {}).get("project") if isinstance(base["state"], dict) else None
        if proj in self.projects() and now - self.last_box > 20:      # tudo já fica na caixa-preta
            self.last_box = now
            try:
                rec["blackbox"] = blackbox.bundle(self.project(proj), f"feedback-{fid[-6:]}").name
            except Exception as e:
                rec["blackbox"] = f"falhou: {e}"
        (self.fb_dir / f"{fid}.json").write_text(json.dumps(rec, indent=2, ensure_ascii=False))
        return 200, {"id": fid, "key": k}

    def feedback_list(self) -> List[Dict[str, Any]]:
        out = []
        for f in sorted(self.fb_dir.glob("fb-*.json"), reverse=True) if self.fb_dir.exists() else []:
            j = json.loads(f.read_text())
            out.append({"id": j["id"], "status": j["status"], "created": j["created"], "text": j["text"][:200], "blackbox": j.get("blackbox")})
        return out

    def ui_error(self, body: Dict[str, Any]) -> None:
        self.err_log.parent.mkdir(parents=True, exist_ok=True)
        with self.err_log.open("a") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {json.dumps(body, ensure_ascii=False)[:1500]}\n")


def make_handler(h: Harness):
    class H(BaseHTTPRequestHandler):
        server_version = "AutoDevHarness"

        def log_message(self, *a):
            pass

        def _json(self, obj: Any, code: int = 200, etag: str = ""):
            data = json.dumps(obj, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("content-type", "application/json; charset=utf-8")
            self.send_header("cache-control", "no-store")
            if etag:
                self.send_header("etag", etag)
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _json_if_changed(self, obj: Dict[str, Any], volatile: str):
            """A tela pergunta a cada 1,5 s: se nada além do relógio mudou, 304 vazio (nada a baixar nem a interpretar)."""
            rest = json.dumps({k: v for k, v in obj.items() if k != volatile}, ensure_ascii=False).encode()
            tag = '"' + hashlib.sha1(rest).hexdigest() + '"'
            if self.headers.get("if-none-match") == tag:
                self.send_response(304)
                self.send_header("etag", tag)
                self.end_headers()
                return
            self._json(obj, etag=tag)

        def _body(self) -> Dict[str, Any]:
            n = int(self.headers.get("content-length") or 0)
            if n > 3 * 1024 * 1024:
                raise ValueError("corpo grande demais")
            return json.loads(self.rfile.read(n) or b"{}")

        def _local(self) -> bool:
            return self.client_address[0] in ("127.0.0.1", "::1")

        def _handle(self, method: str):
            if not self._local():
                return self._json({"erro": "só localhost"}, 403)
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            path = u.path
            try:
                if method == "GET" and path in ("/", "/index.html"):
                    data = UI.read_bytes()
                    self.send_response(200); self.send_header("content-type", "text/html; charset=utf-8")
                    self.send_header("content-length", str(len(data))); self.end_headers(); self.wfile.write(data); return
                if method == "GET" and path == "/autodev-feedback.js":
                    data = WIDGET.read_bytes()
                    self.send_response(200); self.send_header("content-type", "text/javascript; charset=utf-8")
                    self.send_header("content-length", str(len(data))); self.end_headers(); self.wfile.write(data); return
                if method == "GET" and path == "/api/slow":     # só para capturas de tela: segura o evento load
                    time.sleep(min(float(q.get("s", 1)), 10))
                    data = b"GIF89a\x01\x00\x01\x00\x00\x00\x00;"
                    self.send_response(200); self.send_header("content-type", "image/gif"); self.send_header("content-length", str(len(data)))
                    self.end_headers(); self.wfile.write(data); return
                if method == "GET" and path == "/api/ping":
                    return self._json({"autodev": True, "pid": os.getpid(), "started": STARTED})
                if method == "GET" and path == "/api/projects":
                    out = []
                    for name, d in h.projects().items():
                        try:
                            p = Project(d); s = Store(p.state_dir, p.name)
                            out.append({"name": name, "dir": str(d), "counts": s.counts(), "running": h.runner(p)["running"]})
                        except ProjectError as e:
                            out.append({"name": name, "dir": str(d), "erro": str(e)})
                    return self._json(out)
                if method == "GET" and path == "/api/state":
                    return self._json_if_changed(h.state(q["p"]), volatile="now")
                if method == "GET" and path in ("/api/live", "/api/events", "/api/runlog"):
                    p = h.project(q["p"]); s = Store(p.state_dir, p.name)
                    f = {"/api/live": s.live_file, "/api/events": s.events_file, "/api/runlog": p.state_dir / "runner.log"}[path]
                    text, off = _read_from(f, int(q.get("offset", -1)))
                    if path == "/api/runlog":
                        return self._json({"text": text, "offset": off})
                    return self._json({"lines": [json.loads(l) for l in text.splitlines() if l.strip().startswith("{")], "offset": off})
                if method == "GET" and path == "/api/timeline":
                    return self._json(h.timeline(q["p"], float(q.get("since", 0))))
                if method == "GET" and path == "/api/fs":
                    return self._json(h.fs(q.get("path", "")))
                if method == "POST" and path == "/api/product/start":
                    return self._json(h.product_start(self._body()["p"]))
                if method == "POST" and path == "/api/product/stop":
                    return self._json(h.product_stop(self._body()["p"]))
                if method == "POST" and path == "/api/open-folder":
                    return self._json(h.open_folder(self._body()["p"]))
                if method == "POST" and path == "/api/retry":
                    b = self._body(); return self._json(h.retry(b["p"], b["id"], b.get("note", "")))
                if method == "POST" and path == "/api/add-folder":
                    return self._json(h.add_folder(self._body().get("path", "")))
                if method == "POST" and path == "/api/remove-folder":
                    return self._json(h.remove_folder(self._body()["p"]))
                if method == "GET" and path == "/api/task":
                    return self._json(h.task(q["p"], q["id"]))
                if method == "GET" and path == "/api/transcript":
                    return self._json({"text": h.transcript(q["p"], q["task"], q["file"])})
                if method == "GET" and path == "/api/doctor":
                    return self._json(h.doctor())
                if method == "GET" and path == "/api/blackboxes":
                    return self._json(h.blackboxes(q["p"]))
                if method == "GET" and path == "/api/blackbox/download":
                    p = h.project(q["p"]); f = blackbox.dir_for(p) / Path(q["file"]).name
                    if not f.exists():
                        return self._json({"erro": "não existe"}, 404)
                    data = f.read_bytes()
                    self.send_response(200); self.send_header("content-type", "application/zip")
                    self.send_header("content-disposition", f'attachment; filename="{f.name}"')
                    self.send_header("content-length", str(len(data))); self.end_headers(); self.wfile.write(data); return
                if method == "GET" and path == "/api/product-feedback":
                    from .. import feedback as fb
                    p = h.project(q["p"])
                    return self._json([{"id": i["id"], "status": i["status"], "text": i["text"][:200], "page": i.get("page"), "tasks": i.get("tasks", [])} for i in fb.load_all(p)])
                if method == "GET" and path == "/api/feedback":
                    return self._json({"itens": h.feedback_list()})
                if method == "POST" and path == "/api/start":
                    b = self._body(); return self._json(h.start(b["p"], (b.get("idea") or "").strip() or None))
                if method == "POST" and path == "/api/suggest":
                    b = self._body(); return self._json(h.suggest(b["p"], b.get("text") or ""))
                if method == "POST" and path == "/api/app/reopen":      # "Reabrir app": o app se reinicia (veja serve); runners dos projetos seguem vivos
                    if not reopen_allowed(self.headers.get("host", ""), self.headers.get("x-autodev-intent", ""), self.server.server_address[1]):
                        return self._json({"ok": False, "erro": "pedido recusado: só a tela do AutoDev, neste computador, pode reabrir o app"}, 403)
                    if not h.on_reopen:
                        return self._json({"ok": False, "erro": "este app não sabe se reabrir (foi aberto de outro jeito); feche e abra pelo ícone"})
                    h.on_reopen()
                    return self._json({"ok": True})
                if method == "POST" and path == "/api/keys/export":     # as chaves inteiras, só para a tela do próprio app (veja keyvault.py)
                    if not keyvault.request_ok(self.headers.get("host", ""), self.headers.get("x-autodev-intent", ""), self.server.server_address[1]):
                        return self._json({"ok": False, "erro": "pedido recusado: só a tela do AutoDev, neste computador, pode ler as chaves"}, 403)
                    return self._json(keyvault.payload())
                if path.startswith(("/api/groq", "/api/sense", "/api/deepseek", "/api/claude")) or path in ("/api/runopts", "/api/keys/add", "/api/pings", "/api/credits"):
                    return self._json(h.groq_api(method, path, self._body() if method == "POST" else {}))
                if method == "GET" and path == "/api/usage":
                    return self._json(h.usage())
                if method == "POST" and path == "/api/usage/limit":
                    try:
                        usage.set_limit(self._body().get("limit"))
                    except (ValueError, TypeError) as e:
                        return self._json({"ok": False, "erro": str(e)})
                    return self._json({"ok": True, **h.usage()})
                if method == "GET" and path == "/api/overview":
                    return self._json(h.orch.overview())
                if method == "POST" and path == "/api/orch/enqueue":
                    return self._json(h.orch.enqueue(self._body()["p"]))
                if method == "POST" and path == "/api/orch/dequeue":
                    return self._json(h.orch.dequeue(self._body()["p"]))
                if method == "POST" and path == "/api/orch/max":
                    return self._json(h.orch.set_max(int(self._body().get("n", 2))))
                if method == "POST" and path == "/api/orch/auto":
                    return self._json(h.orch.set_auto(bool(self._body().get("on", True))))
                if method == "POST" and path == "/api/orch/stop-all":
                    stopped = [n for n in h.projects() if h.runner(h.project(n))["running"] and h.stop(n).get("ok")]
                    h.orch.set_auto(False)                      # parar tudo também pausa a abertura automática de vagas
                    return self._json({"ok": True, "parados": stopped, **h.orch.overview()})
                if method == "POST" and path == "/api/resolve":
                    return self._json(h.resolve(self._body()["p"]))
                if method == "POST" and path == "/api/memory-add":
                    b = self._body(); return self._json(h.memory_add(b["p"], b.get("text") or "", b.get("kind") or "decisao"))
                if method == "POST" and path == "/api/memory-revoke":
                    b = self._body(); return self._json(h.memory_revoke(b["p"], b.get("id") or ""))
                if method == "POST" and path == "/api/suggest-retry":
                    b = self._body(); return self._json(h.suggest_retry(b["p"], b.get("id") or ""))
                if method == "POST" and path == "/api/stop":
                    return self._json(h.stop(self._body()["p"]))
                if method == "POST" and path == "/api/restart":
                    return self._json(h.restart(self._body()["p"]))
                if method == "POST" and path == "/api/new-project":
                    b = self._body()
                    if not (b.get("idea") or "").strip():
                        return self._json({"ok": False, "erro": "escreva a ideia"})
                    return self._json(h.new_project(b.get("name") or b["idea"][:30], b["idea"].strip()))
                if method == "POST" and path == "/api/blackbox":
                    b = self._body(); f = blackbox.bundle(h.project(b["p"]), b.get("reason") or "manual")
                    return self._json({"ok": True, "file": f.name})
                if method == "POST" and path == "/api/ui-error":
                    h.ui_error(self._body()); return self._json({"ok": True})
                if method == "POST" and path == "/api/feedback":
                    code, obj = h.feedback_save(self._body(), self.headers.get("x-feedback-key", ""), self.client_address[0])
                    return self._json(obj, code)
                return self._json({"erro": f"rota desconhecida: {method} {path}"}, 404)
            except (KeyError, ProjectError) as e:
                return self._json({"erro": f"{type(e).__name__}: {e}"}, 400)
            except Exception as e:
                h.ui_error({"servidor": f"{method} {path}", "erro": repr(e)})
                return self._json({"erro": repr(e)}, 500)

        def do_GET(self):
            self._handle("GET")

        def do_POST(self):
            self._handle("POST")
    return H


DEFAULT_PORT = 47831          # incomum de propósito: portas como 3000/8000/8765 já são de outros programas
REOPEN_INTENT = "reopen-app"  # cabeçalho que só a tela do próprio app manda (outra página, em outro site, não consegue reiniciar o app)
STARTED = time.time()         # marca desta execução: a tela espera ela MUDAR para saber que o app novo subiu


def relaunch_argv(port: int, auto: bool, root: Path) -> List[str]:
    """Comando que recoloca o app de pé do jeito que estava: mesma porta (a aba aberta reconecta sozinha), mesma raiz, sem abrir outra aba."""
    return [sys.executable, "-m", "autodev.cli", "app", "--port", str(port), "--no-browser", "--root", str(root)] + ([] if auto else ["--no-auto"])


def reopen_allowed(host: str, intent: str, port: int) -> bool:
    return intent == REOPEN_INTENT and (host or "").lower() in (f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}")


def port_file() -> Path:
    return home() / "app.json"


def _ping(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=1.5) as r:
            return bool(json.loads(r.read()).get("autodev"))
    except Exception:
        return False


def running_port() -> Optional[int]:
    """Porta de um app AutoDev que já esteja de pé (confirmada por ping, não só pelo arquivo)."""
    try:
        info = json.loads(port_file().read_text())
        if _ping(info["port"]):
            return info["port"]
    except Exception:
        pass
    return None


def _bind(h: Harness, port: int) -> Tuple[ThreadingHTTPServer, int]:
    """Tenta a porta pedida e, se estiver ocupada por outro programa, a próxima livre (nunca morre por isso)."""
    last: Optional[Exception] = None
    for cand in list(range(port, port + 40)) + [0]:        # 0 = o sistema escolhe
        try:
            srv = ThreadingHTTPServer(("127.0.0.1", cand), make_handler(h))
            return srv, srv.server_address[1]
        except OSError as e:
            last = e
    raise RuntimeError(f"não achei nenhuma porta livre: {last}")


def _open(url: str) -> None:
    try:
        if webbrowser.open(url):
            return
    except Exception:
        pass
    try:
        subprocess.Popen(["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        print(f"abra no navegador: {url}")


def serve(port: int = 0, open_browser: bool = True, auto: bool = True, root: Path = ROOT) -> None:
    q = "?auto=1" if auto else ""
    up = running_port()
    if up:                                       # instância única: o segundo clique só traz a janela de volta
        print(f"AutoDev já está rodando em http://127.0.0.1:{up}/")
        if open_browser:
            _open(f"http://127.0.0.1:{up}/{q}")
        return
    h = Harness(root)
    h.orch.start()
    h.pilot.start()
    h.pinger.start()
    srv, real = _bind(h, port or DEFAULT_PORT)
    srv.daemon_threads = True
    reopen: List[bool] = []

    def _on_reopen() -> None:
        reopen.append(True)
        threading.Timer(0.4, srv.shutdown).start()           # depois de responder ao clique; shutdown() não pode ser chamado de dentro do laço
    h.on_reopen = _on_reopen
    port_file().parent.mkdir(parents=True, exist_ok=True)
    port_file().write_text(json.dumps({"port": real, "pid": os.getpid(), "started": time.time()}))
    url = f"http://127.0.0.1:{real}/{q}"
    print(f"AutoDev app: {url}", flush=True)           # linha de "pronto" (o lançador espera por ela)
    if real != (port or DEFAULT_PORT):
        print(f"(a porta {port or DEFAULT_PORT} estava ocupada por outro programa; usei {real})", flush=True)
    if open_browser:
        threading.Timer(0.4, lambda: _open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        h.orch.stop()
        h.stop_all_products()
        srv.server_close()
        try:
            if json.loads(port_file().read_text()).get("pid") == os.getpid():
                port_file().unlink()
        except Exception:
            pass
    if reopen:                                   # exec: o MESMO processo vira o app novo (quem abriu o app continua dono dele; log e terminal seguem)
        os.chdir(PKG_PARENT)
        os.environ["PYTHONPATH"] = str(PKG_PARENT) + os.pathsep + os.environ.get("PYTHONPATH", "")
        argv = relaunch_argv(real, auto, root)
        print("AutoDev: reabrindo…", flush=True)
        os.execv(argv[0], argv)
