"""Edição de arquivo para modelo fraco: a troca tolera diferença de espaço/indentação (como o Codex e o Aider), o erro mostra o
trecho mais parecido com o número da linha, e a sintaxe é conferida na hora (como o SWE-agent)."""
from __future__ import annotations

import difflib
import shutil
import subprocess
from pathlib import Path
from typing import List, Optional, Tuple


class EditError(Exception):
    pass


UNICODE = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-", " ": " "})
LEVELS = (lambda s: s.rstrip(), lambda s: s.strip(), lambda s: " ".join(s.translate(UNICODE).split()))


def _indent(s: str) -> str:
    return s[:len(s) - len(s.lstrip())]


def _first(lines: List[str]) -> str:
    return next((x for x in lines if x.strip()), "")


def _reindent(new: List[str], old: List[str], found: List[str]) -> List[str]:
    """O modelo errou a indentação: o texto novo é deslocado o mesmo tanto que o antigo estava deslocado."""
    have, want = _indent(_first(old)), _indent(_first(found))
    if have == want:
        return new
    out = []
    for ln in new:
        if not ln.strip():
            out.append(ln)
        elif ln.startswith(have):
            out.append(want + ln[len(have):])
        else:
            out.append(want + ln.lstrip())
    return out


def _closest(lines: List[str], old: List[str]) -> str:
    """O pedaço do arquivo mais parecido com o que o modelo tentou trocar, numerado."""
    n = max(1, len(old))
    index: dict = {}
    for i, ln in enumerate(lines):
        index.setdefault(ln.strip(), []).append(i)
    starts = {i - k for k, ln in enumerate(old) if len(ln.strip()) >= 6 for i in index.get(ln.strip(), [])[:20]}
    if not starts:
        longest = max(old, key=lambda x: len(x.strip()), default="").strip()
        for c in difflib.get_close_matches(longest, list(index), n=3, cutoff=0.5):
            k = next(k for k, ln in enumerate(old) if ln.strip() == longest)
            starts |= {i - k for i in index[c][:3]}
    if not starts:
        return ""
    target = "\n".join(x.strip() for x in old)
    best = max(sorted(starts)[:60], key=lambda s: difflib.SequenceMatcher(None, target, "\n".join(x.strip() for x in lines[max(0, s):s + n]), autojunk=False).ratio())
    a = max(0, best)
    b = min(len(lines), a + min(n + 1, 40))
    return f"\nTrecho mais parecido no arquivo (a partir da linha {a + 1}), copie o `old` daqui, sem acrescentar nada:\n" + "\n".join(lines[a:b])


def apply_edit(text: str, old: str, new: str) -> Tuple[str, str]:
    """(texto novo, observação). Troca EXATA primeiro; se não houver, compara linha a linha ignorando espaços. Só aplica se for ÚNICO."""
    if not old:
        raise EditError("'old' está vazio")
    n = text.count(old)
    if n == 1:
        return text.replace(old, new, 1), ""
    if n > 1:
        at, i = [], text.find(old)
        while i >= 0 and len(at) < 10:
            at.append(text.count("\n", 0, i) + 1)
            i = text.find(old, i + len(old))
        raise EditError(f"'old' aparece {n} vezes (linhas {', '.join(map(str, at))}); precisa aparecer 1 vez: inclua linhas vizinhas no 'old'")
    crlf = "\r\n" in text
    lines = text.replace("\r\n", "\n").split("\n")
    olds, news = old.replace("\r\n", "\n").split("\n"), new.replace("\r\n", "\n").split("\n")
    if len(olds) > 1 and olds[-1] == "":
        olds = olds[:-1]
        if news and news[-1] == "":
            news = news[:-1]
    for norm in LEVELS:
        want = [norm(x) for x in olds]
        if not any(want):
            break
        have = [norm(x) for x in lines]
        hits = [i for i in range(len(have) - len(want) + 1) if have[i:i + len(want)] == want]
        if len(hits) > 1:
            raise EditError(f"'old' aparece {len(hits)} vezes ignorando espaços (linhas {', '.join(str(i + 1) for i in hits[:10])}); inclua linhas vizinhas")
        if hits:
            i = hits[0]
            lines[i:i + len(want)] = _reindent(news, olds, lines[i:i + len(want)])
            out = "\n".join(lines)
            return (out.replace("\n", "\r\n") if crlf else out), f" (os espaços do 'old' não batiam; apliquei na linha {i + 1})"
    raise EditError("'old' não existe no arquivo (aparece 0 vezes)." + (_closest(lines, olds) or " Use grep/read_file para ver o texto atual."))


def syntax_error(path: Path) -> Optional[str]:
    """Erro de sintaxe do arquivo, ou None (inclusive quando não há como conferir). Só confere, nunca executa o arquivo."""
    ext = path.suffix.lower()
    try:
        if ext == ".py":
            compile(path.read_bytes(), str(path), "exec")
        elif ext == ".json" and path.name not in ("tsconfig.json", "jsconfig.json"):
            import json
            json.loads(path.read_text(encoding="utf-8-sig"))
        elif ext in (".js", ".mjs", ".cjs") and shutil.which("node"):
            r = subprocess.run(["node", "--check", str(path)], capture_output=True, text=True, timeout=30)
            if r.returncode and "SyntaxError" in r.stderr:
                keep = [x for x in r.stderr.splitlines() if x.strip() and not x.lstrip().startswith("at ") and not x.startswith("Node.js")]
                return "\n".join(keep[:6])
    except SyntaxError as e:
        return f"linha {e.lineno}: {e.msg}"
    except (OSError, subprocess.SubprocessError):
        return None
    except ValueError as e:
        return str(e)[:300]
    return None
