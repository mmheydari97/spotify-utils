#!/usr/bin/env bash
# Run spotify-utils locally: the FastAPI backend and the Streamlit UI.
#
#   ./run.sh              start both and open http://127.0.0.1:8501
#   ./run.sh --dev        same, but the API reloads on code changes
#   ./run.sh --no-browser don't open a browser tab
#
# Ports can be changed with API_PORT / UI_PORT (defaults 8000 / 8501).
# Spotify login needs the API on the port in your registered redirect URI.
#
# Ctrl+C stops both processes.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"

API_PORT="${API_PORT:-8000}"
UI_PORT="${UI_PORT:-8501}"
# Keep the UI and the API pointed at each other (env overrides .env).
export API_URL="http://127.0.0.1:$API_PORT"
export FRONTEND_URL="http://127.0.0.1:$UI_PORT"
RELOAD=()
OPEN_BROWSER=true

for arg in "$@"; do
  case "$arg" in
    --dev) RELOAD=(--reload --reload-dir src) ;;
    --no-browser) OPEN_BROWSER=false ;;
    -h|--help) sed -n '2,11p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "Unknown option: $arg (try --help)" >&2; exit 2 ;;
  esac
done

say()  { printf '\033[1;32m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33mwarning:\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31merror:\033[0m %s\n' "$*" >&2; exit 1; }

port_in_use() { (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null; }

# --- preflight -------------------------------------------------------------
command -v uv >/dev/null || die "uv is not installed: https://docs.astral.sh/uv/getting-started/installation/"

say "Syncing dependencies"
uv sync --quiet

if [[ ! -f .env ]]; then
  warn "No .env file. Export works, but Spotify login (needed to clone) is disabled."
  warn "Fix: cp .env.example .env, then set SPOTIFY_CLIENT_ID."
elif ! grep -Eq '^SPOTIFY_CLIENT_ID=.+' .env || grep -q 'your_spotify_client_id_here' .env; then
  warn "SPOTIFY_CLIENT_ID is not set in .env, so Spotify login is disabled."
fi

for port in "$API_PORT" "$UI_PORT"; do
  port_in_use "$port" && die "Port $port is already in use (is the app already running?)"
done

# --- start -----------------------------------------------------------------
say "Starting API on http://127.0.0.1:$API_PORT"
PIDS=()
cleanup() {
  trap - EXIT INT TERM
  ((${#PIDS[@]})) && kill "${PIDS[@]}" 2>/dev/null
  wait 2>/dev/null
  say "Stopped"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

# wait_for_port PORT PID NAME: wait until PID listens on PORT, or fail if it exits.
wait_for_port() {
  for _ in $(seq 1 100); do
    kill -0 "$2" 2>/dev/null || die "$3 failed to start (see output above)."
    port_in_use "$1" && return 0
    sleep 0.2
  done
  die "$3 did not start listening on port $1."
}

uv run uvicorn spotify_utils.api.main:app --host 127.0.0.1 --port "$API_PORT" "${RELOAD[@]}" &
PIDS+=($!)
wait_for_port "$API_PORT" "${PIDS[-1]}" "The API"

say "Starting UI on http://127.0.0.1:$UI_PORT"
# Always headless: otherwise Streamlit's first run stops at an interactive
# "Email:" prompt and never starts serving. The browser is opened below.
uv run streamlit run ui/app.py \
  --server.address 127.0.0.1 \
  --server.port "$UI_PORT" \
  --server.headless true \
  --browser.gatherUsageStats false </dev/null &
PIDS+=($!)
wait_for_port "$UI_PORT" "${PIDS[-1]}" "The UI"

URL="http://127.0.0.1:$UI_PORT"
say "Ready: $URL  (Ctrl+C to stop)"
if $OPEN_BROWSER; then
  if command -v xdg-open >/dev/null; then
    xdg-open "$URL" >/dev/null 2>&1 &
  else
    uv run python -m webbrowser "$URL" >/dev/null 2>&1 &
  fi
fi

# Keep running until either server exits (or Ctrl+C).
wait -n "${PIDS[@]}" || true
warn "A server exited; shutting down."
