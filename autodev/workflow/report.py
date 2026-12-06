"""Relatório de diagnóstico: o que o sistema FEZ de verdade (eventos + transcrições), para o mantenedor corrigir o sistema."""
from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List

from autodev.core.store import Store


def _meta(path: Path) -> Dict[str, Any]:
    txt = path.read_text(errors="ignore")
    g = lambda k: (re.search(rf"- {k}: (.*)", txt) or [None, ""])[1].strip()
    resp = txt.split("## Resposta do agente\n", 1)[-1].split("\n## Prompt enviado", 1)[0].strip()
    changes = txt.split("## Mudanças deixadas no worktree\n```\n", 1)[-1].split("\n```", 1)[0].strip()
    return {"ok": g("ok"), "seconds": float(g("segundos") or 0), "tokens": int(g("tokens") or 0), "erro": g("erro"),
            "resposta": resp, "mudancas": changes, "arquivo": path.name}


def build(store: Store) -> str:
    tasks = store.tasks()
    ev = store.tail_events(100000)
    out: List[str] = [f"# Relatório AutoDev · {store.project}", ""]
    agg: Dict[str, Dict[str, float]] = defaultdict(lambda: {"turnos": 0, "seg": 0.0, "tokens": 0, "falhas": 0})
    for t in ev:
        if t["kind"] == "agent_turn":
            a = agg[f"{t.get('phase')}/{t.get('model')}"]
            a["turnos"] += 1; a["seg"] += float(t.get("seconds") or 0); a["tokens"] += int(t.get("tokens") or 0)
            a["falhas"] += 0 if t.get("ok") else 1
    out += ["## Custo por fase/modelo", "| fase/modelo | turnos | segundos | tokens | falhas do agente |", "|---|---|---|---|---|"]
    for k, a in sorted(agg.items()):
        out.append(f"| {k} | {a['turnos']:.0f} | {a['seg']:.0f} | {a['tokens']:.0f} | {a['falhas']:.0f} |")
    out += ["", "## Tarefas"]
    for t in tasks:
        out.append(f"\n### {t['id']} [{t['status']}] {t['title']}  (tipo {t.get('kind', 'build')}, tentativas {t.get('attempts')}, replans {t.get('replans', 0)}, origem {t.get('origin', '?')})")
        if t.get("error"):
            out.append(f"**Erro final:** {t['error'][:600]}")
        for e in ev:
            if e.get("task") == t["id"] and e["kind"] not in ("agent_turn",):
                rest = {k: v for k, v in e.items() if k not in ("ts", "kind", "task")}
                out.append(f"- `{e['ts'][11:]}` {e['kind']} {json.dumps(rest, ensure_ascii=False)[:230]}")
        d = store.dir / "transcripts" / t["id"]
        for f in sorted(d.glob("*.md")) if d.exists() else []:
            m = _meta(f)
            out.append(f"- **turno `{m['arquivo']}`** ok={m['ok']} {m['seconds']:.0f}s {m['tokens']} tokens" + (f" ERRO: {m['erro']}" if m["erro"] != "-" else ""))
            if m["mudancas"]:
                out.append("  - mudanças: " + m["mudancas"].replace("\n", " | ")[:300])
            out.append("  - resposta: " + m["resposta"].replace("\n", " ")[:350])
    plan = store.dir / "transcripts" / "_plano"
    if plan.exists():
        out += ["", "## Turnos de planejamento/triagem/avaliação"]
        for f in sorted(plan.glob("*.md")):
            m = _meta(f)
            out.append(f"- `{m['arquivo']}` ok={m['ok']} {m['seconds']:.0f}s {m['tokens']} tokens · {m['resposta'].replace(chr(10), ' ')[:300]}")
    les = store.lessons(30)
    if les:
        out += ["", "## Lições registradas", les]
    out += ["", f"_Transcrições completas (prompt + resposta de cada turno): {store.dir / 'transcripts'}_"]
    return "\n".join(out)


def write(store: Store) -> Path:
    f = store.dir / "REPORT.md"
    f.write_text(build(store))
    return f
