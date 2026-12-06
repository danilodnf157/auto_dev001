"""APRENDER COM OS PRÓPRIOS ERROS — barato (por código, zero token de modelo) e MEDIDO (a dica prova que ajudou, ou é aposentada).

Princípios (nascidos dos números reais do gamecraft: 21% dos tokens foram em tarefas que falharam antes; 15 turnos morreram por modelo
inválido e viraram triagem cara + "lição" falsa; a mesma classe de falha — pesquisa sem arquivos — se repetiu em 3 tarefas):
  1. FALHA DE AMBIENTE NÃO É FALHA DA TAREFA: cota/modelo/rede nunca geram triagem, lição nem 'failed' (a tarefa volta à fila, no máximo
     MAX_INFRA_RETRIES vezes). Antes, isso gastava o modelo forte e envenenava a memória.
  2. CLASSE DE FALHA, não texto livre: cada falha real é classificada (diagnose) e contada por classe no livro `learning.jsonl`.
  3. GUARDA PREVENTIVA CURTA: se uma classe se repete (a própria tarefa já falhou nela, ou 2+ tarefas do projeto), a próxima tarefa daquela
     classe recebe UMA dica concreta de ~60 tokens (tabela escrita à mão abaixo), no lugar de mais prosa de lição no contexto.
  4. MEDIDA: o livro registra se a tarefa que recebeu a guarda passou em até 2 tentativas. Guarda usada 3+ vezes que ajudou menos de 1/3
     é APOSENTADA (para de gastar contexto) e a classe aparece como 'dica não resolve: precisa de outra abordagem' na tela e no handoff."""
from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional, Set, Tuple

from autodev.knowledge import diagnose

MAX_INFRA_RETRIES = 3
RECURRENT_TASKS = 2          # classe que falhou em 2+ tarefas distintas conta como recorrente no projeto
HELP_MAX_ATTEMPT = 2         # "ajudou" = a tarefa guardada passou em até 2 tentativas
GUARD_MIN_USES = 3
GUARD_MIN_RATE = 1 / 3

# classe (diagnose.categoria) -> (tipos de tarefa em que vale, dica concreta). Escrito à mão: curto, acionável, sem prosa.
GUARDS: Dict[str, Tuple[Tuple[str, ...], str]] = {
    "pesquisa": (("research",),
                 "Baixe UM arquivo primeiro e confirme com `ls -l` que ele existe e tem tamanho; só então escreva o relatório (fontes e licença registradas "
                 "ao lado). Se não conseguir baixar (rede/bloqueio/licença), escreva no relatório a URL tentada e o erro REAL em vez de afirmar sucesso."),
    "stub": (("build",), "Nada de TODO/placeholder/valor fixo para satisfazer o teste: implemente a lógica de verdade. Se faltar algo, responda `PRECISA:`."),
    "laco": (("build", "research"), "Se um comando repete a mesma saída, MUDE de abordagem (leia o erro inteiro, abra o arquivo certo); não repita."),
    "teste_invalido": (("build",), "Valores esperados concretos, escritos à mão a partir do spec; o teste TEM que falhar sem a implementação (asserts reais sobre o contrato)."),
    "teste_falha": (("build",), "Rode primeiro só o teste da tarefa e leia a falha INTEIRA antes de editar; corrija a causa no código, nunca o teste."),
    "testes_removidos": (("build",), "NÃO apague nem enfraqueça testes; o total de testes não pode diminuir."),
}
TITLES = {r[1]: r[2] for r in diagnose.RULES}


def ledger_file(store):
    return store.dir / "learning.jsonl"


def record(store, k: str, **f: Any) -> None:
    try:
        with ledger_file(store).open("a") as fh:
            fh.write(json.dumps({"t": round(time.time(), 1), "k": k, **f}, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _read(store) -> List[Dict[str, Any]]:
    out = []
    try:
        for ln in ledger_file(store).read_text().splitlines():
            try:
                out.append(json.loads(ln))
            except ValueError:
                pass
    except OSError:
        pass
    return out


def backfill(store) -> int:
    """Projeto que já tinha histórico (ex.: 100+ tarefas) começa sabendo: lê as falhas reais de events.jsonl UMA vez (livro ausente)."""
    if ledger_file(store).exists() or not store.events_file.exists():
        return 0
    n = 0
    for ln in store.events_file.read_text(errors="ignore").splitlines():
        if '"task_failed"' not in ln:
            continue
        try:
            e = json.loads(ln)
        except ValueError:
            continue
        cls = classify(e.get("reason") or "")
        record(store, "infra" if cls.startswith("infra_") else "fail", task=e.get("task"), cls=cls)
        n += 1
    if not n:
        record(store, "init")                 # marca como feito (livro existe) mesmo sem histórico
    return n


def classify(reason: str) -> str:
    return diagnose.diagnose({"error": reason or ""})["categoria"]


def is_infra(reason: str) -> bool:
    return classify(reason).startswith("infra_")


def stats(store) -> Dict[str, Any]:
    """Por classe: tarefas distintas que falharam, falhas, e a medida da guarda (usos / ajudou)."""
    ev = _read(store)
    tasks: Dict[str, Set[str]] = {}
    fails: Dict[str, int] = {}
    uses: Dict[str, int] = {}
    helped: Dict[str, int] = {}
    pending: Dict[str, Set[str]] = {}
    infra = 0
    for e in ev:
        k, c, tid = e.get("k"), e.get("cls"), e.get("task")
        if k == "fail" and c:
            tasks.setdefault(c, set()).add(tid)
            fails[c] = fails.get(c, 0) + 1
        elif k == "guard" and c:
            pending.setdefault(tid, set()).add(c)
        elif k == "outcome":
            for c2 in pending.pop(tid, set()):
                uses[c2] = uses.get(c2, 0) + 1
                if e.get("ok") and int(e.get("attempts") or 99) <= HELP_MAX_ATTEMPT:
                    helped[c2] = helped.get(c2, 0) + 1
        elif k == "infra":
            infra += 1
    classes = {}
    for c in set(tasks) | set(uses):
        u, h = uses.get(c, 0), helped.get(c, 0)
        classes[c] = {"tarefas": len(tasks.get(c, ())), "falhas": fails.get(c, 0), "guarda_usos": u, "guarda_ajudou": h,
                      "ineficaz": u >= GUARD_MIN_USES and h / u < GUARD_MIN_RATE, "tem_guarda": c in GUARDS}
    return {"classes": classes, "infra_poupadas": infra}


GUARD_PHASES = {"pesquisa": ("researcher",), "stub": ("builder", "repairer"), "laco": ("builder", "repairer", "researcher", "tester"),
                "teste_invalido": ("tester",), "teste_falha": ("builder", "repairer"), "testes_removidos": ("builder", "repairer")}


def guard_classes(store, task: Dict[str, Any]) -> List[str]:
    """Classes cuja guarda vale para ESTA tarefa agora (vazio = nada a injetar, custo zero de contexto)."""
    st = stats(store)["classes"]
    mine = {e.get("cls") for e in _read(store) if e.get("k") == "fail" and e.get("task") == task.get("id")}
    out = []
    for c, (kinds, _) in GUARDS.items():
        s = st.get(c)
        if not s or s["ineficaz"] or task.get("kind", "build") not in kinds:
            continue
        if c in mine or s["tarefas"] >= RECURRENT_TASKS:
            out.append(c)
    return out


def hint(classes: List[str], phase: str) -> str:
    """Texto curto (uma linha por classe) só para a fase em que a dica serve."""
    lines = [f"- {GUARDS[c][1]}" for c in classes if c in GUARDS and phase in GUARD_PHASES.get(c, ())]
    return ("## Cuidado: este tipo de erro já se repetiu neste projeto\n" + "\n".join(lines))[:700] if lines else ""


def summary(store) -> List[Dict[str, Any]]:
    """Para a tela/handoff: o que o AutoDev aprendeu e se a dica está funcionando."""
    s = stats(store)
    out = []
    for c, v in sorted(s["classes"].items(), key=lambda kv: -kv[1]["falhas"]):
        if c.startswith("infra_"):
            continue
        if v["ineficaz"]:
            estado = "a dica não resolve: aposentada; precisa de outra abordagem"
        elif v["guarda_usos"]:
            estado = f"guarda usada {v['guarda_usos']}x, ajudou {v['guarda_ajudou']}x"
        elif v["tarefas"] >= RECURRENT_TASKS and v["tem_guarda"]:
            estado = "recorrente: a guarda entra na próxima tarefa dessa classe"
        else:
            estado = "observando"
        out.append({"classe": c, "titulo": TITLES.get(c, "Falha sem classe conhecida"), "tarefas": v["tarefas"], "falhas": v["falhas"], "estado": estado, "ineficaz": v["ineficaz"]})
    if s["infra_poupadas"]:
        out.append({"classe": "infra", "titulo": "Falhas de ambiente (modelo/cota/rede) que NÃO viraram triagem nem lição", "tarefas": 0, "falhas": s["infra_poupadas"],
                    "estado": "não viram triagem (modelo forte) nem lição: a tarefa volta para a fila", "ineficaz": False})
    return out
