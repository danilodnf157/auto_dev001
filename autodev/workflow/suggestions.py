"""CAIXA DE SUGESTÕES: o dono escreve observações no app enquanto o AutoDev trabalha; o CÓDIGO as guarda, vira requisito
na matriz (para o avaliador cobrar) e o planejador as transforma em tarefas na fila — sem parar o que está rodando.

Armazenamento append-only (`suggestions.jsonl`): o app acrescenta sugestões, o trabalhador acrescenta atualizações de
status; quem lê dobra as linhas por id. Assim os dois processos nunca disputam um arquivo reescrito."""
from __future__ import annotations

import json
import threading
import time
from typing import Any, Dict, List, Optional

from autodev.knowledge import memory
from autodev.workflow import planner, requirements

MAX_TEXT = 4000
MAX_ATTEMPTS = 2          # planejar falhou 2x: vira 'erro' (a tela mostra e o dono decide), nunca fica em laço gastando token
PRIORITY = 50             # à frente da fila comum (100), atrás das regras imutáveis
_lock = threading.Lock()


def file(p):
    return p.state_dir / "suggestions.jsonl"


def _append(p, rec: Dict[str, Any]) -> None:
    f = file(p)
    f.parent.mkdir(parents=True, exist_ok=True)
    with f.open("a") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


def load(p) -> List[Dict[str, Any]]:
    f = file(p)
    if not f.exists():
        return []
    items: Dict[str, Dict[str, Any]] = {}
    for line in f.read_text().splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if not isinstance(r, dict) or "id" not in r:
            continue
        if "text" in r:
            items[r["id"]] = {"status": "nova", "tasks": [], "tentativas": 0, **r}
        elif r["id"] in items:
            items[r["id"]].update({k: v for k, v in r.items() if k != "id"})
    return list(items.values())


def add(p, text: str) -> Dict[str, Any]:
    text = (text or "").strip()[:MAX_TEXT]
    if not text:
        raise ValueError("sugestão vazia")
    with _lock:
        sid = f"S-{len(load(p)) + 1:02d}"
        rec = {"id": sid, "t": time.time(), "text": text}
        _append(p, rec)
    return {"status": "nova", "tasks": [], "tentativas": 0, **rec}


def pending(p) -> List[Dict[str, Any]]:
    return [i for i in load(p) if i["status"] == "nova"]


def mark(p, sid: str, **fields: Any) -> None:
    _append(p, {"id": sid, "t": time.time(), **fields})


def retry(p, sid: str) -> bool:
    """O dono manda tentar de novo uma sugestão que deu 'erro'."""
    cur = next((i for i in load(p) if i["id"] == sid), None)
    if not cur or cur["status"] != "erro":
        return False
    mark(p, sid, status="nova", tentativas=0, erro="")
    return True


def title_of(text: str) -> str:
    first = " ".join(text.split())
    for sep in (". ", "\n", "; "):
        first = first.split(sep)[0]
    return first[:90].strip() or "Sugestão do usuário"


def _add_requirement(p, item: Dict[str, Any]) -> Optional[str]:
    """Cria o requisito da sugestão POR CÓDIGO (sem gastar turno nem perder vereditos já dados). core: o dono pediu, então 'pronto'
    só vale com ela comprovada."""
    data = requirements.load(p)
    if not data:
        return None
    for it in data["items"]:
        if it.get("origem") == item["id"]:
            return it["id"]
    nums = [int(i["id"][2:]) for i in data["items"] if i["id"][2:].isdigit()]
    rid = f"R-{max(nums or [0]) + 1:02d}"
    cen = " ".join(item["text"].split())
    if len(cen) < 15:
        cen = f"O dono pediu: {cen}"
    data["items"].append({"id": rid, "titulo": title_of(item["text"]), "cenario": cen[:600], "prioridade": "core",
                          "status": "nao_verificado", "evidencia": "", "verificado": None, "origem": item["id"]})
    goal = p.state_dir / "goal.txt"
    if goal.exists():                       # o pedido cresce junto: o hash acompanha e a matriz não é reextraída do zero
        goal.write_text(goal.read_text().rstrip() + f"\n\n# SUGESTÃO DO DONO {item['id']} ({time.strftime('%Y-%m-%d %H:%M')})\n{item['text']}")
        data["goal_hash"] = requirements.goal_hash(goal.read_text())
    requirements.save(p, data)
    return rid


def ingest(p, store, agent_mod, log=print, limit: int = 5) -> List[Dict[str, Any]]:
    """Sugestões novas -> requisitos -> tarefas na fila. Devolve as tarefas criadas. Nunca levanta: falha vira status 'erro'."""
    items = pending(p)[:limit]
    if not items:
        return []
    rids = {}
    for i in items:
        rid = i.get("req") or _add_requirement(p, i)
        if rid:
            rids[i["id"]] = rid
            if not i.get("req"):
                mark(p, i["id"], req=rid)
    for i in items:                         # decisão do dono: fixada na memória, reinjetada em toda tarefa daqui pra frente
        memory.add(p.state_dir, "decisao", f"SUGESTÃO DO DONO {i['id']}: {i['text']}", source="dono", pin=True)
    blocks = "\n\n".join(f"### Sugestão {i['id']}" + (f" (já virou o requisito {rids[i['id']]}: cite-o em `req`)" if i["id"] in rids else "") + f"\n{i['text']}"
                         for i in items)
    idea = ("SUGESTÕES DO DONO DO PRODUTO, escritas enquanto você trabalhava. Cada uma é um pedido real e específico: transforme em tarefa(s) "
            "pequenas e testáveis que a entreguem DE VERDADE ao usuário final (nada de painel de bastidor). Se a sugestão for uma crítica "
            "('achei feio', 'não entendi X'), a tarefa corrige o que a causa. Se for vaga demais para virar teste, crie 1 tarefa de pesquisa/diagnóstico. "
            "Não duplique tarefas que já estão na fila.\n\n" + blocks)
    before = {t["id"] for t in store.tasks()}
    try:
        created, errs = planner.plan(p, store, agent_mod, idea, max_tasks=len(items) * 2 + 1)
    except Exception as e:                  # a caixa de sugestões jamais derruba o trabalho em andamento
        created, errs = [], [f"{type(e).__name__}: {e}"]
    if errs:
        why = "; ".join(errs)[:300]
        for i in items:
            n = i.get("tentativas", 0) + 1
            mark(p, i["id"], tentativas=n, erro=why, status="erro" if n >= MAX_ATTEMPTS else "nova")
        store.event("sugestao_falhou", itens=",".join(i["id"] for i in items), motivo=why)
        log(f"  ⚠ não consegui transformar a sugestão em tarefas: {why[:120]}")
        return []
    ids = [t["id"] for t in created]
    for t in created:
        if t["id"] in before:                       # a mesma correção já estava na fila: o pedido do dono soma a origem e passa na frente
            planner.merge_origin(store, t["id"], "sugestao:" + ",".join(i["id"] for i in items)); store.update(t["id"], priority=PRIORITY)
            continue
        store.update(t["id"], origin="sugestao:" + ",".join(i["id"] for i in items), priority=PRIORITY)
    for i in items:
        mark(p, i["id"], status="na_fila", tasks=ids, erro="")
    store.event("sugestao_enfileirada", itens=",".join(i["id"] for i in items), tarefas=",".join(ids))
    log(f"💡 {len(items)} sugestão(ões) do dono viraram {len(ids)} tarefa(s): {', '.join(ids)}")
    return created


def sync(p, store) -> List[str]:
    """Sugestão cujas tarefas estão todas concluídas fica 'aplicada'."""
    done = {t["id"] for t in store.tasks() if t["status"] in ("done", "dropped")}
    out = []
    for i in load(p):
        if i["status"] == "na_fila" and i["tasks"] and all(t in done for t in i["tasks"]):
            mark(p, i["id"], status="aplicada")
            store.event("sugestao_aplicada", id=i["id"])
            out.append(i["id"])
    return out
