"""Constantes e a exceção que o laço e seus mixins (`git_ops`, `builder`, `research`, `goal`) compartilham."""
import re

# `placeholder` como ATRIBUTO/propriedade de UI (<input placeholder="…">, el.placeholder = …, ::placeholder, {placeholder:}) é código legítimo, não stub
PLACEHOLDER = re.compile(r"(?i)\b(TODO|FIXME|NotImplemented(?:Error)?|not implemented|stub|lorem ipsum)\b|(?<![:.\[\"'\w-])placeholder\b(?!\s*[=:\]\"'-])")
GIT_ID = ["-c", "user.name=AutoDev", "-c", "user.email=autodev@local"]


class BudgetExceeded(Exception):
    pass
