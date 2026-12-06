"""DOCUMENTOS GERADOS POR CÓDIGO a partir do disco: o HANDOFF.md (retomar sem perguntar nada) e o livro de motores MOTORES.md (o que entrou, erros
meus, limites). Nada aqui é opinião do modelo. Mora em `workflow` porque lê fila, requisitos e sugestões; a memória (`knowledge.memory`) só guarda."""
from __future__ import annotations

import json
import re
import time
from typing import Any, Dict, List

from autodev.knowledge import learning, memory
from autodev.workflow import priority, requirements, suggestions


# ---------------------------------------------------------------- LIVRO DE MOTORES (estilo Archi2: RESUMO-MOTORES, "Erros meus", "Limites")
def ledger(project, store) -> str:
    """Registro honesto, gerado por CÓDIGO, de cada fatia (tarefa/motor): o que entrou (commit, testes, tentativas, modelo), os 'erros meus'
    achados antes de entregar (lições da própria tarefa) e os limites ditos de cara (falhou/removida e por quê)."""
    done_ev: Dict[str, Dict[str, Any]] = {}
    ef = store.events_file
    for line in (ef.read_text(errors="ignore").splitlines() if ef.exists() else []):
        if '"task_done"' in line:
            try:
                e = json.loads(line)
                done_ev[e["task"]] = e
            except (ValueError, KeyError):
                pass
    lessons: Dict[str, List[str]] = {}
    for i in memory.load(project.state_dir):
        m = re.match(r"(T-\d+)\b", i["text"])
        if i["kind"] == "licao" and m:
            lessons.setdefault(m.group(1), []).append(i["text"])
    tasks = store.tasks()
    ok = [t for t in tasks if t["status"] == "done"]
    L = [f"# MOTORES — {project.name}", "_Livro gerado por código a partir do disco (tarefas, eventos, memória). Nada aqui é autodeclarado pelo modelo._", "",
         f"## Entregues ({len(ok)})", "| tarefa | requisito | o que entrou | commit | testes | tentativa/modelo |", "|---|---|---|---|---|---|"]
    for t in ok:
        e = done_ev.get(t["id"], {})
        L.append(f"| {t['id']} | {t.get('req') or '—'} | {str(t['title'])[:80]} | {t.get('commit') or e.get('commit') or ''} | {str(e.get('tests', ''))[:60]} | {e.get('attempt', '?')}/{e.get('model', '?')} |")
    err = [(tid, x) for tid, xs in lessons.items() for x in xs if any(t["id"] == tid and t["status"] == "done" for t in tasks)]
    L += ["", "## Erros meus (achados antes de entregar)"] + ([f"- {x[:260]}" for _, x in err] or ["- (nenhum registrado)"])
    bad = [t for t in tasks if t["status"] in ("failed", "dropped")]
    L += ["", "## Limites (ditos de cara): falhou ou foi removida"] + (
        [f"- {t['id']} [{t['status']}] {str(t['title'])[:80]} — {str(t.get('error') or '')[:200]}" for t in bad] or ["- (nenhum)"])
    text = "\n".join(L)
    (project.state_dir / "MOTORES.md").write_text(text)
    return text


# ---------------------------------------------------------------- HANDOFF (gerado por código; sem modelo)
def handoff(project, store) -> str:
    sd = project.state_dir
    goal = (sd / "goal.txt").read_text() if (sd / "goal.txt").exists() else "(sem mandato salvo)"
    reqs = requirements.load(project)
    cov = requirements.coverage(reqs) if reqs else None
    tasks = store.tasks()
    by = lambda st: [t for t in tasks if t["status"] == st]
    L = [f"# HANDOFF — {project.name}", f"_gerado por código em {time.strftime('%Y-%m-%d %H:%M:%S')}; leia isto ANTES de agir. Nada aqui é opinião: veio do disco._", "",
         "## Mandato (o que o dono pediu)", goal[:1800] + ("…" if len(goal) > 1800 else ""), ""]
    if cov:
        L += [f"## Requisitos: {cov['atendidos']}/{cov['total']} atendidos (core {cov['core_atendidos']}/{cov['core_total']}) — {'PRONTO' if cov['done'] else 'NÃO está pronto'}"]
        L += [f"- {i['id']} [{i['prioridade']}] {i['status']}: {i['titulo']}" for i in requirements.pending(reqs)[:12]]
        L.append("")
    L += [f"## Fila: {len(by('done'))} prontas · {len(by('pending'))} pendentes · {len(by('failed'))} falharam · {len(by('running'))} rodando"]
    L += [f"- próxima: {t['id']} {t['title']}" for t in priority.rank(store.tasks(), reqs)[:4]]
    L += [f"- FALHOU {t['id']} {t['title']}: {str(t.get('error') or '')[:160]}" for t in by("failed")[-6:]]
    L.append("")
    pend = [s for s in suggestions.load(project) if s["status"] != "aplicada"]
    if pend:
        L += ["## Sugestões do dono em aberto"] + [f"- {s['id']} ({s['status']}): {s['text'][:140]}" for s in pend[:8]] + [""]
    mem = sorted(memory.load(sd), key=lambda i: (not i.get("pin"), i["kind"] not in ("decisao", "regra"), -i.get("t", 0)))
    L += ["## Decisões e regras vigentes (não reabrir sem motivo)"] + [f"- [{i['id']}] {'📌 ' if i.get('pin') else ''}{i['text'][:220]}" for i in mem if i["kind"] in ("decisao", "regra")][:20] + [""]
    try:
        ls = learning.summary(store)
        if ls:
            L += ["## O que o AutoDev aprendeu com os erros (medido, não opinião)"] + [f"- {x['titulo']}: {x['falhas']} falha(s) — {x['estado']}" for x in ls[:8]] + [""]
    except Exception:
        pass
    L += ["## Últimos eventos"] + [f"- {e.get('ts', '')} {e.get('kind')} {e.get('task', '')}" for e in store.tail_events(8)] + ["",
          "## Como retomar", f"Livro de motores (entregas, erros meus, limites): `{sd}/MOTORES.md`.", f"`autodev -C {project.dir} do --no-plan` (continua a fila e avalia) · `autodev -C {project.dir} status` · painel: `autodev app`"]
    text = "\n".join(L)
    (sd / "HANDOFF.md").write_text(text)
    try:
        ledger(project, store)                          # livro de motores: atualizado junto com o handoff
    except Exception:
        pass
    return text
