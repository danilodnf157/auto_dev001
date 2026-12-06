"""O laço autônomo. O CÓDIGO escolhe a tarefa, monta o contexto, roda os testes, decide e faz o merge.
O modelo só edita arquivos dentro de um worktree descartável."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import agent, assets, blackbox, feedback, invariants, planner, probe, requirements, memory, suggestions, uiquality, uxtasks, verify, visual
from . import claudemotor, deepseekkeys, diagnose, groqbrain, learning, modelmem, priority, supervisor, testcheck
from .context import build_pack
from .project import Project, ProjectError, file_cmd, git
from .store import DONE, FAILED, PENDING, RUNNING, Store

# `placeholder` como ATRIBUTO/propriedade de UI (<input placeholder="…">, el.placeholder = …, ::placeholder, {placeholder:}) é código legítimo, não stub
PLACEHOLDER = re.compile(r"(?i)\b(TODO|FIXME|NotImplemented(?:Error)?|not implemented|stub|lorem ipsum)\b|(?<![:.\[\"'\w-])placeholder\b(?!\s*[=:\]\"'-])")
GIT_ID = ["-c", "user.name=AutoDev", "-c", "user.email=autodev@local"]


class BudgetExceeded(Exception):
    pass


class Runner:
    def __init__(self, project: Project, log=print, max_turns: int = 80, deadline: Optional[float] = None):
        self.p = project
        self.store = Store(project.state_dir, project.name)
        self.log = log
        self.max_turns, self.turns = max_turns, 0
        self.deadline = deadline
        self._findings: List[Dict[str, Any]] = []
        self.checkpoints = False                     # só o fluxo `goal` (que avalia depois) para a fila cedo para avaliar
        self._orphan_tried: set = set()
        self._passed: Optional[Tuple[Any, Dict]] = None   # (árvore, suítes) da última implementação aprovada: não roda de novo o que não mudou
        self._guards: Dict[str, List[str]] = {}      # tarefa -> classes de erro cuja guarda preventiva foi injetada (learning.py)
        self._task_usd: Dict[str, float] = {}        # tarefa -> US$ gastos (provedores pagos por token)
        self._cls: Dict[str, str] = {}               # tarefa -> classe (fase + tipo de arquivo) para a memória de acertos
        self._task_tokens: Dict[str, int] = {}       # tarefa -> tokens reais gastos (todas as tentativas); a tela mostra ao vivo
        try:                                  # selo: este trabalhador serializa o git do repositório (permite 2 projetos no mesmo repo)
            (self.store.dir / "caps.json").write_text(json.dumps({"pid": os.getpid(), "repo_lock": True}))
        except OSError:
            pass
        learning.backfill(self.store)
        self._code_stamp = supervisor.code_stamp()          # o código que ESTE processo carregou
        agent.reset()

    # ---------- infra ----------
    def _turn(self, prompt: str, cwd: Path, model: str, label: str, gate=None) -> agent.AgentResult:
        if self.turns >= self.max_turns:
            raise BudgetExceeded(f"limite de {self.max_turns} turnos de agente atingido")
        if self.deadline and time.time() > self.deadline:
            raise BudgetExceeded("tempo limite atingido")
        self.turns += 1
        self.store.set_active(**{**self.store.active, "phase": label, "model": agent.shown(model)})
        g = learning.hint(self._guards.get(self.store.active.get("task") or "", []), label)
        if g:
            prompt = prompt + "\n\n" + g
        agent.set_context(phase=label, attempt=int(self.store.active.get("attempt") or 1), task=self.store.active.get("task"),
                          gate=self._logged(gate, label) if gate else None)
        tid = self.store.active.get("task") or "_geral"
        before, live_tok = self._task_tokens.get(tid, 0), [0]
        usd0, live_usd = self._task_usd.get(tid, 0.0), [0.0]
        self.store.update_active(model_live=agent.shown(model), tok_task=before, tok_turn=0, usd_task=round(usd0, 4))

        def on_ev(e: Dict[str, Any]) -> None:           # transparência: qual modelo/chave está respondendo AGORA e quanto já gastou
            try:
                if isinstance(e.get("tokens"), int):
                    live_tok[0] += e["tokens"]
                    self.store.update_active(tok_turn=live_tok[0], tok_task=before + live_tok[0])
                if isinstance(e.get("custo"), (int, float)):
                    live_usd[0] += e["custo"]
                    self.store.update_active(usd_task=round(usd0 + live_usd[0], 4))
                if e.get("modelo"):
                    self.store.update_active(model_live=e["modelo"], chave=e.get("chave", ""))
            except Exception:
                pass
            self.store.live(e)
        try:
            res = agent.run(prompt, cwd, model, self.p.cfg["agent_timeout"], on_event=on_ev)
        finally:
            agent.clear_context()                       # planejar/avaliar/triar (fora de _turn) nunca herdam a fase de uma tentativa
        self._task_tokens[tid] = before + (res.tokens or live_tok[0])
        self._task_usd[tid] = usd0 + (res.cost or live_usd[0])
        self.store.update_active(model_live=res.model or model, tok_task=self._task_tokens[tid], tok_turn=0, usd_task=round(self._task_usd[tid], 4))
        self.store.transcript(self.store.active.get("task") or "_geral", label, model, prompt, res, self._changes(cwd))
        self.store.event("agent_turn", task=self.store.active.get("task"), phase=label, model=model, model_real=res.model or model,
                         ok=res.ok, seconds=round(res.seconds, 1), tokens=res.tokens, usd=round(res.cost or 0.0, 5), error=res.error[:150])
        return res

    def _logged(self, gate, label: str):
        """O portão que vai para dentro da chamada, anotando cada conferência no histórico (é assim que se mede se ele ajuda)."""
        tid = self.store.active.get("task")

        def f(text: str) -> Optional[str]:
            problem = gate(text)
            self.store.event("portao", task=tid, phase=label, ok=not problem, motivo=(problem or "")[:200])
            return problem or None
        return f

    def _verdict(self, phase: str, r: Optional[agent.AgentResult], ok: bool) -> None:
        """Livro-razão do Groq: a tentativa foi aceita (teste vermelho válido / código passou) ou recusada? Falha de infraestrutura não conta."""
        if r is None or r.infra:
            return
        try:
            tid = self.store.active.get("task")
            modelmem.record(r.model or "?", phase, tid, self._cls.get(tid or "", phase), ok, r.tokens, r.cost, r.seconds)       # memória de acertos por modelo/tarefa
            groqbrain.record(phase, groqbrain.engine_of(r.model), ok)
        except OSError:
            pass

    def _changes(self, cwd: Path) -> str:
        """O que o agente deixou no worktree neste turno (stat + patch curto)."""
        try:
            stat = git(cwd, "status", "--porcelain", check=False)
            patch = git(cwd, "diff", "HEAD", "--stat", check=False)
            return f"{stat}\n{patch}".strip()
        except Exception:
            return ""

    def _lock(self):
        lock = self.p.state_dir / "run.lock"
        if lock.exists():
            try:
                os.kill(int(lock.read_text()), 0)
                raise ProjectError(f"Já existe um run ativo (pid {lock.read_text()}). Veja `autodev status`.")
            except (ProcessLookupError, ValueError):
                pass
        lock.write_text(str(os.getpid()))
        return lock

    def _worktree(self, tid: str) -> Tuple[Path, str]:
        branch = f"autodev/{self.p.name}/{tid}"
        wt = self.p.worktrees / f"{self.p.name}-{tid}"
        self._cleanup(tid)
        git(self.p.repo, "worktree", "add", "-q", "-b", branch, str(wt), self.p.branch())
        return wt, branch

    def _cleanup(self, tid: str) -> None:
        branch = f"autodev/{self.p.name}/{tid}"
        wt = self.p.worktrees / f"{self.p.name}-{tid}"
        if wt.exists():
            git(self.p.repo, "worktree", "remove", "--force", str(wt), check=False)
            shutil.rmtree(wt, ignore_errors=True)
        git(self.p.repo, "worktree", "prune", check=False)
        git(self.p.repo, "branch", "-D", branch, check=False)

    def _untracked(self, cwd: Path) -> set:
        return {x for x in git(cwd, "ls-files", "--others", "--exclude-standard", "-z", check=False).split("\0") if x}

    def _drop_temp_dirs(self, wt: Path) -> None:
        """Pasta temporária de teste (`algo-b80En5`, do mkdtemp) que sobrou dentro de test_dirs nunca é entregável: sai antes do commit."""
        base = wt / self.p.rel
        for f in self._untracked(base):
            parts = Path(f).parts
            if not any(f.startswith(d.rstrip("/") + "/") for d in self.p.cfg["test_dirs"]):
                continue
            for part in parts[:-1]:
                m = re.search(r"-([A-Za-z0-9]{6})$", part)
                if m and (re.search(r"[A-Z]", m.group(1)) or sum(c.isdigit() for c in m.group(1)) >= 3):
                    (base / f).unlink(missing_ok=True)
                    break

    def _commit(self, wt: Path, msg: str) -> str:
        self._drop_temp_dirs(wt)
        git(wt, "add", "-A", "--", ".", ":(exclude,glob)**/__pycache__/**", ":(exclude,glob)**/*.pyc")   # bytecode é sobra, nunca entrega
        if git(wt, "diff", "--cached", "--name-only").strip():      # só o que foi de fato preparado (sobra de bytecode não conta)
            git(wt, *GIT_ID, "commit", "-q", "-m", msg)
        return git(wt, "rev-parse", "--short", "HEAD")

    def _suite(self, pdir: Path, file: Optional[str] = None) -> verify.Suite:
        cmd = file_cmd(self.p.cfg, file) if file else self.p.cfg["test_cmd"]
        scratch = self.p.worktrees in pdir.parents                 # só em worktree descartável: na pasta do dono nada é apagado
        before = self._untracked(pdir) if scratch else set()
        res = verify.run_cmd(cmd, pdir, self.p.cfg["test_timeout"])
        if scratch:
            for f in self._untracked(pdir) - before:                # o que a própria suíte criou é sobra, não entrega
                (pdir / f).unlink(missing_ok=True)
        return res

    def _full_suite(self, pdir: Path, tid: str) -> Tuple[verify.Suite, Optional[verify.Suite]]:
        """Suíte completa; se falhar, roda mais uma vez antes de culpar alguém. Devolve (resultado, 1ª rodada se o teste era instável)."""
        first = self._suite(pdir)
        if first.ok or not first.total:                             # 0 testes = ambiente/timeout: repetir não esclarece nada
            return first, None
        again = self._suite(pdir)
        if not again.ok:
            return again, None
        names = "; ".join(n for n, _ in verify.tap_failures(first.output))[:300] or first.line()
        self.store.event("suite_instavel", task=tid, testes=names)
        self.log(f"  ≈ teste instável (falhou e passou sem mudança): {names[:160]}")
        return again, first

    @staticmethod
    def _cut_but_changed(wt: Path, r: agent.AgentResult) -> bool:
        """Chamada interrompida (tempo, passos, laço, orçamento) que deixou mudanças: o código decide pelos testes, não joga fora."""
        return not (r.infra or r.quota or agent._STOP.is_set()) and bool(git(wt, "status", "--porcelain").strip())

    # ---------- run principal ----------
    def run(self, max_tasks: Optional[int] = None, only: Optional[str] = None) -> Dict[str, Any]:
        lock = self._lock()
        done_now, failed_now = [], []
        checkpoint, reload = "", False
        try:
            snap = self.p.snapshot_if_dirty()
            if snap:
                self.log(f"• mudanças locais salvas em commit {snap} (para os worktrees enxergarem)")
            for t in self.store.tasks():           # sobras de um run que morreu no meio
                if t["status"] == RUNNING:
                    self._cleanup(t["id"])
                    self.store.update(t["id"], status=PENDING, error="run anterior interrompido")
            if self.p.cfg.get("product"):
                self.store.set_active(phase="feedback/regras")
                feedback.ingest(self.p, self.store, agent, self.log)
                for tid in invariants.ensure(self.p, self.store):
                    self.log(f"⚖ regra imutável violada: criada a tarefa {tid} (prioridade máxima)")
                if self.p.snapshot_if_dirty():
                    self.log("• base de interface instalada por código e salva em commit")
                self._ux_audit_if_due()
                self.store.set_active()
            n = 0
            while True:
                if not only:
                    self._take_suggestions()           # sugestões que o dono escreveu enquanto isso entram na fila entre uma tarefa e outra
                reqs = requirements.load(self.p)
                ready = priority.rank(self.store.tasks(), reqs, only)           # por valor, com motivo (autodev/priority.py)
                if not ready or (max_tasks and n >= max_tasks):
                    break
                if not only and supervisor.code_stamp() > self._code_stamp + 1:      # código do AutoDev mudou: recarrego ENTRE tarefas (nunca no meio de uma)
                    self.store.event("reload_codigo", motivo="o código do AutoDev mudou")
                    self.log("♻ código novo do AutoDev: reinicio sozinho para carregá-lo")
                    reload = True
                    break
                if self.checkpoints and not only:
                    why_cp = priority.needs_checkpoint(self.store, self.store.tasks(), reqs)
                    if why_cp:                                                 # avalia agora, não só quando a fila acabar
                        self.store.event("checkpoint", motivo=why_cp)
                        self.log(f"⏸ checkpoint: {why_cp}; avalio antes de seguir")
                        checkpoint = why_cp
                        break
                t = ready[0]
                n += 1
                if t["_why"]:
                    self.store.event("task_pick", task=t["id"], pontos=t["_score"], motivos="; ".join(t["_why"])[:300])
                    self.log(f"  ↳ próxima {t['id']}: " + "; ".join(t["_why"][:3]))
                ok = self.run_task(t["id"])
                (done_now if ok else failed_now).append(t["id"])
        except BudgetExceeded as e:
            self.log(f"⏹  {e}")
            self.store.event("budget_stop", reason=str(e))
            for t in self.store.tasks():
                if t["status"] == RUNNING:
                    self._cleanup(t["id"])
                    self.store.update(t["id"], status=PENDING, error=f"interrompida: {e}")
        finally:
            self.store.set_active()
            lock.unlink(missing_ok=True)
        return {"done": done_now, "failed": failed_now, "blocked": [t["id"] for t in self.store.blocked()],
                "turns": self.turns, "checkpoint": checkpoint, "reload": reload}

    def _revive_failed(self) -> List[str]:
        """SEGUNDA CHANCE AUTOMÁTICA: tarefa que falhou (e esgotou a triagem) é reaberta UMA vez, agora com a memória do que deu errado,
        em vez de ficar 'precisando de você'. Falha de ambiente (cota/modelo/rede) também volta. Decisão de produto (precisa_de_voce) não."""
        out: List[str] = []
        for t in self.store.tasks():
            d = diagnose.diagnose(t) if t["status"] == FAILED else None
            if d and t.get("revives", 0) < 1 and not d["precisa_de_voce"]:
                self.store.update(t["id"], status=PENDING, attempts=0, replans=0, error=None, revives=t.get("revives", 0) + 1)
                self.store.event("task_revived", task=t["id"], motivo=d["titulo"])
                out.append(t["id"])
        if out:
            self.log(f"↻ segunda chance automática para {len(out)} tarefa(s) que falharam: {', '.join(out)}")
        return out

    def _take_suggestions(self) -> None:
        if not suggestions.pending(self.p):
            return
        self.store.set_active(phase="lendo sugestões do dono")
        try:
            suggestions.ingest(self.p, self.store, agent, self.log)
        finally:
            self.store.set_active()

    def run_task(self, tid: str) -> bool:
        t = self.store.update(tid, status=RUNNING, attempts=0, error=None)
        self.store.set_active(task=tid, title=t["title"], phase="preparando", attempt=0)
        self.store.event("task_start", task=tid, title=t["title"], tipo=t.get("kind", "build"))
        self.log(f"\n▶ {tid} [{t.get('kind', 'build')}] {t['title']}")
        gc = learning.guard_classes(self.store, t)
        if gc:
            self._guards[tid] = gc
            for c in gc:
                learning.record(self.store, "guard", task=tid, cls=c)
            self.log(f"  ⚠ guarda preventiva ({', '.join(gc)}): esta classe de erro já se repetiu")
        wt, branch = self._worktree(tid)
        try:
            if t.get("kind") == "research":
                ok, info = self._research(t, wt)
            elif t.get("repair_base"):
                ok, info = self._repair(t, wt)
            else:
                ok, info = self._build(t, wt)
            if ok:
                self._finish(t, wt, branch, info)
                return True
            return self._fail(t, info)
        except BudgetExceeded:
            raise
        except Exception as e:  # erro de infraestrutura nunca pode matar o run inteiro
            self.store.event("task_error", task=tid, error=str(e)[:300])
            self.store.update(tid, status=FAILED, error=f"erro interno: {e}"[:500])
            self.log(f"✗ {tid} erro interno: {e}")
            return False
        finally:
            self._cleanup(tid)

    def _fail(self, t: Dict[str, Any], reason: str) -> bool:
        tid = t["id"]
        self.log(f"✗ {tid} falhou: {reason.splitlines()[0][:160] if reason else '?'}")
        cls = learning.classify(reason)
        if cls.startswith("infra_"):
            # FALHA DE AMBIENTE (cota/modelo/rede): a tarefa não tem culpa. Sem triagem (modelo forte), sem lição, volta para a fila.
            learning.record(self.store, "infra", task=tid, cls=cls)
            self.store.event("task_failed", task=tid, reason=reason[:300], infra=True)
            n = int(self.store.get(tid).get("infra_retries", 0))
            if n < learning.MAX_INFRA_RETRIES:
                self.store.update(tid, status=PENDING, attempts=0, error=f"ambiente: {reason[:300]}", infra_retries=n + 1)
                self.log(f"  ↺ falha do ambiente ({cls[6:]}): a tarefa volta para a fila, sem triagem nem lição ({n + 1}/{learning.MAX_INFRA_RETRIES})")
            else:
                self.store.update(tid, status=FAILED, error=reason[:800])
            return False
        learning.record(self.store, "fail", task=tid, cls=cls)
        if tid in self._guards:
            learning.record(self.store, "outcome", task=tid, ok=False, attempts=int(self.store.get(tid).get("attempts") or 99))
            self._guards.pop(tid, None)
        self.store.event("task_failed", task=tid, reason=reason[:300])
        self.store.add_lesson(f"{tid} ({t['title']}) falhou: {reason[:200]}", t.get("files"))
        cur = self.store.update(tid, status=FAILED, error=reason[:800])
        if cur.get("replans", 0) < 2:
            self.log("  ↺ triagem: o modelo forte vai reavaliar o plano…")
            self.store.set_active(task=tid, title=t["title"], phase="triagem", attempt=0)
            analysis, errs = planner.triage(self.p, self.store, agent, cur, reason)
            if not errs:
                self.log(f"  ↺ plano ajustado: {analysis[:160]}")
            else:
                self.log(f"  ↺ triagem sem proposta válida: {errs[0][:120]}")
        if self.store.get(tid)["status"] == FAILED:   # falhou de vez: já deixa tudo na caixa-preta
            box = blackbox.auto(self.p, f"falha-{tid}")
            if box:
                self.log(f"  📦 caixa-preta salva: {box.name}")
        return False

    # ---------- PREPARAR uma pasta existente: estudar o que há e checar se a suíte já nasce quebrada ----------
    def prepare(self) -> None:
        snap = self.p.snapshot_if_dirty()
        if snap:
            self.log(f"• mudanças locais salvas em commit {snap}")
        if planner.needs_analysis(self.p):
            self.log("🔬 a pasta já tem código e o CONTEXT.md está em branco: o analista vai estudar o projeto…")
            ok, err = planner.analyze(self.p, self.store, agent)
            self._restore_except(self.p.cfg["brief"])
            if ok:
                self.p.snapshot_if_dirty()
                self.log("   ✓ CONTEXT.md escrito a partir do código real")
            else:
                self.log(f"   ⚠ análise não concluída ({err[:120]}); sigo com o mapa do código")
        self.store.set_active(phase="conferindo a suíte de testes")
        base = self._suite(self.p.dir)
        self.store.set_active()
        already = any(t.get("repair_base") and t["status"] in (PENDING, RUNNING) for t in self.store.tasks())
        if not base.ok and not already:
            tid = self.store.next_id()
            self.store.add({"id": tid, "kind": "build", "repair_base": True, "priority": 0, "replans": 2, "origin": "auto:suite-vermelha",
                            "title": "Consertar a suíte de testes que já falha",
                            "goal": f"A suíte do projeto já falha antes de qualquer mudança nova ({base.line()}). Deixe-a verde sem apagar testes.",
                            "files": [], "test_file": None, "contract": "", "spec": [], "depends_on": []})
            self.store.event("repair_base", task=tid, line=base.line())
            self.log(f"🩹 a suíte já falha ({base.line()}): criada a tarefa {tid} (prioridade máxima)")

    def _restore_except(self, keep: str) -> None:
        """O analista não pode editar nada além do resumo: o que ele mexer fora disso é desfeito."""
        for ln in git(self.p.repo, "status", "--porcelain", check=False).splitlines():
            path = ln[3:].strip().strip('"')
            if path.endswith(keep) or path.startswith(".autodev"):
                continue
            tracked = git(self.p.repo, "ls-files", "--error-unmatch", path, check=False).strip()
            if tracked:
                git(self.p.repo, "checkout", "--", path, check=False)
            else:
                shutil.rmtree(self.p.repo / path, ignore_errors=True) if (self.p.repo / path).is_dir() else (self.p.repo / path).unlink(missing_ok=True)

    def _repair(self, t: Dict[str, Any], wt: Path) -> Tuple[bool, str]:
        pdir, tid = wt / self.p.rel, t["id"]
        base = self._suite(pdir)
        self.store.event("suite_base", task=tid, line=base.line())
        if base.ok:
            return False, "a suíte já passa neste worktree; nada a consertar"
        ref = git(wt, "rev-parse", "HEAD")
        bmodels, apm, feedback = self._models("build", t), self.p.cfg["attempts_per_model"], ""
        for i in range(apm * len(bmodels)):
            model = bmodels[min(i // apm, len(bmodels) - 1)]
            self.store.update(tid, attempts=i + 1, model=agent.shown(model))
            self.store.set_active(task=tid, title=t["title"], phase="consertando a suíte", attempt=i + 1, model=agent.shown(model))
            prompt = (f"Você é o REPARADOR. A suíte de testes deste projeto JÁ FALHA antes de qualquer mudança nova. Deixe-a VERDE.\n"
                      f"- Comando: `{self.p.cfg['test_cmd']}` (rode na pasta {pdir}).\n"
                      f"- Descubra a causa real: código quebrado, dependência ausente, teste obsoleto. Conserte a causa.\n"
                      f"- Você pode corrigir um teste SOMENTE se ele estiver comprovadamente errado/obsoleto. NUNCA apague testes nem enfraqueça "
                      f"asserções só para passar (o sistema confere que o total de testes não diminuiu).\n"
                      f"- Sem TODO/stub. Trabalhe SOMENTE dentro de {pdir}.\n- Se faltar algo impossível de criar (serviço externo, chave), "
                      f"responda uma linha começando com `PRECISA:`.\n\n# FALHA ATUAL\n{verify.trim_failure(base.output, 3500)}\n\n"
                      f"# RESUMO DO PROJETO\n{self.p.brief()}" + (f"\n\n# O QUE FALHOU NA TENTATIVA ANTERIOR\n{feedback}" if feedback else ""))

            def gate(_text: str) -> str:
                full = self._suite(pdir)
                return "" if full.ok else f"a suíte ainda falha ({full.line()}):\n{verify.trim_failure(full.output)}"

            r = self._turn(prompt, pdir, model, "repairer", gate=gate)
            model = r.model or model; self.store.update(tid, model=model)
            if not r.ok:
                feedback = f"agente falhou: {r.error}"
                if not self._cut_but_changed(wt, r):
                    continue
            m = re.search(r"(?m)^\s*PRECISA:\s*(.+)$", r.text)
            if m:
                return False, f"BLOQUEIO declarado pelo executor: {m.group(1)[:300]}"
            if not git(wt, "status", "--porcelain").strip():
                feedback = "nenhum arquivo foi alterado."; continue
            bad = self._placeholders(wt, ref)
            if bad:
                feedback = f"código com placeholder/stub proibido: {bad}"; continue
            gone = [x for x in git(wt, "diff", "--diff-filter=D", "--name-only", ref, check=False).splitlines()
                    if any(x.startswith((str(self.p.rel / d) + "/") if str(self.p.rel) != "." else d + "/") for d in self.p.cfg["test_dirs"])]
            if gone:
                for g in gone:                       # desfaz: o teste volta, a próxima tentativa começa limpa
                    git(wt, "checkout", ref, "--", g, check=False)
                feedback = f"você apagou arquivos de teste ({gone[:3]}); isso é proibido (eles foram restaurados)"; continue
            full = self._suite(pdir)
            if not full.ok:
                feedback = f"a suíte ainda falha ({full.line()}):\n{verify.trim_failure(full.output)}"
                self.store.event("attempt_failed", task=tid, attempt=i + 1, model=model, line=full.line()); continue
            if full.total < base.total:
                feedback = f"o total de testes diminuiu ({base.total} -> {full.total}): testes foram removidos"; continue
            self.store.suite = {"total": full.total, "passed": full.passed, "when": time.strftime("%H:%M:%S")}
            self.log(f"  ✓ suíte consertada na tentativa {i + 1} ({model}): {full.line()}")
            return True, {"suites": {"suíte completa": full, "suíte antes": base}, "model": model, "attempt": i + 1}
        return False, f"esgotadas as tentativas do reparador. Último erro:\n{feedback}"

    # ---------- BUILD: teste primeiro, depois implementação ----------
    def _models(self, key: str, task: Optional[Dict[str, Any]] = None) -> List[str]:
        if task and task.get("models"):          # a tarefa pode fixar seus próprios modelos
            return claudemotor.ladder(list(task["models"]), key, pinned=True)
        m = self.p.cfg["models"].get(key) or self.p.cfg["models"]["build"]
        ladder = claudemotor.ladder(m if isinstance(m, list) else [m], key)       # Claude: fora (padrão) ou 2º degrau do código (ligado)
        phase = {"build": "builder", "test": "tester", "research": "researcher"}.get(key, key)
        if not task:
            return ladder
        cls = modelmem.task_class(phase, task)
        self._cls[task["id"]] = cls
        try:                                      # memória de acertos: quem já passou esta tarefa vai na frente; quem não resolve sai; custo esperado decide o resto
            ladder, why = modelmem.arrange(ladder, lambda g: deepseekkeys.identity(g, phase), phase, task["id"], cls)
            for w in why:
                self.log(f"  ◆ memória de acertos: {w}")
        except OSError:
            pass
        return ladder

    def _prompts(self, t: Dict[str, Any], wt: Path, pdir: Path) -> Tuple[str, str]:
        fcmd = file_cmd(self.p.cfg, t["test_file"])
        spec = "\n".join(f"- {s}" for s in t["spec"])
        reads = "\n".join(f"- {r}" for r in t.get("reads", []))
        head = (f"# TAREFA {t['id']}: {t['title']}\n{t['goal']}\n\n## Contrato (API exata)\n{t['contract']}\n\n"
                f"## Comportamentos exigidos\n{spec}\n"
                + (f"\n## Leia antes\n{reads}\n" if reads else "")
                + f"\n## Arquivos de implementação previstos\n" + "\n".join(f"- {f}" for f in t["files"])
                + f"\n\nTrabalhe SOMENTE dentro de {pdir}. Não toque em nada fora dessa pasta.")
        hint = ("\n" + uiquality.TEST_HINT) if self._touches_ui(t) else ""
        tester = (f"Você é o TESTER. Escreva SOMENTE o arquivo `{t['test_file']}`. Não crie nem altere nenhum outro arquivo.\n"
                  f"- O teste deve FALHAR agora (a implementação ainda não existe) e PASSAR quando a implementação certa existir.\n"
                  f"- Valores esperados escritos À MÃO a partir do spec; nunca recalcule o esperado chamando o código testado.\n"
                  f"- Um caso de teste por comportamento do spec, mais casos de borda e de erro. Mínimo 3 casos.\n"
                  f"- Importe exatamente os caminhos/nomes do contrato. Siga o estilo dos testes existentes.\n"
                  f"- Teste o COMPORTAMENTO (importe e chame), não o texto do código-fonte: não exija linha de import nem trecho exato de código, não conte "
                  f"linhas, não use git nem rode outro runner de testes dentro do teste. Em lista que cresce, verifique que o item existe, não o total exato. "
                  f"Todo servidor ou processo que o teste abrir tem de ser encerrado.\n"
                  f"{hint}\n- Não rode nada. Responda em 1 linha.\n\n{head}")
        ui = "\n\n" + uiquality.GUIDE if self._touches_ui(t) else ""
        builder = (f"Você é o BUILDER. Faça o teste `{t['test_file']}` passar sem quebrar os demais.\n"
                   f"- NÃO edite arquivos de teste (qualquer mudança neles é descartada automaticamente).\n"
                   f"- Código real e completo: sem TODO/stub/placeholder e sem valores fixos que só satisfaçam o teste.\n"
                   f"- Siga o contrato e o estilo do projeto; reutilize o que já existe no mapa de código.\n"
                   f"- Rode `{fcmd}` na pasta do projeto e corrija até passar.\n"
                   f"- Se for IMPOSSÍVEL por falta de algo que não existe (módulo, dado, asset), não improvise: responda uma linha "
                   f"começando com `PRECISA:` explicando o que falta.\n"
                   f"- Termine com 3 linhas: o que fez / arquivos / resultado do teste.\n\n{head}{ui}")
        return tester, builder

    def _touches_ui(self, t: Dict[str, Any]) -> bool:
        """A tarefa mexe na interface de um produto web? (só então tester e construtor recebem as diretrizes de UX)"""
        return bool(self.p.cfg.get("product")) and uxtasks.touches_ui(t.get("files"))

    def _build(self, t: Dict[str, Any], wt: Path) -> Tuple[bool, str]:
        pdir = wt / self.p.rel
        tid, tf = t["id"], t["test_file"]
        tester_p, builder_p = self._prompts(t, wt, pdir)
        self.store.set_active(task=tid, title=t["title"], phase="suíte base", attempt=0)
        base, _ = self._full_suite(pdir, tid)
        self.store.event("suite_base", task=tid, line=base.line())
        if not base.ok:
            return False, f"A suíte base JÁ FALHA antes da tarefa ({base.line()}). Conserte primeiro:\n{verify.trim_failure(base.output)}"
        self.store.suite = {"total": base.total, "passed": base.passed, "when": time.strftime("%H:%M:%S")}

        # arquivos escritos POR CÓDIGO (templates, fixtures de feedback): o modelo nunca os reescreve
        for rel, content in (t.get("fixtures") or {}).items():
            (pdir / rel).parent.mkdir(parents=True, exist_ok=True)
            (pdir / rel).write_text(content)
        # --- 1) TESTER: o teste nasce vermelho ---
        tfile = pdir / tf
        need = min(3, len(t["spec"]))
        if not tfile.exists():
            fb, tmodels, pend = "", self._models("test", t), None
            total = self.p.cfg["attempts_per_model"] * len(tmodels)
            for i in range(total):
                if pend:
                    self._verdict("tester", pend, False); pend = None           # a tentativa anterior não virou um teste válido
                model = tmodels[min(i // self.p.cfg["attempts_per_model"], len(tmodels) - 1)]
                self.store.set_active(task=tid, title=t["title"], phase="escrevendo teste", attempt=i + 1, model=agent.shown(model))
                strict = i < total - 1                      # na última tentativa um teste frágil ainda vale mais que nenhum
                r = self._turn(tester_p + (f"\n\n## Sua tentativa anterior foi rejeitada\n{fb}" if fb else ""), pdir, model, "tester",
                               gate=lambda _text, strict=strict: self._test_problem(t, pdir, need, strict)[0])
                model = r.model or model
                pend = r
                if not r.ok:
                    fb = f"agente falhou: {r.error}"; continue
                problem, drop, red = self._test_problem(t, pdir, need, strict)
                if problem:
                    fb = problem
                    self.store.event("teste_recusado", task=tid, motivo=problem[:200])
                    if drop:
                        tfile.unlink()
                    continue
                cases = verify.count_test_cases(tfile)
                self.store.event("test_red", task=tid, cases=cases, line=red.line())
                self.log(f"  ✎ teste escrito ({cases} casos) e está VERMELHO como esperado")
                self._verdict("tester", r, True); pend = None
                break
            else:
                if pend:
                    self._verdict("tester", pend, False)
                return False, f"não foi possível obter um teste válido: {fb}"
        tester_sha = self._commit(wt, f"test({tid}): {t['title']}")

        # --- 2) BUILDER: ciclos com escalonamento de modelo ---
        bmodels, apm = self._models("build", t), self.p.cfg["attempts_per_model"]
        feedback, pend, cut = "", None, ""
        for i in range(apm * len(bmodels)):
            model = bmodels[min(i // apm, len(bmodels) - 1)]
            self.store.update(tid, attempts=i + 1, model=agent.shown(model))
            if pend:
                self._verdict("builder", pend, False); pend = None             # a tentativa anterior não passou nos testes
            self.store.set_active(task=tid, title=t["title"], phase="implementando", attempt=i + 1, model=agent.shown(model))
            hint = groqbrain.route_hint("builder", i + 1)                       # Groq na frente com janela pequena: remonta o pacote menor
            pack = build_pack(self.p, pdir, self.store, t, extra=(f"# O QUE FALHOU NA TENTATIVA ANTERIOR\n{feedback}" if feedback else ""), budget=hint["budget_chars"])
            if cut:
                pack += f"\n\n# AVISO\nA chamada anterior foi CORTADA ({cut}). O que ela escreveu continua na pasta: continue dali, em passos menores."
                cut = ""
            ask = builder_p
            if not model.startswith("claude"):          # o Claude segue com o pedido de sempre
                ask += ("\n\nNão precisa rodar a suíte completa (é lenta): quando você disser que terminou, o sistema roda o teste da tarefa e a suíte "
                        "e devolve o que quebrar.")

            def gate(_text: str) -> str:
                undone = self._protect_tests(wt, pdir, tester_sha, t.get("protect", []))
                problem = self._check_build(t, wt, pdir, tester_sha, base)[0]
                if problem and undone:
                    problem = f"Suas mudanças em testes existentes foram descartadas ({', '.join(undone[:3])}): corrija o código, não o teste.\n{problem}"
                return problem

            r = self._turn(f"{ask}\n\n{pack}", pdir, model, "builder", gate=gate)
            model = r.model or model; self.store.update(tid, model=model)
            pend = r
            if not r.ok:
                feedback = f"agente falhou: {r.error}"
                if not self._cut_but_changed(wt, r):
                    continue
                cut = r.error[:200]
            m = re.search(r"(?m)^\s*PRECISA:\s*(.+)$", r.text)
            if m:
                return False, f"BLOQUEIO declarado pelo executor: {m.group(1)[:300]}"
            # tests são sagrados: reverte qualquer modificação em testes existentes
            self._protect_tests(wt, pdir, tester_sha, t.get("protect", []))
            problem, line, suites = self._check_build(t, wt, pdir, tester_sha, base)
            if problem:
                feedback = problem
                if line:
                    self.store.event("attempt_failed", task=tid, attempt=i + 1, model=model, line=line)
                    self.log(f"  ✗ tentativa {i + 1} ({model}): {'regressão — ' if 'QUEBROU' in problem else ''}{line}")
                continue
            full = suites["suíte completa"]
            self.log(f"  ✓ tentativa {i + 1} ({model}): {full.line()} (base {base.total})")
            if i > 0:
                self.store.add_lesson(f"{tid} só passou na tentativa {i + 1} ({model}). Primeiro erro: {feedback[:160]}")
            self.store.suite = {"total": full.total, "passed": full.passed, "when": time.strftime("%H:%M:%S")}
            self._verdict("builder", r, True); pend = None
            return True, {"suites": suites, "model": model, "attempt": i + 1}
        if pend:
            self._verdict("builder", pend, False)
        return False, f"esgotadas as tentativas do builder. Último erro:\n{feedback}"

    def _test_problem(self, t: Dict[str, Any], pdir: Path, need: int, strict: bool) -> Tuple[str, bool, Optional[verify.Suite]]:
        """(problema, apagar o arquivo?, rodada vermelha). Sem problema = o teste vale e falha pelo motivo certo."""
        tfile = pdir / t["test_file"]
        if not tfile.exists():
            return f"o arquivo {t['test_file']} não foi criado", False, None
        cases = verify.count_test_cases(tfile)
        if cases < need:
            return f"só {cases} casos de teste; precisa de pelo menos {need}", False, None
        why = testcheck.brittle(tfile.read_text(errors="ignore")) if strict else None
        if why:
            return f"o teste é frágil: {why}", True, None
        red = self._suite(pdir, t["test_file"])
        if red.ok:
            return "o teste PASSA sem implementação — ele não testa nada de real. Verifique comportamentos concretos do contrato.", True, None
        bad = testcheck.red_problem(red.output, tfile, pdir, t)
        if bad:
            return bad, True, None
        return "", False, red

    def _tree_key(self, wt: Path, ref: str) -> Optional[str]:
        """Impressão digital do que está no worktree (mudanças + arquivos novos), ou None se não der para calcular."""
        try:
            h = hashlib.sha256(f"{wt}\0{ref}\0{git(wt, 'rev-parse', 'HEAD')}\0{git(wt, 'diff', 'HEAD', '--binary')}".encode())
            for f in sorted(self._untracked(wt)):
                h.update(f"\0{f}\0".encode() + ((wt / f).read_bytes() if (wt / f).is_file() else b""))
            return h.hexdigest()
        except (OSError, UnicodeError, ProjectError, subprocess.SubprocessError):
            return None

    def _check_build(self, t: Dict[str, Any], wt: Path, pdir: Path, ref: str, base: verify.Suite) -> Tuple[str, str, Dict[str, verify.Suite]]:
        """A conferência de uma implementação, igual no portão (dentro da chamada) e no fim: (problema, linha da suíte que falhou, suítes)."""
        if not git(wt, "status", "--porcelain").strip():
            return "nenhum arquivo foi alterado.", "", {}
        bad = self._placeholders(wt, ref)
        if bad:
            return f"código com placeholder/stub proibido: {bad}", "", {}
        key = self._tree_key(wt, ref)
        if key and self._passed and self._passed[0] == key:        # o portão já aprovou exatamente estes arquivos
            return "", "", self._passed[1]
        one = self._suite(pdir, t["test_file"])
        if not one.ok:
            return f"O teste da tarefa ainda falha ({one.line()}):\n{verify.trim_failure(one.output)}", one.line(), {}
        full, flaky = self._full_suite(pdir, t["id"])
        if not full.ok:
            return f"O teste da tarefa passa mas QUEBROU outros testes ({full.line()}):\n{verify.trim_failure(full.output)}", full.line(), {}
        if full.total < base.total + 1:
            return f"a suíte não cresceu ({base.total} -> {full.total}); o teste da tarefa não foi contado", "", {}
        suites = {"teste da tarefa": one, "suíte completa": full, "suíte base (antes)": base}
        if self.p.cfg.get("smoke_cmd"):
            smoke = verify.run_cmd(self.p.cfg["smoke_cmd"], pdir, self.p.cfg["test_timeout"])
            if not smoke.ok:
                return f"smoke_cmd falhou:\n{verify.trim_failure(smoke.output)}", "", {}
            suites["smoke"] = smoke
        if flaky:
            suites["suíte completa, 1ª rodada (teste instável)"] = flaky
        if key and key == self._tree_key(wt, ref):
            self._passed = (key, suites)
        return "", "", suites

    def _protect_tests(self, wt: Path, pdir: Path, ref: str, extra: Optional[List[str]] = None) -> List[str]:
        undone: List[str] = []
        for e in extra or []:   # arquivos imutáveis da tarefa (ex.: widget/handler de feedback)
            rel = str(self.p.rel / e) if str(self.p.rel) != "." else e
            if git(wt, "diff", "--name-only", ref, "--", rel, check=False).strip():
                undone.append(rel)
            git(wt, "checkout", ref, "--", rel, check=False)
        for d in self.p.cfg["test_dirs"]:
            rel = str((self.p.rel / d)) if str(self.p.rel) != "." else d
            changed = git(wt, "diff", "--name-status", ref, "--", rel).splitlines()
            for ln in changed:
                st, _, path = ln.partition("\t")
                if st.startswith("A"):
                    continue  # teste novo criado pelo builder: permitido (só soma)
                git(wt, "checkout", ref, "--", path, check=False)
                undone.append(path)
        return undone

    def _placeholders(self, wt: Path, ref: str) -> str:
        diff = git(wt, "diff", ref, "--", ".", f":(exclude){self.p.rel}/tests", f":(exclude){self.p.rel}/test", check=False)
        hits = [ln[1:].strip()[:80] for ln in diff.splitlines() if ln.startswith("+") and not ln.startswith("+++") and PLACEHOLDER.search(ln)]
        return "; ".join(hits[:3])

    # ---------- RESEARCH: estudar/baixar, verificado por arquivos ----------
    def _research(self, t: Dict[str, Any], wt: Path) -> Tuple[bool, str]:
        pdir, tid = wt / self.p.rel, t["id"]
        outs = "\n".join(f"- {o}" for o in t["outputs"])
        spec = "\n".join(f"- {s}" for s in t["spec"])
        prompt = (f"Você é o PESQUISADOR. Estude e obtenha o que a tarefa pede, usando a web e a linha de comando (curl/wget).\n\n"
                  f"# TAREFA {tid}: {t['title']}\n{t['goal']}\n\n## O que responder / obter\n{spec}\n\n## Arquivos que PROVAM o resultado (crie todos)\n{outs}\n\n"
                  f"Regras:\n- O relatório em .md deve ter: resposta objetiva e prática (o que o executor deve fazer), exemplos/trechos úteis, "
                  f"e uma seção `## Fontes` com as URLs reais visitadas e `## Licenças` para tudo que foi baixado.\n"
                  f"- Baixe só material de licença livre (CC0, MIT, Apache, domínio público). Nunca execute scripts baixados. Máx. 50 MB no total.\n"
                  f"- Confirme que cada arquivo baixado é o recurso real (não uma página de erro HTML) olhando tamanho/cabeçalho.\n"
                  f"- Não invente fontes. Se não achar, diga isso no relatório.\n- Trabalhe SOMENTE dentro de {pdir}.\n\n"
                  f"{build_pack(self.p, pdir, self.store, t)}")
        fb, models = "", self._models("research", t)
        for i in range(self.p.cfg["attempts_per_model"] * len(models)):
            model = models[min(i // self.p.cfg["attempts_per_model"], len(models) - 1)]
            self.store.update(tid, attempts=i + 1, model=agent.shown(model))
            self.store.set_active(task=tid, title=t["title"], phase="pesquisando", attempt=i + 1, model=agent.shown(model))
            r = self._turn(prompt + (f"\n\n## Tentativa anterior rejeitada\n{fb}" if fb else ""), pdir, model, "researcher")
            model = r.model or model; self.store.update(tid, model=model)
            if not r.ok:
                fb = f"agente falhou: {r.error}"; continue
            errs = self._check_research(t, pdir)
            if errs:
                fb = "; ".join(errs)
                self.log(f"  ✗ pesquisa tentativa {i + 1}: {fb[:140]}")
                continue
            full = self._suite(pdir)
            if not full.ok:
                fb = f"a suíte quebrou durante a pesquisa ({full.line()})"; continue
            self.log(f"  ✓ pesquisa concluída ({len(t['outputs'])} saída(s) verificada(s))")
            return True, {"suites": {"suíte completa": full}, "model": model, "attempt": i + 1}
        return False, f"pesquisa não produziu saídas válidas: {fb}"

    def _check_research(self, t: Dict[str, Any], pdir: Path) -> List[str]:
        errs, binaries, report = [], [], None
        outs: List[str] = []
        for o in t["outputs"]:                       # curinga (assets/*.glb): cada arquivo que casa precisa ser válido
            if any(c in o for c in "*?["):
                hits = sorted(str(x.relative_to(pdir)) for x in pdir.glob(o) if x.is_file())
                if not hits:
                    errs.append(f"{o}: nenhum arquivo casa com esse padrão"); continue
                outs += hits
            else:
                outs.append(o)
        for o in outs:
            f = pdir / o
            why = assets.validate_file(f)
            if why:
                errs.append(f"{o}: {why}"); continue
            if f.suffix == ".md":
                report = report or f
                txt = f.read_text(errors="ignore")
                if len(txt) < 400:
                    errs.append(f"{o} curto demais (<400 chars)")
                if len(re.findall(r"https?://", txt)) < 2:
                    errs.append(f"{o} precisa citar pelo menos 2 URLs reais em ## Fontes")
            else:
                binaries.append(o)
        if binaries:
            rtxt = report.read_text(errors="ignore").lower() if report else ""
            if "licen" not in rtxt:
                errs.append("há arquivos baixados mas o relatório não registra a licença")
            for o in binaries:
                if Path(o).name.lower() not in rtxt:
                    errs.append(f"o relatório não cita o arquivo {Path(o).name} com sua fonte (URL) e licença")
        return errs

    # ---------- fechamento: evidência + merge ----------
    def _finish(self, t: Dict[str, Any], wt: Path, branch: str, info: Dict[str, Any]) -> None:
        tid = t["id"]
        if tid in self._guards:                       # a guarda ajudou? (passou em até 2 tentativas) — é isso que decide se ela continua existindo
            learning.record(self.store, "outcome", task=tid, ok=True, attempts=int(self.store.get(tid).get("attempts") or 1))
            self._guards.pop(tid, None)
        sha = self._commit(wt, f"feat({tid}): {t['title']}")
        try:  # auditoria de escopo: o que o agente mexeu além do declarado (só registra; o relatório mostra)
            base = git(self.p.repo, "merge-base", sha, self.p.branch())
            changed = git(wt, "diff", "--name-only", base, sha).splitlines()
            rel = (self.p.rel.as_posix() + "/") if str(self.p.rel) != "." else ""
            ok_prefix = tuple(rel + x for x in (list(t.get("files", [])) + list(t.get("outputs", [])) + list(t.get("protect", []))
                              + list((t.get("fixtures") or {}).keys()) + [t.get("test_file") or "", "docs/", "tests/"]) if x)
            extra = [c for c in changed if not c.startswith(ok_prefix)]
            if extra and not t.get("repair_base"):
                self.store.event("scope_extra", task=tid, arquivos=", ".join(extra)[:300])
        except Exception:
            pass
        ev = verify.write_evidence(self.p.evidence_dir, tid, sha, info["suites"],
                                   note=f"modelo={info['model']} tentativa={info['attempt']} tipo={t.get('kind', 'build')}")
        try:
            git(self.p.repo, *GIT_ID, "merge", "--no-ff", "-q", "-m", f"autodev: {tid} {t['title']}", branch)
        except ProjectError as e:
            git(self.p.repo, "merge", "--abort", check=False)
            raise ProjectError(f"merge falhou (arquivos locais conflitantes?): {e}")
        merged = self.p.head()
        self.store.update(tid, status=DONE, commit=merged, evidence=str(ev), error=None)
        self.store.event("task_done", task=tid, commit=merged, model=info["model"], attempt=info["attempt"],
                         tests=info["suites"].get("suíte completa").line())
        self.log(f"✓ {tid} concluída e integrada em {merged} — evidência: {ev.name}")
        if self.p.cfg.get("product"):
            for fid in feedback.sync_resolved(self.p, self.store, merged):
                self.store.event("feedback_resolvido", id=fid, commit=merged)
        suggestions.sync(self.p, self.store)
        if self.p.cfg.get("product") and self._touches_ui(t):
            try:                                        # tela nova ou mudada: a base de interface entra por código, sem esperar o próximo run
                ch = invariants.install_ui(self.p)
                if ch:
                    self.p.snapshot_if_dirty()
                    self.log("• base de interface aplicada por código em: " + ", ".join(ch[:4]))
            except Exception as e:
                self.store.event("ui_instalacao_falhou", motivo=f"{type(e).__name__}: {e}"[:200])
        self._handoff()

    # ---------- objetivo: planejar -> executar -> avaliar -> repetir ----------
    def _needs(self, kind: str, reason: str) -> None:
        """Marca que o AutoDev NÃO terminou por falha dele (não do produto): o app mostra 'Preciso de você' + 'Tentar de novo'."""
        (self.p.state_dir / "needs.json").write_text(json.dumps({"kind": kind, "reason": reason[:600], "t": time.time()}, ensure_ascii=False))

    def _clear_needs(self) -> None:
        (self.p.state_dir / "needs.json").unlink(missing_ok=True)

    def _handoff(self) -> None:
        try:
            memory.handoff(self.p, self.store)
        except Exception as e:                      # o resumo é auxiliar: jamais derruba o trabalho
            self.log(f"⚠ HANDOFF não atualizado: {type(e).__name__}: {e}")

    def goal(self, idea: Optional[str], rounds: int = 4, max_tasks_per_plan: int = 8, replan: bool = True) -> Dict[str, Any]:
        try:
            if idea:
                memory.add(self.p.state_dir, "decisao", f"PEDIDO DO DONO ({time.strftime('%Y-%m-%d')}): {idea}", source="dono", pin=True)
            memory.facts(self.p)
            memory.backfill(self.p)
            summary = self._goal(idea, rounds, max_tasks_per_plan, replan)
        finally:
            self._handoff()
        try:                                        # o que este projeto aprendeu vira memória GLOBAL (outros protótipos já nascem sabendo)
            n, why = memory.promote(self.p, self.store, agent, planner._ask)
            if n:
                self.log(f"🧠 {n} aprendizado(s) deste projeto foram para a memória global")
        except Exception as e:
            self.store.event("memoria_promocao_falhou", motivo=f"{type(e).__name__}: {e}"[:200])
        return summary

    def _goal(self, idea: Optional[str], rounds: int = 4, max_tasks_per_plan: int = 8, replan: bool = True) -> Dict[str, Any]:
        summary: Dict[str, Any] = {"rounds": 0, "done": False, "summary": ""}
        goal_file = self.p.state_dir / "goal.txt"
        old = goal_file.read_text() if goal_file.exists() else ""
        if idea:
            goal_file.parent.mkdir(parents=True, exist_ok=True)
            if old and " ".join(idea.split()) not in " ".join(old.split()):      # pedido novo SOMA ao mandato: não o apaga
                idea = f"{old.rstrip()}\n\n# PEDIDO ADICIONAL ({time.strftime('%Y-%m-%d %H:%M')})\n{idea}"
            elif old:
                idea = old
            goal_file.write_text(idea)
        elif old:
            idea = old
        else:
            summary["summary"] = "sem ideia salva: passe a ideia"; return summary
        self._clear_needs()
        findings: List[Dict[str, Any]] = []
        if replan:
            self.prepare()
        ok_req, req_err = requirements.ensure(self.p, self.store, agent, idea, planner._ask)       # matriz: o que define 'pronto'
        if not ok_req:
            self.store.event("requisitos_falhou", motivo=req_err[:300])
            self.log(f"⚠ não consegui montar a matriz de requisitos ({req_err[:160]}); sigo sem ela")
        if replan:
            created, errs = planner.plan(self.p, self.store, agent, idea, max_tasks_per_plan)
            if errs:
                self.log("✗ planejamento inválido: " + "; ".join(errs[:3]))
                self.store.event("plan_falhou", motivo="; ".join(errs)[:400])
                self._needs("nao_planejado", "; ".join(errs)[:400])
                summary["summary"] = "NÃO PLANEJADO (" + "; ".join(errs[:2])[:300] + ")"; summary["needs"] = "nao_planejado"; return summary
            self.log(f"📋 {len(created)} tarefas planejadas:")
            for c in created:
                self.log(f"   {c['id']} [{c.get('kind', 'build')}] {c['title']}" + (f" → {c['req']}" if c.get("req") else ""))
        best, stall = -1, 0
        used = 0
        self.checkpoints = True
        while used < rounds:
            used += 1
            r = used - 1
            summary["rounds"] = used
            res = self.run()
            if res.get("reload"):
                summary["summary"] = "reiniciando para carregar o código novo do AutoDev"; summary["reload"] = True
                break
            cp = res.get("checkpoint") or ""
            if goal_file.exists():                       # sugestões do dono acrescentam ao pedido: o avaliador enxerga a versão atual
                idea = goal_file.read_text()
            if not (self.turns >= self.max_turns or (self.deadline and time.time() > self.deadline)) and self._revive_failed():
                continue                                 # roda de novo as reabertas antes de avaliar
            if self.turns >= self.max_turns or (self.deadline and time.time() > self.deadline):
                summary["summary"] = "orçamento esgotado; rode `autodev run` para continuar"; break
            self.store.set_active(phase="avaliando objetivo")
            evidence = self._evidence()
            findings = list(self._findings)
            verdict, errs = planner.assess(self.p, self.store, agent, idea, evidence, findings=findings)
            self.store.set_active()
            if errs:                                     # NUNCA termina em silêncio: o motivo real vai para a tela
                why = "; ".join(errs[:2])[:400]
                self.log("✗ avaliação inválida: " + why)
                self.store.event("assess_falhou", motivo=why)
                self._needs("nao_avaliado", why)
                summary["summary"] = f"NÃO AVALIADO ({why})"; summary["needs"] = "nao_avaliado"; break
            summary["summary"] = verdict.get("summary", "")
            cov = verdict.get("coverage")
            if cov:
                summary["coverage"] = cov
                self.log(f"🔎 avaliação (rodada {r + 1}): {cov['atendidos']}/{cov['total']} requisitos atendidos "
                         f"(core {cov['core_atendidos']}/{cov['core_total']}) — {'ATENDIDO' if verdict['done'] else 'faltam lacunas'}"
                         + (f" — provados agora: {verdict['verificados']}, restam provar: {verdict['restam_verificar']}" if "verificados" in verdict else "")
                         + f" — {summary['summary'][:240]}")
            else:
                self.log(f"🔎 avaliação (rodada {r + 1}): {'ATENDIDO' if verdict['done'] else 'faltam lacunas'} — {summary['summary'][:300]}")
            if verdict["done"] and not cov and requirements.blockers(findings):     # sem matriz: a sonda ainda veta o 'pronto'
                verdict["done"] = False
                self.store.event("done_rejected", regras="sonda")
                self.log("🕵 o avaliador disse 'pronto', mas a sonda de uso real achou erro grave — não aceito.")
            if not verdict["done"]:
                self._plan_orphans(idea)
            if (cp or verdict.get("reverify")) and not verdict["done"]:
                used -= 1                                # checkpoint/reverificação não gastam rodada nem contam como 'sem avanço'
                continue
            if verdict["done"]:
                broken = invariants.violations(self.p) if self.p.cfg.get("product") else {}
                if not broken:
                    summary["done"] = True; break
                self.log(f"⚖ o avaliador disse 'pronto', mas regra imutável falha: {list(broken)} — não aceito.")
                self.store.event("done_rejected", regras=",".join(broken))
                invariants.ensure(self.p, self.store)
                self.p.snapshot_if_dirty()
            elif cov:
                if cov["atendidos"] > best:
                    best, stall = cov["atendidos"], 0
                else:
                    stall += 1
                if stall >= 2:                           # nada avançou em 2 rodadas: não gira em falso, pede ajuda
                    pend = requirements.pending(requirements.load(self.p))
                    why = "sem avanço em 2 rodadas; pendentes: " + ", ".join(f"{i['id']} {i['titulo'][:50]}" for i in pend[:5])
                    self.store.event("stalled", motivo=why[:400], atendidos=cov["atendidos"], total=cov["total"])
                    self._needs("sem_avanco", why)
                    summary["summary"] = f"SEM AVANÇO: {why}"; summary["needs"] = "sem_avanco"; break
            if not self.store.ready() and not suggestions.pending(self.p):
                break
        return summary

    def _plan_orphans(self, idea: str) -> None:
        """Requisito core não atendido SEM nenhuma tarefa na fila não anda sozinho: o código manda planejar o caminho dele (uma vez por requisito)."""
        reqs = requirements.load(self.p)
        orph = [i for i in priority.orphans(self.store.tasks(), reqs, verified_only=True) if i["id"] not in self._orphan_tried][:priority.MAX_ORPHAN_TASKS]
        if not orph:
            return
        self._orphan_tried.update(i["id"] for i in orph)
        ids = ", ".join(i["id"] for i in orph)
        self.log(f"🧭 requisitos core sem nenhuma tarefa na fila: {ids}; planejando o caminho deles")
        self.store.event("orfaos", requisitos=ids)
        self.store.set_active(phase="planejando requisitos sem caminho")
        ask = (f"Os requisitos core abaixo estão NÃO atendidos e NÃO têm nenhuma tarefa na fila. Planeje tarefas pequenas que os façam avançar "
               f"(cada tarefa com `req`), respeitando as decisões fixadas:\n" + requirements.render(
                   {"items": orph}, with_scenario=True) + f"\n\n# PEDIDO\n{idea[:1500]}")
        created, errs = planner.plan(self.p, self.store, agent, ask, len(orph) + 1)
        self.store.set_active()
        if errs:
            self.log("   ✗ não consegui planejar o caminho deles: " + "; ".join(errs[:2])[:200])
            self.store.event("orfaos_falhou", motivo="; ".join(errs)[:300])
        else:
            self.log(f"   ✓ {len(created)} tarefa(s) planejada(s) para: " + ", ".join(f"{c['id']}→{c.get('req')}" for c in created))

    def _ux_pass(self, findings: List[Dict[str, Any]], why: str = "") -> List[str]:
        """ROTINA DE UX: achados medidos viram tarefas de conserto (dedupe, teto, sem insistir para sempre) e a auditoria é marcada como feita."""
        try:
            ids = uxtasks.enqueue(self.p, self.store, findings, requirements.load(self.p))
            uxtasks.mark(self.p, self.store)
            if ids:
                self.log(f"🎨 experiência de uso ({why}): {len(ids)} tarefa(s) de UX criada(s): " + ", ".join(ids))
            return ids
        except Exception as e:
            self.store.event("ux_passada_falhou", motivo=f"{type(e).__name__}: {e}"[:200])
            return []

    def _ux_audit_if_due(self) -> None:
        """No começo do laço: projeto que nunca foi auditado (ou com N tarefas novas) é medido agora e o que estiver errado HOJE vira tarefa."""
        if not self.p.cfg.get("product") or not uxtasks.due(self.p, self.store):
            return
        self.store.set_active(phase="auditando a experiência de uso")
        try:
            achados, _frames, err = uxtasks.measure(self.p)
            if err:
                self.log(f"⚠ auditoria de UX não rodou: {err[:140]}")
                self.store.event("ux_auditoria_falhou", motivo=err[:200])
                return
            graves = sum(1 for a in achados if a["severity"] == "grave")
            self.store.event("ux_auditoria", achados=len(achados), graves=graves)
            self._ux_pass(achados, "auditoria inicial")
        finally:
            self.store.set_active()

    def _evidence(self) -> str:
        suite = self._suite(self.p.dir)
        lines = [f"suíte completa agora: {suite.line()}"]
        if self.p.cfg.get("smoke_cmd"):
            s = verify.run_cmd(self.p.cfg["smoke_cmd"], self.p.dir, self.p.cfg["test_timeout"])
            lines.append(f"smoke_cmd: {s.line()}\n{s.output[-800:]}")
        self._findings = []
        if self.p.cfg.get("product"):
            self.store.set_active(phase="usando o produto de verdade (sonda)")
            rep = probe.run(self.p, self.p.evidence_dir)
            self._findings = rep.get("achados", [])
            lines.append(probe.render(rep))
            if self._findings:
                self._ux_pass(self._findings, "sonda")
            if rep.get("ux_quadros"):
                lines.append("QUADROS DA TRANSIÇÃO depois de um clique (ABRA em ordem; o nome diz o instante em ms; veja se a troca anima ou pisca):\n" + "\n".join(f"- {x}" for x in rep["ux_quadros"]))
            if not rep.get("disponivel"):
                self.log(f"⚠ sonda de uso real indisponível ({rep.get('motivo', '')[:120]}); sigo só com as capturas de tela")
            elif not rep.get("ok"):
                self.log(f"⚠ a sonda não rodou: {rep.get('motivo', '')[:160]}")
            self.store.event("sonda", disponivel=rep.get("disponivel"), ok=rep.get("ok"), graves=sum(1 for a in self._findings if a["severity"] == "grave"),
                             avisos=sum(1 for a in self._findings if a["severity"] != "grave"), motivo=str(rep.get("motivo", ""))[:200])
            self.store.set_active(phase="fotografando o produto")
            shots, err = visual.capture(self.p, self.p.evidence_dir)
            if shots:
                lines.append("CAPTURAS DE TELA do produto rodando de verdade (ABRA cada arquivo e descreva o que vê):\n" + "\n".join(f"- {x}" for x in shots))
                self.store.event("visual", arquivos=len(shots))
            else:
                lines.append(f"captura de tela NÃO foi possível: {err[:300]}")
                self.store.event("visual_falhou", motivo=err[:200])
        lines.append("falhas/lições recentes:\n" + (self.store.lessons(6) or "(nenhuma)"))
        return "\n".join(lines)
