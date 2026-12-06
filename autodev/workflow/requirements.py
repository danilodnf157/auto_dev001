"""MATRIZ DE REQUISITOS: o que o USUÁRIO FINAL precisa ver funcionando, extraído do pedido e medido item a item.
O modelo propõe a lista e dá vereditos; o CÓDIGO valida, grava e decide a cobertura. 'Pronto' só existe quando
todos os requisitos `core` estão `atendido` com evidência — teste verde e tela bonita não bastam."""
from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

STATUSES = ("nao_verificado", "atendido", "parcial", "falhou", "substituido")
PRIORITIES = ("core", "extra")
MIN_ITEMS, MAX_ITEMS = 8, 25
MIN_EVIDENCE = 10               # evidência vazia/curta não sustenta 'atendido'
BLOQUEIA_DONE = ("erro_js", "pagina_vazia", "painel_falso")      # achados da sonda que reprovam o 'pronto' por si sós
GRAVE = BLOQUEIA_DONE + ("botoes_mortos", "link_quebrado", "overflow_horizontal", "controle_cru", "sem_indicador_de_espera", "sem_foco_visivel")        # achados que rebaixam os requisitos afetados


def file(p) -> Path:
    return p.state_dir / "requirements.json"


def goal_hash(goal: str) -> str:
    return hashlib.sha256(" ".join(goal.split()).encode()).hexdigest()[:16]


def load(p) -> Optional[Dict[str, Any]]:
    f = file(p)
    if not f.exists():
        return None
    try:
        d = json.loads(f.read_text())
    except (json.JSONDecodeError, OSError):
        return None
    return d if isinstance(d.get("items"), list) and d["items"] else None


def save(p, data: Dict[str, Any]) -> None:
    f = file(p)
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False))
    tmp.replace(f)


def validate(data: Dict[str, Any]) -> List[str]:
    items = data.get("requirements")
    if not isinstance(items, list):
        return ["campo requirements (lista) obrigatório"]
    errs: List[str] = []
    if not (MIN_ITEMS <= len(items) <= MAX_ITEMS):
        errs.append(f"a lista tem {len(items)} requisitos; precisa ter de {MIN_ITEMS} a {MAX_ITEMS}")
    ids = []
    for i, r in enumerate(items):
        if not isinstance(r, dict):
            errs.append(f"item {i} não é objeto"); continue
        rid = r.get("id")
        ids.append(rid)
        if not isinstance(rid, str) or not re.fullmatch(r"R-\d{2,3}", rid):
            errs.append(f"item {i}: id deve ser R-01, R-02…")
        if not str(r.get("titulo", "")).strip():
            errs.append(f"{rid}: falta titulo")
        if len(str(r.get("cenario", "")).strip()) < 15:
            errs.append(f"{rid}: cenario vazio/curto (passos que uma pessoa faz na tela para ver isso funcionando)")
        if r.get("prioridade") not in PRIORITIES:
            errs.append(f"{rid}: prioridade deve ser core ou extra")
    if len(set(ids)) != len(ids):
        errs.append("ids duplicados")
    if items and not any(isinstance(r, dict) and r.get("prioridade") == "core" for r in items):
        errs.append("precisa de pelo menos 1 requisito core")
    return errs


def _memory(project, idea: str) -> str:
    from autodev.knowledge import memory                       # import tardio: memory não depende de requirements na carga
    return memory.context(project, idea, 1500, 2000)


def _norm(s: str) -> str:
    return " ".join(re.sub(r"[^\w]+", " ", s.lower()).split())


def ensure(project, store, agent_mod, idea: str, ask) -> Tuple[bool, str]:
    """Extrai a matriz na 1ª rodada e quando o pedido mudar. `ask` é planner._ask (injeção para evitar import circular)."""
    h = goal_hash(idea)
    cur = load(project)
    if cur and cur.get("goal_hash") == h:
        return True, ""
    prompt = (
        "Você é o EXTRATOR DE REQUISITOS de um sistema autônomo de desenvolvimento. Leia o pedido e liste o que uma PESSOA "
        "USANDO o produto precisa conseguir fazer/ver para dizer 'isso funciona'. Do ponto de vista do USUÁRIO FINAL, nunca de "
        "módulos internos.\n\n"
        f"# PROJETO {project.name}\n{project.brief()}\n\n# PEDIDO\n{idea}\n\n" + (memory_block + "\n\n" if (memory_block := _memory(project, idea)) else "") +
        "Regras:\n"
        f"- Entre {MIN_ITEMS} e {MAX_ITEMS} requisitos. Cada capacidade pedida vira requisito próprio (ex.: modo manual e modo por IA são DOIS; "
        "configurar chave de API com 'Testar conexão' e mostrar erros reais é um; jogos/exemplos prontos para abrir é outro).\n"
        "- `prioridade`: core = sem isso o produto não serve; extra = desejável. Pelo menos 1 core.\n"
        "- `cenario`: passos CONCRETOS na tela (clicar onde, digitar o quê, o que deve aparecer) — alguém precisa conseguir repeti-los.\n"
        "- Nada de requisito de bastidor ('ter módulo X', 'ter N testes'). Nada de painel que mostre o estado do próprio AutoDev.\n\n"
        'Responda APENAS com ```json {"requirements":[{"id":"R-01","titulo":"…","cenario":"…","prioridade":"core"}]}```. NÃO altere arquivos.'
    )
    data, errs = ask(project, store, agent_mod, prompt, "requisitos_turn", validate, tries=3)
    if errs:
        return False, "; ".join(errs[:3])
    old = {_norm(i["titulo"]): i for i in (cur or {}).get("items", [])}
    items = []
    for r in data["requirements"]:
        prev = old.get(_norm(r["titulo"]), {})
        items.append({"id": r["id"], "titulo": r["titulo"].strip(), "cenario": r["cenario"].strip(), "prioridade": r["prioridade"],
                      "status": prev.get("status", "nao_verificado"), "evidencia": prev.get("evidencia", ""),
                      "verificado": prev.get("verificado")})
    save(project, {"goal_hash": h, "created": time.strftime("%Y-%m-%dT%H:%M:%S"), "items": items})
    store.event("requisitos", total=len(items), core=sum(1 for i in items if i["prioridade"] == "core"))
    return True, ""


def coverage(data: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    items = [i for i in (data or {}).get("items", []) if i.get("status") != "substituido"]       # substituído por decisão fixada do dono: sai da conta
    core = [i for i in items if i["prioridade"] == "core"]
    ok = lambda i: i["status"] == "atendido" and len(str(i.get("evidencia", "")).strip()) >= MIN_EVIDENCE
    return {"total": len(items), "atendidos": sum(1 for i in items if ok(i)),
            "core_total": len(core), "core_atendidos": sum(1 for i in core if ok(i)),
            "percent": round(100 * sum(1 for i in items if ok(i)) / len(items)) if items else 0,
            "done": bool(core) and all(ok(i) for i in core)}


def pending(data: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Requisitos NÃO atendidos, core primeiro."""
    items = [i for i in (data or {}).get("items", []) if i["status"] != "substituido"
             and not (i["status"] == "atendido" and len(str(i.get("evidencia", "")).strip()) >= MIN_EVIDENCE)]
    return sorted(items, key=lambda i: (i["prioridade"] != "core", i["id"]))


def render(data: Optional[Dict[str, Any]], only_pending: bool = False, with_scenario: bool = True) -> str:
    items = pending(data) if only_pending else [i for i in (data or {}).get("items", []) if i["status"] != "substituido"]
    rows = []
    for i in items:
        row = f"- {i['id']} [{i['prioridade']}] ({i['status']}) {i['titulo']}"
        if with_scenario:
            row += f"\n    cenário: {i['cenario']}"
        if i.get("evidencia") and i["status"] != "atendido":
            row += f"\n    última evidência: {str(i['evidencia'])[:200]}"
        rows.append(row)
    return "\n".join(rows) or "(nenhum)"


# ---------------------------------------------------------------- VERIFICAÇÃO EM FATIAS
# `provado` = o avaliador declarou que EXECUTOU o cenário; sem isso o carimbo `verificado` é só uma olhada e o requisito segue na fila de prova.
# Um avaliador que olha 38 requisitos num turno só não executa cenário nenhum (no gamecraft: 1/38 atendidos depois de 116 tarefas, com o
# próprio avaliador escrevendo "não executei o fluxo"). Aqui o CÓDIGO escolhe poucos requisitos por vez, os mais velhos/críticos, e o
# avaliador PROVA cada um no navegador. Requisito verificado e sem nada novo não é reverificado (zero token à toa).
SLICE = 6                  # requisitos provados por avaliação
STALE_DRIFT = 15           # tarefas concluídas (de qualquer requisito) desde a verificação: o código pode ter mudado por baixo dele
_ORDER = {"falhou": 0, "parcial": 1, "nao_verificado": 2, "atendido": 3}


def _ts(s: Any) -> float:
    try:
        return time.mktime(time.strptime(str(s)[:19], "%Y-%m-%dT%H:%M:%S"))
    except (ValueError, TypeError):
        return 0.0


def stale(data: Optional[Dict[str, Any]], tasks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Requisitos (não substituídos) que precisam de verificação AGORA: nunca verificados, ou com tarefa própria concluída depois da
    última verificação, ou com STALE_DRIFT+ tarefas concluídas (de qualquer requisito) desde então. Ordenados do mais urgente ao menos."""
    out = []
    done = [t for t in tasks if t.get("status") == "done"]
    for it in (data or {}).get("items", []):
        if it.get("status") == "substituido":
            continue
        v = _ts(it.get("verificado")) if it.get("verificado") else 0.0
        v = v + 1.0 if v else v                 # 'verificado' tem resolução de 1 s: tarefa concluída no mesmo segundo da prova não a invalida
        if not v:
            out.append((it, "nunca verificado")); continue
        if it.get("provado") is not True:       # carimbo antigo (sem o campo) ou o avaliador admitiu que NÃO executou o cenário: não é prova
            out.append((it, "a última avaliação não executou o cenário")); continue
        mine = [t for t in done if it["id"] in (t.get("req") if isinstance(t.get("req"), list) else [t.get("req")]) and float(t.get("updated") or 0) > v]
        drift = sum(1 for t in done if float(t.get("updated") or 0) > v)
        if mine:
            out.append((it, f"{len(mine)} tarefa(s) própria(s) concluída(s) depois da verificação"))
        elif drift >= STALE_DRIFT:
            out.append((it, f"{drift} tarefas concluídas depois da verificação"))
    out.sort(key=lambda x: (x[0]["prioridade"] != "core", bool(x[0].get("verificado")), _ORDER.get(x[0]["status"], 2), _ts(x[0].get("verificado")), x[0]["id"]))
    return [{**it, "_porque": why} for it, why in out]


def verification_slice(data: Optional[Dict[str, Any]], tasks: List[Dict[str, Any]], n: int = SLICE) -> List[Dict[str, Any]]:
    return stale(data, tasks)[:n]


def affected(data: Dict[str, Any], page: str) -> List[str]:
    """Quais requisitos um achado numa página afeta: a home afeta todos; outra página, os que a citam."""
    if page in ("", "/"):
        return [i["id"] for i in data["items"]]
    return [i["id"] for i in data["items"] if page in f"{i['titulo']} {i['cenario']} {i.get('evidencia', '')}"]


def merged(data: Dict[str, Any], verdicts: List[Dict[str, Any]], findings: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Aplica vereditos a uma CÓPIA da matriz (função pura). Código rebaixa: 'atendido' sem evidência, e requisitos afetados
    por achado GRAVE da sonda."""
    data = json.loads(json.dumps(data))
    by_id = {i["id"]: i for i in data["items"]}
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    for v in verdicts or []:
        it = by_id.get(v.get("id"))
        if not it:
            continue
        st = v.get("status") if v.get("status") in STATUSES else "nao_verificado"
        ev = str(v.get("evidencia", "")).strip()
        if st == "atendido" and len(ev) < MIN_EVIDENCE:
            st, ev = "parcial", ev or "avaliador não apresentou evidência"
        proved = v.get("executado") is not False                    # o avaliador diz se EXECUTOU o cenário (ausente = vale, compatível com o formato antigo)
        if st == "atendido" and not proved:
            st, ev = "parcial", f"não executado pelo avaliador (atendido recusado): {ev}"
        it.update(status=st, evidencia=ev[:600], verificado=now, provado=proved)
    for f in findings or []:
        if f.get("kind") not in GRAVE or f.get("severity", "grave") != "grave":
            continue
        for rid in affected(data, f.get("page", "/")):
            it = by_id[rid]
            if it["status"] == "atendido":
                it.update(status="parcial", evidencia=f"REBAIXADO pela sonda: {f.get('msg', f.get('kind'))}"[:600], verificado=now)
    return data


def vet_retired(verdicts: List[Dict[str, Any]], data: Optional[Dict[str, Any]], decisions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """O avaliador PROPÕE 'substituido' (o requisito contradiz uma decisão fixada do dono); o CÓDIGO só aceita se a decisão citada existe, é
    uma decisão/regra FIXADA e fala do mesmo assunto (>=2 palavras de conteúdo em comum). Senão volta a 'falhou' — nunca some em silêncio."""
    from autodev.knowledge import memory
    items = {i["id"]: i for i in (data or {}).get("items", [])}
    pinned = {d["id"]: d for d in decisions if d.get("pin") and d.get("kind") in ("decisao", "regra")}
    out = []
    for v in verdicts or []:
        if v.get("status") != "substituido":
            out.append(v); continue
        it, dec = items.get(v.get("id")), pinned.get(str(v.get("decisao", "")).strip())
        stem = lambda text: {w[:5] for w in memory.tokens(text)}          # 'exportar' e 'exporta' são o mesmo assunto
        shared = len(stem(f"{it['titulo']} {it['cenario']}") & stem(dec["text"])) if (it and dec) else 0
        if dec and shared >= 2:
            out.append({**v, "evidencia": f"SUBSTITUÍDO pela decisão fixada {dec['id']}: {dec['text'][:200]}"})
        else:
            why = "decisão citada não existe/não é fixada" if not dec else "a decisão fixada não trata do mesmo assunto do requisito"
            out.append({**v, "status": "falhou", "evidencia": f"substituição recusada pelo código ({why}). {v.get('evidencia', '')}"[:600]})
    return out


def blockers(findings: Optional[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """Achados que, sozinhos, proíbem 'pronto' (erro de JS, página em branco, painel falso)."""
    return [f for f in findings or [] if f.get("kind") in BLOQUEIA_DONE and f.get("severity", "grave") == "grave"]


def decide(data: Optional[Dict[str, Any]], verdicts: List[Dict[str, Any]], findings: Optional[List[Dict[str, Any]]] = None,
           decisions: Optional[List[Dict[str, Any]]] = None) -> Tuple[bool, Dict[str, Any], Dict[str, Any]]:
    """(done, cobertura, matriz resultante). `done` é do CÓDIGO: todos os core atendidos com evidência e nenhum achado bloqueante.
    `decisions` = memória do projeto: sem ela, nenhuma substituição de requisito é aceita."""
    new = merged(data, vet_retired(verdicts, data, decisions or []), findings)
    cov = coverage(new)
    return bool(cov["done"] and not blockers(findings)), cov, new


def apply_verdicts(project, verdicts: List[Dict[str, Any]], findings: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    data = load(project)
    if not data:
        return coverage(None)
    from autodev.knowledge import memory
    verdicts = vet_retired(verdicts, data, memory.load(project.state_dir))
    new = merged(data, verdicts, findings)
    save(project, new)
    return coverage(new)
