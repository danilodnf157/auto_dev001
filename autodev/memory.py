"""MEMÓRIA DURÁVEL — o AutoDev não pode ser um assistente com Alzheimer.

Três camadas, todas em arquivos legíveis e escritas/lidas por CÓDIGO (o modelo só propõe, o código valida, grava e injeta):
  1. PROJETO  (.autodev/<projeto>/memory.jsonl): decisões, regras, fatos e lições daquele produto. Decisões do dono ficam FIXADAS
     (nunca saem do contexto). Quem executa recebe só o que é relevante à tarefa — a história inteira, não as "últimas 8 linhas".
  2. GLOBAL   (~/.autodev/memory/global.jsonl + autodev/memory_seed.jsonl): lições e PADRÕES DE ARQUITETURA que valem para qualquer
     projeto. Um projeto novo já nasce sabendo o que os outros aprenderam (e a semente versionada no repositório vale em qualquer máquina).
  3. HANDOFF  (.autodev/<projeto>/HANDOFF.md): resumo gerado por código do estado real (mandato, requisitos, fila, falhas, decisões),
     para uma sessão nova — humana ou de outro agente — retomar sem perguntar nada.

Armazenamento append-only dobrado por id (como suggestions.py): processos diferentes nunca disputam um arquivo reescrito."""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

KINDS = ("decisao", "regra", "fato", "licao", "padrao")
WEIGHT = {"decisao": 3.0, "regra": 3.0, "fato": 2.0, "padrao": 1.5, "licao": 1.0}
MIN_TEXT, MAX_TEXT = 12, 700
SEED = Path(__file__).with_name("memory_seed.jsonl")
STOP = set("para como mais onde quando sobre entre depois antes todo toda todos todas isso essa esse essas esses você deve devem fazer sempre "
           "cada ainda também apenas porque pelo pela pelos pelas uma umas uns seu sua seus suas nada tudo outro outra the and with from that".split())
PRIVATE = re.compile(r"/home/|\.worktrees|/tmp/|sk-[A-Za-z0-9]{10,}|AIza[0-9A-Za-z_\-]{20,}")     # nada de caminho local nem segredo na memória global


def _home() -> Path:
    from .project import home
    return home()


def norm(s: str) -> str:
    return " ".join(re.sub(r"[^\w]+", " ", s.lower()).split())


def tokens(s: str) -> set:
    return {w for w in norm(s).split() if len(w) >= 4 and w not in STOP}


# ---------------------------------------------------------------- armazenamento (genérico: projeto e global)
def _append(f: Path, rec: Dict[str, Any]) -> None:
    f.parent.mkdir(parents=True, exist_ok=True)
    with f.open("a") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


def _fold(f: Path) -> List[Dict[str, Any]]:
    items: Dict[str, Dict[str, Any]] = {}
    if not f.exists():
        return []
    for line in f.read_text().splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if not isinstance(r, dict) or "id" not in r:
            continue
        if "text" in r:
            items[r["id"]] = {"status": "ativo", "pin": False, "tags": [], "why": "", "source": "", **r}
        elif r["id"] in items:
            items[r["id"]].update({k: v for k, v in r.items() if k != "id"})
    return list(items.values())


def _clean_tags(tags: Any) -> List[str]:
    if not isinstance(tags, list):
        return []
    return list(dict.fromkeys(norm(str(t))[:30] for t in tags if norm(str(t))))[:8]


def _add(f: Path, prefix: str, kind: str, text: str, why: str = "", tags: Optional[List[str]] = None, source: str = "", pin: bool = False,
         extra: Optional[Dict[str, Any]] = None) -> Optional[str]:
    """Grava uma memória. Devolve o id (o do existente, se o texto já estava lá) ou None se for inválida."""
    text = " ".join(str(text or "").split())
    if kind not in KINDS or len(text) < MIN_TEXT:
        return None
    text = text[:MAX_TEXT]
    cur = _fold(f)
    for it in cur:
        if it["status"] == "ativo" and norm(it["text"]) == norm(text):
            if pin and not it.get("pin"):
                _append(f, {"id": it["id"], "pin": True})
            return it["id"]
    mid = f"{prefix}-{len(cur) + 1:03d}"
    _append(f, {"id": mid, "kind": kind, "text": text, "why": " ".join(str(why or "").split())[:400], "tags": _clean_tags(tags or []),
                "source": source, "pin": bool(pin), "t": time.time(), **(extra or {})})
    return mid


# ---------------------------------------------------------------- projeto
def pfile(sd: Path) -> Path:
    return Path(sd) / "memory.jsonl"


def load(sd: Path, active_only: bool = True) -> List[Dict[str, Any]]:
    return [i for i in _fold(pfile(sd)) if not active_only or i["status"] == "ativo"]


def add(sd: Path, kind: str, text: str, why: str = "", tags: Optional[List[str]] = None, source: str = "", pin: bool = False) -> Optional[str]:
    return _add(pfile(sd), "M", kind, text, why, tags, source, pin)


def supersede(sd: Path, mid: str, reason: str = "") -> bool:
    """Uma decisão só sai quando OUTRA a substitui de forma explícita e justificada — nunca por esquecimento."""
    cur = next((i for i in load(sd) if i["id"] == mid), None)
    if not cur or cur.get("pin") and cur.get("source") == "dono":
        return False                                   # decisão do dono só o dono revoga
    _append(pfile(sd), {"id": mid, "status": "substituida", "motivo": str(reason)[:300], "t": time.time()})
    return True


def unpin(sd: Path, mid: str) -> bool:
    cur = next((i for i in load(sd) if i["id"] == mid), None)
    if not cur:
        return False
    _append(pfile(sd), {"id": mid, "status": "substituida", "motivo": "revogada pelo dono", "t": time.time()})
    return True


def facts(project) -> int:
    """Fatos do projeto lidos do disco (comandos, pastas, porta). Idempotente: o texto idêntico não duplica."""
    c, sd, n = project.cfg, project.state_dir, 0
    rows = [("Comando de teste da suíte: `%s`; testes ficam em %s." % (c.get("test_cmd"), ", ".join(c.get("test_dirs", []))), ["testes"]),
            ("Código-fonte em %s." % ", ".join(c.get("src_dirs", [])), ["estrutura"])]
    prod = c.get("product") or {}
    if prod:
        rows.append(("Produto web: sobe com `%s` (porta pela variável %s); páginas estáticas em %s/; feedback em %s/." %
                     (prod.get("serve_cmd"), prod.get("port_env", "PORT"), prod.get("web_dir", "public"), prod.get("feedback_dir", "feedback")), ["web", "servidor"]))
    for text, tags in rows:
        before = len(load(sd, False))
        add(sd, "fato", text, tags=tags, source="codigo")
        n += len(load(sd, False)) - before
    return n


def backfill(project) -> int:
    """Projeto que já tinha história (lessons.md, goal.txt) ganha memória estruturada na 1ª vez. Idempotente."""
    sd, n = project.state_dir, 0
    lf = sd / "lessons.md"
    for line in (lf.read_text().splitlines() if lf.exists() else []):
        if line.strip() and from_lesson(sd, line):
            n += 1
    gf = sd / "goal.txt"
    if gf.exists() and not any(i["source"] == "dono" for i in load(sd)):
        if add(sd, "decisao", "MANDATO DO DONO (início do projeto): " + " ".join(gf.read_text().split()), source="dono", pin=True):
            n += 1
    return n


def _score(it: Dict[str, Any], q: set) -> float:
    toks = tokens(it["text"] + " " + " ".join(it.get("tags", [])) + " " + it.get("why", ""))
    hit = len(toks & q)
    base = WEIGHT.get(it["kind"], 1.0)
    return (100 if it.get("pin") else 0) + (hit * base if hit else 0) + (0.3 if it["kind"] in ("decisao", "regra") else 0) + min(it.get("t", 0) / 1e12, 1)


def _render(items: List[Dict[str, Any]], budget: int) -> str:
    out, used = [], 0
    for it in items:
        row = f"- [{it['id']}] ({it['kind']}{', FIXADA' if it.get('pin') else ''}) {it['text']}" + (f" — porque: {it['why']}" if it.get("why") else "")
        if used + len(row) > budget:
            continue
        out.append(row); used += len(row) + 1
    return "\n".join(out)


def recall(sd: Path, query: str, budget: int = 2800, min_hits: int = 1) -> str:
    """Memória do PROJETO relevante para `query` (tarefa, arquivos, pedido). Fixadas sempre entram; o resto por afinidade."""
    q = tokens(query)
    items = load(sd)
    ranked = sorted((i for i in items if i.get("pin") or len(tokens(i["text"] + " " + " ".join(i.get("tags", []))) & q) >= min_hits or i["kind"] == "fato"),
                    key=lambda i: _score(i, q), reverse=True)
    return _render(ranked, budget)


# ---------------------------------------------------------------- global
def gfile() -> Path:
    return _home() / "memory" / "global.jsonl"


def gload() -> List[Dict[str, Any]]:
    seed = [{**i, "source": i.get("source") or "semente"} for i in _fold(SEED) if i["status"] == "ativo"]
    mine = [i for i in _fold(gfile()) if i["status"] == "ativo"]
    seen, out = set(), []
    for i in mine + seed:
        k = norm(i["text"])
        if k not in seen:
            seen.add(k); out.append(i)
    return out


def gadd(kind: str, text: str, why: str = "", tags: Optional[List[str]] = None, source: str = "", pin: bool = False) -> Optional[str]:
    if PRIVATE.search(text or "") or PRIVATE.search(why or ""):
        return None                                    # a memória global é compartilhada entre projetos: sem caminho local nem chave
    return _add(gfile(), "G", kind, text, why, tags, source, pin)


def grecall(query: str, budget: int = 2400, kinds: Optional[Iterable[str]] = None) -> str:
    q = tokens(query)
    pool = [i for i in gload() if (not kinds or i["kind"] in kinds)]
    ranked = [i for i in sorted(pool, key=lambda i: _score(i, q), reverse=True) if len(tokens(i["text"] + " " + " ".join(i.get("tags", []))) & q) >= 2 or i.get("pin")]
    return _render(ranked, budget)


def context(project, query: str, project_budget: int = 2800, global_budget: int = 2400) -> str:
    """Bloco único para os prompts do modelo forte (planejador, triagista, avaliador, extrator)."""
    parts = []
    mine = recall(project.state_dir, query, project_budget)
    if mine:
        parts.append("# MEMÓRIA DESTE PROJETO (decisões e regras já tomadas — respeite; se uma estiver errada, diga qual e por quê em `decisions` com `supersede`)\n" + mine)
    glob = grecall(query + " " + project.brief()[:800], global_budget)
    if glob:
        parts.append("# MEMÓRIA GLOBAL (o que deu certo/errado em OUTROS projetos e padrões de arquitetura reaproveitáveis)\n" + glob)
    return "\n\n".join(parts)


# ---------------------------------------------------------------- o que o modelo pode propor
DECISIONS_SCHEMA = ('Opcional: "decisions":[{"kind":"decisao|regra","text":"decisão DURÁVEL que quem vier depois precisa respeitar (arquitetura, contrato, convenção)",'
                    '"why":"por quê","tags":["palavras","do","assunto"],"supersede":["M-003"]}] — só o que vale para o resto do projeto; nada de tarefa.')


def record_from_model(project, store, data: Dict[str, Any], source: str) -> List[str]:
    """Valida e grava `decisions` devolvidas pelo modelo. Entrada inválida é ignorada (nunca derruba o fluxo)."""
    ids: List[str] = []
    raw = data.get("decisions") if isinstance(data, dict) else None
    for d in (raw if isinstance(raw, list) else [])[:5]:
        if not isinstance(d, dict):
            continue
        kind = d.get("kind") if d.get("kind") in ("decisao", "regra") else "decisao"
        mid = add(project.state_dir, kind, d.get("text", ""), d.get("why", ""), d.get("tags"), source=source)
        if mid:
            ids.append(mid)
        for old in d.get("supersede") or []:
            if isinstance(old, str) and old != mid:
                supersede(project.state_dir, old, f"substituída por {mid}: {str(d.get('why', ''))[:120]}")
    if ids:
        store.event("memoria_gravada", itens=",".join(ids), fonte=source)
    return ids


def from_lesson(sd: Path, text: str, files: Optional[List[str]] = None) -> Optional[str]:
    """Toda lição de falha também vira memória pesquisável por assunto/arquivo (antes só as últimas linhas chegavam ao modelo)."""
    from .agent import classify_infra
    text = re.sub(r"^(?:- )?\d{4}-\d{2}-\d{2}: ", "", text.strip())
    if classify_infra(text):                       # cota/modelo/rede: problema do ambiente, não aprendizado sobre o projeto
        return None
    tags = [Path(f).stem for f in (files or [])][:4]
    return add(sd, "licao", text[:MAX_TEXT], tags=tags, source="falha")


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
    for i in load(project.state_dir):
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
    from . import priority, requirements, suggestions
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
    mem = sorted(load(sd), key=lambda i: (not i.get("pin"), i["kind"] not in ("decisao", "regra"), -i.get("t", 0)))
    L += ["## Decisões e regras vigentes (não reabrir sem motivo)"] + [f"- [{i['id']}] {'📌 ' if i.get('pin') else ''}{i['text'][:220]}" for i in mem if i["kind"] in ("decisao", "regra")][:20] + [""]
    try:
        from . import learning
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


# ---------------------------------------------------------------- promoção: lição do projeto -> memória global
def validate_promotion(data: Dict[str, Any]) -> List[str]:
    errs: List[str] = []
    ls = data.get("licoes")
    if not isinstance(ls, list):
        return ["campo licoes (lista) obrigatório (pode ser vazia)"]
    for i, l in enumerate(ls[:8]):
        if not isinstance(l, dict) or len(str(l.get("text", ""))) < MIN_TEXT:
            errs.append(f"licoes[{i}]: text curto/ausente")
        elif PRIVATE.search(str(l.get("text", "")) + str(l.get("why", ""))):
            errs.append(f"licoes[{i}]: contém caminho local/segredo; generalize (a memória global vale para outros projetos)")
    pa = data.get("padrao")
    if pa:
        if not isinstance(pa, dict) or not all(len(str(pa.get(k, ""))) >= 15 for k in ("nome", "quando", "estrutura")):
            errs.append("padrao precisa de nome, quando e estrutura (≥15 chars cada)")
        elif PRIVATE.search(json.dumps(pa, ensure_ascii=False)):
            errs.append("padrao contém caminho local/segredo")
    return errs


def promote(project, store, agent_mod, ask) -> Tuple[int, str]:
    """Destila o que o projeto aprendeu em lições GERAIS (+ um padrão de arquitetura, se houver). Só roda se a memória do projeto mudou."""
    sd = project.state_dir
    items = [i for i in load(sd) if i["source"] != "semente"]
    mark = sd / "promoted.json"
    sig = len(items)
    try:
        if json.loads(mark.read_text()).get("n") == sig:
            return 0, "memória do projeto não mudou desde a última promoção"
    except (OSError, ValueError):
        pass
    if sig < 3:
        return 0, "pouca memória para destilar"
    blob = "\n".join(f"- ({i['kind']}) {i['text']}" + (f" — {i['why']}" if i.get("why") else "") for i in items[-60:])
    prompt = (
        "Você é o DESTILADOR de memória de um sistema autônomo de desenvolvimento. Abaixo está o que um projeto aprendeu. Extraia só o que "
        "vale para OUTROS projetos (lições gerais sobre processo, arquitetura, armadilhas de modelos fracos, ferramentas) e, se o projeto tiver "
        "uma arquitetura reaproveitável para criar protótipos, descreva-a como PADRÃO.\n\n"
        f"# PROJETO {project.name}\n{project.brief()[:1200]}\n\n# MEMÓRIA DO PROJETO\n{blob}\n\n"
        "Regras: generalize (nada de caminhos locais, nomes de arquivos do projeto, chaves); no máximo 8 lições, cada uma com `why` (a evidência) e `tags`; "
        "descarte o que é específico demais. Responda APENAS com ```json {\"licoes\":[{\"text\":\"…\",\"why\":\"…\",\"tags\":[\"…\"]}],"
        "\"padrao\":{\"nome\":\"…\",\"quando\":\"quando usar\",\"estrutura\":\"pastas/camadas/decisões-chave\",\"armadilhas\":\"…\"}}``` (padrao é opcional). NÃO altere arquivos."
    )
    data, errs = ask(project, store, agent_mod, prompt, "destilar_turn", validate_promotion, tries=2)
    if errs:
        return 0, "; ".join(errs[:2])
    n = 0
    for l in data.get("licoes", [])[:8]:
        if gadd("licao", l["text"], l.get("why", ""), l.get("tags"), source=f"projeto:{project.name}"):
            n += 1
    pa = data.get("padrao")
    if pa:
        txt = f"PADRÃO {pa['nome']}. Quando usar: {pa['quando']}. Estrutura: {pa['estrutura']}." + (f" Armadilhas: {pa['armadilhas']}" if pa.get("armadilhas") else "")
        if gadd("padrao", txt, tags=[pa["nome"]] + sorted(tokens(pa["nome"] + " " + pa["quando"]))[:5], source=f"projeto:{project.name}"):
            n += 1
    mark.write_text(json.dumps({"n": sig, "t": time.time(), "gravadas": n}))
    store.event("memoria_promovida", itens=n)
    return n, ""
