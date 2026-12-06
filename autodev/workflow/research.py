"""TAREFAS DE PESQUISA: o relatório com fontes e licença livre, conferido por código."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Tuple

from autodev.core import assets
from autodev.engines import agent
from autodev.knowledge.context import build_pack


class Research:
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
