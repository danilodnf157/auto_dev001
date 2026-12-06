#!/usr/bin/env bash
# AutoDev — lançador para Linux (e para o WSL do Windows). Confere o que falta, avisa em português e abre o painel.
#   ./Iniciar-AutoDev.sh              abre o painel no navegador
#   ./Iniciar-AutoDev.sh --sem-navegador   só sobe o servidor e imprime o endereço
# Log: ~/.autodev/app.log
set -u
SELF="$(readlink -f "${BASH_SOURCE[0]}")"
DIR="$(dirname "$SELF")"
if   [ -f "$DIR/autodev/cli.py" ];    then HERE="$DIR"            # pacote baixado (lançador na raiz)
elif [ -f "$DIR/../autodev/cli.py" ]; then HERE="$(cd "$DIR/.." && pwd)"   # repositório (lançador em launchers/)
else echo "Não achei a pasta 'autodev' ao lado deste script. Extraia o pacote inteiro e rode de dentro dele."; exit 1; fi

NAVEGADOR=1; [ "${1:-}" = "--sem-navegador" ] && NAVEGADOR=0
STATE="$HOME/.autodev"; LOG="$STATE/app.log"; mkdir -p "$STATE"

falta() { echo; echo "FALTA: $1"; echo "  $2"; echo; exit 1; }
command -v python3 >/dev/null || falta "Python 3.10 ou mais novo" "Debian/Ubuntu: sudo apt install python3 python3-venv   |   Fedora: sudo dnf install python3   |   Arch: sudo pacman -S python"
python3 - <<'PY' || falta "Python 3.10 ou mais novo (este é mais velho)" "Instale uma versão nova do python3 e rode de novo."
import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)
PY
command -v git >/dev/null || falta "git" "Debian/Ubuntu: sudo apt install git   |   Fedora: sudo dnf install git   |   Arch: sudo pacman -S git"
command -v node >/dev/null || echo "Aviso: Node.js não encontrado. Só é preciso para projetos que usam node (como o gamecraft). Instale em https://nodejs.org (18 ou mais novo)."

export PYTHONPATH="$HERE${PYTHONPATH:+:$PYTHONPATH}"
cd "$HERE" || exit 1
echo "=== $(date '+%F %T') abrindo ($HERE) ===" >> "$LOG"

EM_WSL=0; grep -qi microsoft /proc/version 2>/dev/null && EM_WSL=1
ARGS=(); { [ "$NAVEGADOR" = 0 ] || [ "$EM_WSL" = 1 ]; } && ARGS+=(--no-browser)   # no WSL quem abre o navegador é o Windows (abaixo)
python3 -m autodev.cli app "${ARGS[@]}" >> "$LOG" 2>&1 &
PID=$!

PORT=""
for _ in $(seq 1 60); do                                   # até 30 s
  sleep 0.5
  if ! kill -0 "$PID" 2>/dev/null; then
    wait "$PID"; rc=$?
    [ "$rc" -eq 0 ] && { echo "O AutoDev já estava aberto."; exit 0; }
    break
  fi
  PORT=$(python3 -c "import json;print(json.load(open('$STATE/app.json'))['port'])" 2>/dev/null)
  [ -n "$PORT" ] && curl -s -m 1 "http://127.0.0.1:$PORT/api/ping" 2>/dev/null | grep -q autodev && break
  PORT=""
done
if [ -z "$PORT" ]; then
  echo "O AutoDev não conseguiu abrir. Últimas linhas do log ($LOG):"; echo; tail -n 15 "$LOG"; exit 1
fi
URL="http://127.0.0.1:$PORT/"
echo "AutoDev no ar: $URL"
echo "(deixe esta janela aberta; Ctrl+C fecha o painel)"
if [ "$EM_WSL" = 1 ] && [ "$NAVEGADOR" = 1 ]; then cmd.exe /c start "" "$URL" >/dev/null 2>&1 || true; fi
trap 'kill "$PID" 2>/dev/null; exit 0' INT TERM
wait "$PID"
