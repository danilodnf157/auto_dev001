"""CAIXA-PRETA: um pacote .zip com TUDO que explica o que aconteceu (estado, eventos, ao vivo, transcrições, git, ambiente).
Gerado sozinho quando algo dá errado (falha de tarefa, crash, feedback) — para o mantenedor analisar e melhorar o AutoDev."""
from __future__ import annotations

import json
import platform
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from typing import Optional

from autodev import __version__
from autodev.core.project import git, Project
from autodev.core.store import Store
from autodev.workflow import report

MAX_FILE = 5 * 1024 * 1024
KEEP = 25


def _run(cmd, cwd: Path, timeout: int = 8) -> str:
    try:
        r = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, timeout=timeout)
        return (r.stdout + r.stderr).strip()
    except Exception as e:
        return f"(falhou: {e})"


def _tail(path: Path, n: int) -> str:
    if not path.exists():
        return ""
    return "\n".join(path.read_text(errors="ignore").splitlines()[-n:])


def dir_for(p: Project) -> Path:
    d = p.repo / ".autodev" / "blackbox"
    d.mkdir(parents=True, exist_ok=True)
    return d


def bundle(p: Project, reason: str = "manual") -> Path:
    store = Store(p.state_dir, p.name)
    safe = "".join(c if c.isalnum() or c in "-_" else "-" for c in reason)[:40]
    out = dir_for(p) / f"{p.name}-{time.strftime('%Y%m%d-%H%M%S')}-{safe}.zip"
    try:
        report.write(store)
    except Exception as e:  # o relatório nunca pode impedir a caixa-preta
        (store.dir / "REPORT.md").write_text(f"(relatório falhou: {e})")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        def add_tree(base: Path, arc: str):
            for f in sorted(base.rglob("*")) if base.exists() else []:
                if f.is_file() and f.stat().st_size <= MAX_FILE and f.name != "run.lock":
                    z.write(f, f"{arc}/{f.relative_to(base)}")
        for name in ("tasks.json", "status.json", "events.jsonl", "lessons.md", "goal.txt", "HANDOFF.md", "memory.jsonl", "suggestions.jsonl", "requirements.json", "crash.log", "runner.log", "REPORT.md"):
            f = store.dir / name
            if f.exists() and f.stat().st_size <= MAX_FILE:
                z.write(f, f"estado/{name}")
        if store.live_file.exists():
            z.writestr("estado/live-ultimas-5000-linhas.jsonl", _tail(store.live_file, 5000))
        add_tree(store.dir / "transcripts", "transcricoes")
        add_tree(store.dir / "evidence", "evidencias")
        add_tree(p.repo / ".autodev" / "harness", "harness")           # feedback do próprio harness + erros da interface
        fb = p.dir / p.cfg.get("product", {}).get("feedback_dir", "feedback")
        add_tree(fb, "feedback-do-produto")
        for name in ("autodev.json", "CONTEXT.md"):
            if (p.dir / name).exists():
                z.write(p.dir / name, f"projeto/{name}")
        z.writestr("git/log.txt", _run(["git", "log", "-30", "--format=%h %ad %s", "--date=iso"], p.repo))
        z.writestr("git/status.txt", _run(["git", "status", "--short"], p.repo))
        z.writestr("git/worktrees.txt", _run(["git", "worktree", "list"], p.repo) + "\n" + _run(["git", "branch", "-a"], p.repo))
        z.writestr("ambiente.txt", "\n".join([
            f"motivo: {reason}", f"quando: {time.strftime('%Y-%m-%d %H:%M:%S')}", f"autodev: {__version__}",
            f"python: {sys.version.split()[0]}", f"so: {platform.platform()}", f"node: {_run(['node', '--version'], p.repo)}",
            f"agy: {_run(['agy', '--version'], p.repo, 5)[:120]}", f"disco livre: {shutil.disk_usage(p.repo).free // 2**20} MB",
            f"projeto: {p.dir}", f"branch: {p.branch()}",
        ]))
        c = store.counts()
        z.writestr("LEIA-PRIMEIRO.md",
                   f"# Caixa-preta · {p.name} · motivo: {reason}\n\nTarefas: {c}\n\n## Ordem de análise\n"
                   "1. `estado/REPORT.md` — visão geral: custo por modelo, linha do tempo por tarefa, erros.\n"
                   "2. `estado/crash.log` e `estado/runner.log` — exceções e a saída bruta do processo.\n"
                   "3. `estado/events.jsonl` — eventos do sistema (tudo que o código decidiu).\n"
                   "4. `estado/live-ultimas-5000-linhas.jsonl` — cada ferramenta que o agente usou, no instante em que usou.\n"
                   "5. `transcricoes/<tarefa>/` — prompt completo + resposta + mudanças de cada turno.\n"
                   "6. `harness/` — feedback escrito pelo usuário sobre o AutoDev e erros da interface.\n"
                   "7. `feedback-do-produto/` — feedback dos usuários do produto que está sendo construído.\n"
                   "8. `git/`, `ambiente.txt`, `evidencias/`.\n")
    old = sorted(dir_for(p).glob(f"{p.name}-*.zip"))[:-KEEP]
    for f in old:
        f.unlink(missing_ok=True)
    store.event("blackbox", motivo=reason, arquivo=out.name)
    return out


def auto(p: Project, reason: str) -> Optional[Path]:
    """Versão que nunca levanta exceção (usada em caminhos de falha)."""
    try:
        return bundle(p, reason)
    except Exception:
        return None
