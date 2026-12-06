"""Feedback de usuários -> tarefas de correção. O produto grava <feedback_dir>/*.json (contrato em invariants.py);
aqui o AutoDev lê, o modelo forte transforma em tarefas com teste que reproduz usando o estado anexo, e o status é atualizado."""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, List

from autodev.core.project import Project
from autodev.workflow import planner


def folder(p: Project) -> Path:
    return p.dir / p.cfg.get("product", {}).get("feedback_dir", "feedback")


def load_all(p: Project) -> List[Dict[str, Any]]:
    d = folder(p)
    out = []
    for f in sorted(d.glob("fb-*.json")) if d.exists() else []:
        try:
            out.append(json.loads(f.read_text()))
        except json.JSONDecodeError:
            pass
    return out


def _save(p: Project, item: Dict[str, Any]) -> None:
    item["updated"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    (folder(p) / f"{item['id']}.json").write_text(json.dumps(item, indent=2, ensure_ascii=False))


def pending(p: Project) -> List[Dict[str, Any]]:
    return [i for i in load_all(p) if i.get("status") == "novo"]


def ingest(p: Project, store, agent_mod, log=print, limit: int = 5) -> List[Dict[str, Any]]:
    """Transforma feedbacks novos em tarefas. Devolve as tarefas criadas."""
    items = pending(p)[:limit]
    if not items:
        return []
    blocks = []
    for i in items:
        st = json.dumps(i.get("state"), ensure_ascii=False)[:1500] if i.get("state") is not None else "(sem estado)"
        blocks.append(f"### Feedback {i['id']} (página {i.get('page', '?')}, tela {i.get('screen')})\n"
                      f"O que está errado: {i['text']}\nO que esperava: {i.get('expected') or '(não disse)'}\nEstado do projeto no momento: {st}")
    idea = ("FEEDBACK REAL DE USUÁRIOS DO PRODUTO. Transforme cada problema em tarefa(s) de correção. Cada correção precisa de um teste "
            "que REPRODUZ o problema usando o estado anexo como fixture (arquivo `tests/fixtures/<id>.json`, que o sistema já cria; cite-o em `reads`). "
            "Se o feedback for uma ideia/pedido e não um bug, crie a tarefa da funcionalidade. Se for vago demais para virar teste, "
            "crie 1 tarefa de pesquisa/diagnóstico.\n\n" + "\n\n".join(blocks))
    before = {t["id"] for t in store.tasks()}
    created, errs = planner.plan(p, store, agent_mod, idea, max_tasks=len(items) * 2 + 1)
    if errs:
        log(f"  ⚠ não consegui transformar o feedback em tarefas: {errs[0][:120]}")
        return []
    for t in created:
        fx = {}
        for i in items:
            path = f"tests/fixtures/{i['id']}.json"
            if i.get("state") is not None:
                fx[path] = json.dumps({"feedback": i["text"], "esperado": i.get("expected"), "page": i.get("page"), "state": i["state"]}, ensure_ascii=False, indent=1)
        if t["id"] in before:                     # já estava na fila (duplicata reconhecida): soma a origem e a fixture, não recria nem sobrescreve
            planner.merge_origin(store, t["id"], "feedback:" + ",".join(i["id"] for i in items))
            store.update(t["id"], fixtures={**(t.get("fixtures") or {}), **fx}, reads=list(dict.fromkeys((t.get("reads") or []) + list(fx))))
            continue
        store.update(t["id"], fixtures=fx, origin="feedback:" + ",".join(i["id"] for i in items),
                     reads=list(dict.fromkeys((t.get("reads") or []) + list(fx))))
    ids = [t["id"] for t in created]
    for i in items:
        i["status"], i["tasks"] = "em-triagem", ids
        _save(p, i)
    store.event("feedback_ingested", itens=len(items), tarefas=",".join(ids))
    log(f"📬 {len(items)} feedback(s) viraram {len(ids)} tarefa(s): {', '.join(ids)}")
    return created


def sync_resolved(p: Project, store, commit: str = "") -> List[str]:
    """Feedback cujas tarefas estão todas concluídas fica 'resolvido' (o painel do dono vê)."""
    done = {t["id"] for t in store.tasks() if t["status"] in ("done", "dropped")}
    out = []
    for i in load_all(p):
        if i.get("status") == "em-triagem" and i.get("tasks") and all(t in done for t in i["tasks"]):
            i["status"], i["resolvedIn"] = "resolvido", commit
            _save(p, i)
            out.append(i["id"])
    return out
