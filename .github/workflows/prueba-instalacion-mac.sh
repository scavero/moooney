# Pasos 2, 3 y 4 del README en la Terminal de Mac (zsh), sin git, Python ni uv. La máquina es de usar y tirar.
set -euo pipefail
ordenes=$RUNNER_TEMP/ordenes
logs=$RUNNER_TEMP/logs
apartado=$RUNNER_TEMP/apartado
falso=$HOME/.sin-git
marca=$falso/llamadas
mkdir -p "$logs" "$apartado" "$falso"
cd "$HOME"  # una terminal nueva se abre aquí, no dentro del repositorio

titulo() { printf '\n===== %s =====\n' "$1"; }
ahora() { perl -MTime::HiRes=time -e 'printf "%.1f", time'; }
resta() { awk -v a="$1" -v b="$2" 'BEGIN { printf "%.1f", a - b }'; }
# Lo que abre Terminal: un zsh de entrada e interactivo, con el entorno vacío salvo lo de la sesión.
terminal() { env -i HOME="$HOME" USER="$USER" LOGNAME="$USER" TERM=xterm-256color SHELL=/bin/zsh /bin/zsh -ilc "$1" < /dev/null; }

titulo 'INVENTARIO (la máquina tal como llega)'
sw_vers
uname -m
sysctl -n machdep.cpu.brand_string
for n in git python python3 uv uvx curl brew; do
  echo "$n: $(which -a "$n" 2>/dev/null | tr '\n' ' ')"
done
echo "versión de /usr/bin/python3: $(/usr/bin/python3 --version 2>&1)"
echo "Python en la caché de herramientas: $(ls "${RUNNER_TOOL_CACHE:-/nada}/Python" 2>/dev/null | tr '\n' ' ')"
echo '--- /etc/paths'; cat /etc/paths
echo '--- /etc/paths.d'; grep -r . /etc/paths.d || true
echo "--- ficheros de arranque en HOME: $(cd "$HOME" && ls -d .zshenv .zprofile .zshrc .zlogin .profile 2>/dev/null | tr '\n' ' ')"

titulo 'QUITAR git, Python y uv'
# Un Mac recién estrenado no tiene ficheros de arranque en HOME ni nada añadido a /etc/paths.
for f in .zshenv .zprofile .zshrc .zlogin .profile; do
  [ -e "$HOME/$f" ] && mv "$HOME/$f" "$apartado/" && echo "apartado ~/$f"
done
sudo mv /etc/paths.d "$apartado/paths.d" && sudo mkdir /etc/paths.d && echo 'apartado /etc/paths.d'
for f in /usr/local/bin/{git,git-*,python*,pip*,uv,uvx}; do
  [ -e "$f" ] || [ -L "$f" ] || continue
  sudo mv "$f" "$apartado/" && echo "apartado $f"
done
for n in git python python3; do
  printf '#!/bin/sh\necho "%s $*" >> "%s"\necho "%s no está instalado" >&2\nexit 127\n' "$n" "$marca" "$n" > "$falso/$n"
  chmod +x "$falso/$n"
done
printf '%s\n' "$falso" /usr/local/bin /System/Cryptexes/App/usr/bin /usr/bin /bin /usr/sbin /sbin | sudo tee /etc/paths >/dev/null

# Los falsos son los que salen al escribir «git», «python» y «python3»: se prueba cada uno una vez y se borra la marca.
for n in git python python3; do
  [ "$(terminal "command -v $n" | tail -1)" = "$falso/$n" ] || { echo "$n no está tapado"; exit 1; }
  terminal "$n --version" && { echo "el $n falso no falla"; exit 1; }
  [ -s "$marca" ] || { echo "el $n falso no deja marca"; exit 1; }
  echo "$n: sale el falso, falla y deja la marca «$(cat "$marca")»"
  rm "$marca"
done

titulo 'PASO 2, en zsh'
paso2=$(cat "$ordenes/paso2-mac")
inicio=$(ahora)
terminal "$paso2
command -v uvx >/dev/null && echo 'SIN CERRAR: uvx se encuentra' || echo 'SIN CERRAR: uvx no se encuentra'" 2>&1 | tee "$logs/paso2"
t_instalar=$(resta "$(ahora)" "$inicio")

titulo 'PASO 3, terminal nueva: el PATH sale de /etc/zprofile (path_helper) y de los ficheros de zsh en HOME'
for f in /etc/zprofile "$HOME/.zshenv" "$HOME/.zprofile" "$HOME/.zshrc"; do
  [ -e "$f" ] && { echo "--- $f"; cat "$f"; }
done
terminal 'echo "PATH=$PATH"; for n in git python python3 uv uvx; do echo "$n: $(command -v $n || echo no está)"; done'
terminal 'command -v uvx' >/dev/null || { echo 'uvx no se encuentra en una terminal nueva'; exit 1; }

set -m
pid=
parar() { [ -n "$pid" ] || return 0; kill -INT -- "-$pid" 2>/dev/null || true; sleep 3; kill -KILL -- "-$pid" 2>/dev/null || true; pid=; }
trap parar EXIT
arrancar() {  # deja los segundos en $segundos
  local inicio en es web
  inicio=$(ahora)
  terminal "$(cat "$ordenes/paso4")" > "$logs/$1" 2>&1 &
  pid=$!
  until en=$(curl -fsS --max-time 10 -H 'Accept-Language: en' http://127.0.0.1:8765 2>/dev/null); do
    kill -0 "$pid" 2>/dev/null || { cat "$logs/$1"; echo "$1: la orden ha terminado sin servir nada"; exit 1; }
    [ "$(resta "$(ahora)" "$inicio" | cut -d. -f1)" -lt 600 ] || { cat "$logs/$1"; echo "$1: sin respuesta en 10 minutos"; exit 1; }
    sleep 0.5
  done
  segundos=$(resta "$(ahora)" "$inicio")
  es=$(curl -fsS --max-time 30 -H 'Accept-Language: es' http://127.0.0.1:8765)
  grep -q 'Start with a bank statement' <<< "$en" || { echo "$1: la página en inglés no es la esperada"; exit 1; }
  grep -q 'Empieza con un extracto' <<< "$es" || { echo "$1: la página en castellano no es la esperada"; exit 1; }
  echo "la página responde en $segundos s, en inglés y en castellano"
  web=$(lsof -nP -iTCP:8765 -sTCP:LISTEN -t | head -1)
  echo "atiende: $(ps -o command= -p "$web")"
  lsof -p "$web" 2>/dev/null | awk '$4 == "txt" { print "  binario: " $NF; exit }'
  parar
  cat "$logs/$1"
  ! lsof -nP -iTCP:8765 -sTCP:LISTEN -t >/dev/null || { echo 'el puerto sigue ocupado'; exit 1; }
}

titulo 'PASO 4'
arrancar paso4; t1=$segundos
titulo 'PASO 4 otra vez (volver otro día)'
arrancar paso4-otra-vez; t2=$segundos

titulo 'git, Python y tamaños'
if [ -e "$marca" ]; then echo 'ALGUIEN LLAMÓ A git o a python:'; cat "$marca"; exit 1; fi
echo 'nadie llamó a git, python ni python3'
rm "$falso/python" "$falso/python3"  # lo de abajo solo informa y sí mira los Python del sistema
terminal 'uv python find; uv python list --only-installed'
mb() { du -sm "$@" 2>/dev/null | awk '{ s += $1 } END { print s + 0 }'; }
mb_uv=$(mb "$HOME/.local/bin/uv" "$HOME/.local/bin/uvx")
mb_python=$(mb "$HOME/.local/share/uv/python")
mb_cache=$(mb "$HOME/.cache/uv")

{
  echo '| Sistema | Instalar uv (s) | Primer arranque (s) | Total (s) | Segundo arranque (s) | MB uv / Python bajado / caché |'
  echo '|---|---|---|---|---|---|'
  echo "| Mac | $t_instalar | $t1 | $(awk -v a="$t_instalar" -v b="$t1" 'BEGIN { printf "%.1f", a + b }') | $t2 | $mb_uv / $mb_python / $mb_cache |"
} | tee -a "$GITHUB_STEP_SUMMARY"
