"""Confere por CÓDIGO o teste que o tester escreveu: vermelho válido (não é erro de sintaxe nem import inventado) e não frágil."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, Optional

from autodev.core import editing, verify

MISSING_EXPORT = re.compile(r"The requested module '([^']+)' does not provide an export named '([^']+)'")
IMPORT_TEXT = r"""(?:/[^\n]*?import(?:\\s[*+]?|\s)*\\\{|["'`]import\s*\{)"""          # um `import {` escrito dentro de regex ou texto
FILE_VAR = re.compile(r"""(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:await\s+)?(?:fs\.(?:promises\.)?)?(?:readFileSync|readFile|read)\s*\(""")
BRITTLE = (
    (re.compile(r"""(?:exec|execSync|execFile|execFileSync|spawn|spawnSync)\s*\(\s*["'`]git\b"""),
     "usa git dentro do teste (o resultado muda a cada commit)"),
    (re.compile(r"""(?:exec|execSync|execFile|execFileSync|spawn|spawnSync)\s*\([^;]{0,120}?(?:["'`]--test["'`]|node\s+--test|bin/test\.cjs)"""),
     "roda outro runner de testes dentro do teste (trava e devolve saída vazia)"),
    (re.compile(r"""\.split\(\s*["'`/](?:\\r\??)?\\n["'`/]\s*\)\s*\.length\s*(?:<=?|[=!]==?)"""),
     "limita o número de linhas de um arquivo"),
)


def brittle(src: str) -> Optional[str]:
    """Motivo, se o teste usa um padrão que quebra com mudança alheia. Só padrões inequívocos: na dúvida, passa."""
    code = "\n".join(ln for ln in src.splitlines() if not ln.lstrip().startswith(("//", "#", "*")))
    for rx, why in BRITTLE:
        if rx.search(code):
            return why
    for var in set(FILE_VAR.findall(code)):               # só quando o texto conferido é um ARQUIVO lido (saída de transformador é legítima)
        v = re.escape(var)
        if re.search(rf"""(?:(?<![\w$.]){v}\.(?:includes|indexOf|match)\s*\(\s*|assert\.(?:match|ok)\s*\(\s*{v}\s*,\s*|\.test\s*\(\s*{v}\b[^\n]*?){IMPORT_TEXT}""", code):
            return ("exige a linha de import escrita no código-fonte (qualquer import novo de outra tarefa quebra o teste); "
                    "importe o módulo e teste o comportamento")
    return None


def red_problem(output: str, tfile: Path, pdir: Path, task: Dict[str, Any]) -> Optional[str]:
    """O teste falhou, como devia. Falhou pelo motivo certo? None = vermelho válido."""
    broken = editing.syntax_error(tfile)
    if broken:
        return f"o arquivo de teste tem erro de sintaxe:\n{broken}"
    m = MISSING_EXPORT.search(output)
    if m:
        module, name = m.group(1), m.group(2)
        target = Path(module.split("?")[0]).name
        promised = " ".join([str(task.get("contract", "")), str(task.get("goal", "")), *map(str, task.get("spec", []))])
        if target not in {Path(f).name for f in task.get("files", [])} and not re.search(rf"(?<![\w$]){re.escape(name)}(?![\w$])", promised):
            return (f"o teste importa `{name}` de `{module}`, que não exporta isso, e a tarefa não vai criá-lo (não está no contrato nem nos "
                    f"arquivos previstos). Importe só os nomes do contrato.")
        return None
    if not tfile.suffix.lower() in (".js", ".mjs", ".cjs", ".py") and re.search(r"SyntaxError|IndentationError", output):
        return f"o arquivo de teste tem erro de sintaxe:\n{verify.trim_failure(output, 1200)}"      # sem conferidor para esta linguagem
    return None
