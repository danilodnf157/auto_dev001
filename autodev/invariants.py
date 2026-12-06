"""REGRAS IMUTÁVEIS. Impostas pelo CÓDIGO (não por prompt): o sistema não aceita 'pronto' enquanto alguma falhar,
e cria sozinho a tarefa que conserta. Para acrescentar uma regra nova, acrescente uma Invariant aqui."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional

from . import verify
from .project import Project, file_cmd

TPL = Path(__file__).parent / "templates" / "feedback"
ERR_TPL = Path(__file__).parent / "templates" / "errors"
CONTRACT = "autodev_feedback_contract.test.js"
ERR_CONTRACT = "autodev_errors_contract.test.js"
ERR_TAG = re.compile(r"<script[^>]+autodev-errors\.js", re.I)


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def feedback_paths(p: Project) -> Dict[str, str]:
    prod = p.cfg.get("product", {})
    web = prod.get("web_dir", "public")
    server_dir = str(Path(prod.get("server_file", "src/server.js")).parent)
    tdir = (p.cfg.get("test_dirs") or ["tests"])[0]
    return {"widget": f"{web}/autodev-feedback.js", "handler": f"{server_dir}/autodev_feedback.mjs",
            "contract": f"{tdir}/{CONTRACT}"}


def feedback_applies(p: Project) -> bool:
    return p.cfg.get("product", {}).get("type") == "web"


def feedback_fixtures(p: Project) -> Dict[str, str]:
    """Arquivos escritos POR CÓDIGO no worktree: o modelo fraco nunca reescreve widget, handler nem o contrato."""
    pa = feedback_paths(p)
    return {pa["widget"]: (TPL / "autodev-feedback.js").read_text(),
            pa["handler"]: (TPL / "autodev_feedback.mjs").read_text(),
            pa["contract"]: (TPL / CONTRACT).read_text()}


def feedback_check(p: Project) -> List[str]:
    pa = feedback_paths(p)
    contract = p.dir / pa["contract"]
    if not contract.exists():
        return ["contrato de feedback ausente (o botão/servidor de feedback ainda não existe)"]
    if _sha(contract) != _sha(TPL / CONTRACT):
        return ["o contrato de feedback foi ALTERADO (é imutável): será restaurado"]
    if not p.cfg.get("product", {}).get("serve_cmd"):
        return ["autodev.json precisa de product.serve_cmd (como subir o servidor do produto)"]
    r = verify.run_cmd(file_cmd(p.cfg, pa["contract"]), p.dir, p.cfg["test_timeout"])
    return [] if r.ok else [f"contrato de feedback FALHA: {verify.trim_failure(r.output, 900)}"]


def feedback_task(p: Project) -> Dict:
    pa, prod = feedback_paths(p), p.cfg.get("product", {})
    web = Path(prod.get("web_dir", "public"))
    exclude = {str(Path(x)) for x in prod.get("feedback_exclude", [])}
    pages = sorted(str(f.relative_to(p.dir)) for f in (p.dir / web).rglob("*.html")
                   if "vendor" not in f.parts and str(f.relative_to(p.dir)) not in exclude)
    server = prod.get("server_file", "src/server.js")
    imp = Path(pa["handler"]).name
    return {
        "id": None, "kind": "build", "priority": 0, "origin": "invariant:feedback",
        "title": "Integrar o botão e o servidor de Feedback (regra imutável)",
        "goal": (f"REGRA IMUTÁVEL: todo produto web tem feedback. O widget `{pa['widget']}`, o handler `{pa['handler']}` e o teste de contrato "
                 f"`{pa['contract']}` JÁ FORAM COPIADOS prontos por código. NÃO os reescreva. Faça só a INTEGRAÇÃO:\n"
                 f"1) Em `{server}`: `import {{ createFeedback }} from \"./{imp}\";` crie `const feedback = createFeedback({{ dir: <pasta 'feedback' na raiz do projeto> }});` "
                 f"e, no topo do handler de requisições (antes das outras rotas), `if (await feedback(req, res)) return;` (o handler precisa ser async).\n"
                 f"2) Em TODAS estas páginas, antes de `</body>`, adicione exatamente: "
                 f"`<script src=\"/{pa['widget']}\" data-autodev-feedback></script>` (o servidor DEVE servir esse caminho como JavaScript; se ele serve estáticos em outro prefixo, ajuste o src, que precisa ser absoluto): {', '.join(pages) or '(nenhuma página encontrada)'}.\n"
                 f"3) Onde o produto tiver um estado relevante (projeto/cena/fase aberta) exponha `window.AUTODEV_STATE = () => ({{...estado em JSON...}})`, "
                 f"e se houver canvas WebGL, `window.AUTODEV_SCREENSHOT = () => {{ renderer.render(scene, camera); return canvas.toDataURL('image/jpeg', 0.6); }}`.\n"
                 f"Rode o contrato para provar: `{file_cmd(p.cfg, pa['contract'])}`."),
        "files": [server] + pages[:6], "test_file": pa["contract"], "contract": "ver goal: handler + script data-autodev-feedback em todas as páginas",
        "spec": ["POST /api/feedback grava o registro", "painel do dono lista/ver/status/apagar", "toda página HTML tem o botão"],
        "fixtures": feedback_fixtures(p), "protect": [pa["widget"], pa["handler"]], "replans": 0,
    }


# ---------- regra imutável #2: ERROS VISÍVEIS ----------
def errors_paths(p: Project) -> Dict[str, str]:
    web = p.cfg.get("product", {}).get("web_dir", "public")
    tdir = (p.cfg.get("test_dirs") or ["tests"])[0]
    return {"widget": f"{web}/autodev-errors.js", "contract": f"{tdir}/{ERR_CONTRACT}"}


def errors_exclude(p: Project) -> List[str]:
    prod = p.cfg.get("product", {})
    return [Path(x).as_posix() for x in prod.get("errors_exclude", prod.get("feedback_exclude", []))]


def errors_pages(p: Project) -> List[Path]:
    web = p.dir / p.cfg.get("product", {}).get("web_dir", "public")
    ex = set(errors_exclude(p))
    return sorted(f for f in web.rglob("*.html") if "vendor" not in f.parts and "node_modules" not in f.parts
                  and f.relative_to(p.dir).as_posix() not in ex) if web.is_dir() else []


def errors_fixtures(p: Project) -> Dict[str, str]:
    """Widget e contrato escritos POR CÓDIGO (o contrato leva o hash do widget: qualquer alteração reprova)."""
    pa = errors_paths(p)
    widget = (ERR_TPL / "autodev-errors.js").read_text()
    web = p.cfg.get("product", {}).get("web_dir", "public")
    contract = (ERR_TPL / ERR_CONTRACT).read_text()
    for k, v in (("__WEB_DIR__", json.dumps(web)), ("__EXCLUDE__", json.dumps(errors_exclude(p))),
                 ("__WIDGET__", json.dumps(pa["widget"])), ("__SHA__", json.dumps(hashlib.sha256(widget.encode()).hexdigest()))):
        contract = contract.replace(k, v)
    return {pa["widget"]: widget, pa["contract"]: contract}


def errors_check(p: Project) -> List[str]:
    pa, fx = errors_paths(p), errors_fixtures(p)
    contract = p.dir / pa["contract"]
    if not contract.exists():
        return ["o painel de erros visíveis ainda não existe (contrato ausente)"]
    if contract.read_text() != fx[pa["contract"]]:
        return ["o contrato de erros visíveis foi ALTERADO (é imutável): será restaurado"]
    w = p.dir / pa["widget"]
    if not w.exists() or w.read_text() != fx[pa["widget"]]:
        return [f"{pa['widget']} ausente ou alterado (é imutável): será restaurado"]
    sem = [f.relative_to(p.dir).as_posix() for f in errors_pages(p) if not ERR_TAG.search(f.read_text(errors="ignore"))]
    return [f"páginas sem <script src=\"…/autodev-errors.js\">: {', '.join(sem)}"] if sem else []


def errors_task(p: Project) -> Dict:
    pa = errors_paths(p)
    pages = [f.relative_to(p.dir).as_posix() for f in errors_pages(p)]
    return {
        "id": None, "kind": "build", "priority": 0, "origin": "invariant:errors",
        "title": "Integrar o painel de Erros Visíveis (regra imutável)",
        "goal": (f"REGRA IMUTÁVEL: nenhum erro some em silêncio. O widget `{pa['widget']}` e o contrato `{pa['contract']}` JÁ FORAM COPIADOS prontos "
                 f"por código. NÃO os reescreva. Faça só a INTEGRAÇÃO: em TODAS estas páginas, antes de `</body>`, adicione exatamente "
                 f"`<script src=\"/{pa['widget']}\" data-autodev-errors></script>` (use o mesmo prefixo de caminho que o script de feedback já usa; "
                 f"o servidor DEVE servir esse arquivo como JavaScript): {', '.join(pages) or '(nenhuma página encontrada)'}.\n"
                 f"Quando o produto tratar um erro por conta própria (ex.: chave de API inválida), mostre a mensagem REAL ao usuário e também chame "
                 f"`window.AutodevErrors.report(\"POST /api/x → 401: chave inválida\")`. Rode o contrato para provar: `{file_cmd(p.cfg, pa['contract'])}`."),
        "files": pages[:6] or [pa["widget"]], "test_file": pa["contract"], "contract": "ver goal: tag <script data-autodev-errors> em todas as páginas",
        "spec": ["o widget está idêntico ao do AutoDev", "toda página HTML carrega o painel de erros", "o servidor serve o widget como JavaScript"],
        "fixtures": errors_fixtures(p), "protect": [pa["widget"]], "replans": 0,
    }


def install_errors(p: Project) -> List[str]:
    """Instala por CÓDIGO (sem modelo) o painel de erros num projeto web existente. IDEMPOTENTE: só escreve o que falta ou mudou.
    Usa o mesmo prefixo de caminho que o script de feedback já usa nas páginas. Devolve os arquivos alterados."""
    if not feedback_applies(p):
        return []
    pa, changed = errors_paths(p), []
    for rel, content in errors_fixtures(p).items():
        f = p.dir / rel
        if not f.exists() or f.read_text() != content:
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(content); changed.append(rel)
    for page in errors_pages(p):
        txt = page.read_text(errors="ignore")
        if ERR_TAG.search(txt):
            continue
        m = re.search(r"""src=["']([^"']*?)autodev-feedback\.js["']""", txt)
        src = f"{m.group(1)}autodev-errors.js" if m else f"/{pa['widget']}"
        tag = f'<script src="{src}" data-autodev-errors></script>'
        new = re.sub(r"</body>", lambda _m: f"  {tag}\n</body>", txt, count=1, flags=re.I) if re.search(r"</body>", txt, re.I) else txt + f"\n{tag}\n"
        page.write_text(new); changed.append(page.relative_to(p.dir).as_posix())
    return changed


@dataclass
class Invariant:
    id: str
    text: str
    applies: Callable[[Project], bool]
    check: Callable[[Project], List[str]]
    task: Callable[[Project], Dict]


INVARIANTS: List[Invariant] = [
    Invariant("feedback",
              "Todo produto web tem o botão de Feedback sempre visível em todas as páginas e um servidor que guarda o feedback "
              "(com estado do projeto anexado), no padrão do archi2 (motor-217). Prova: o teste de contrato sobe o servidor e passa.",
              feedback_applies, feedback_check, feedback_task),
    Invariant("errors",
              "Nenhum erro some em silêncio: toda página HTML do produto web carrega o painel de ERROS VISÍVEIS (`autodev-errors.js`, "
              "idêntico ao do AutoDev, nunca editável), que mostra num painel vermelho fixo o erro real de JS, de rede e de API "
              "(ex.: 'POST /api/generate → 401: chave inválida'). Produto que trata um erro mostra a mensagem real e chama window.AutodevErrors.report.",
              feedback_applies, errors_check, errors_task),
]


def rules_text(p: Project) -> str:
    rs = [i for i in INVARIANTS if i.applies(p)]
    return "\n".join(f"- [{i.id}] {i.text}" for i in rs) or "(nenhuma regra imutável aplicável a este projeto)"


def violations(p: Project) -> Dict[str, List[str]]:
    return {i.id: errs for i in INVARIANTS if i.applies(p) and (errs := i.check(p))}


def _ignore_feedback_dir(p: Project) -> None:
    """Feedbacks são dados de usuário (podem ter estado do projeto): nunca vão para o git."""
    rel = (p.rel / p.cfg.get("product", {}).get("feedback_dir", "feedback")).as_posix().lstrip("./") + "/"
    gi = p.repo / ".gitignore"
    cur = gi.read_text() if gi.exists() else ""
    if rel not in cur.split():
        gi.write_text(cur + ("" if cur.endswith("\n") or not cur else "\n") + rel + "\n")


def ensure(p: Project, store) -> List[str]:
    """Cria (uma vez) a tarefa que conserta cada regra violada. Devolve os ids criados."""
    if p.cfg.get("product"):
        _ignore_feedback_dir(p)
    created = []
    for inv in INVARIANTS:
        if not inv.applies(p):
            continue
        errs = inv.check(p)
        if not errs:
            continue
        live = [t for t in store.tasks() if t.get("origin") == f"invariant:{inv.id}" and t["status"] in ("pending", "running", "failed")]
        if live:
            continue
        spec = inv.task(p)
        spec["id"] = store.next_id()
        store.add(spec)
        store.event("invariant_violated", regra=inv.id, motivo=errs[0][:200], tarefa=spec["id"])
        created.append(spec["id"])
    return created
