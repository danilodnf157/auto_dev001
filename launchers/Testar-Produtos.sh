#!/usr/bin/env bash
# Sobe o PRODUTO de cada projeto do AutoDev (gamecraft, markting, entregadores... e os que vierem) e imprime o endereço.
#   ./Testar-Produtos.sh             todos os que têm produto
#   ./Testar-Produtos.sh gamecraft   só esse
#   ./Testar-Produtos.sh --list      só lista quem tem o que abrir
# Ctrl+C desliga tudo.
SELF="$(readlink -f "${BASH_SOURCE[0]}")"; DIR="$(dirname "$SELF")"
if   [ -f "$DIR/autodev/cli.py" ];    then HERE="$DIR"
elif [ -f "$DIR/../autodev/cli.py" ]; then HERE="$(cd "$DIR/.." && pwd)"
else echo "Não achei a pasta 'autodev' ao lado deste script."; exit 1; fi
command -v python3 >/dev/null || { echo "FALTA o python3 (3.10 ou mais novo)."; exit 1; }
export PYTHONPATH="$HERE${PYTHONPATH:+:$PYTHONPATH}"
cd "$HERE" || exit 1
EM_WSL=0; grep -qi microsoft /proc/version 2>/dev/null && EM_WSL=1
EXTRA=(); [ "$EM_WSL" = 1 ] && EXTRA+=(--no-browser)
exec python3 -m autodev.cli play "${EXTRA[@]}" "$@"
