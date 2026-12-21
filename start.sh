#!/usr/bin/env bash
# Start mychess.
#   ./start.sh                         NATS (if not already running) + the web app
#   ./start.sh llm GAME_ID [options]   LLM player + commentator for a game
#       --name NAME      player name (default DeepSeek)
#       --profile P      LLM profile from mychess.toml (default: [llm])
#       --no-comments    do not start the commentator
set -euo pipefail
cd "$(dirname "$0")"

CONFIG=${MYCHESS_CONFIG:-mychess.toml}
NATS_DATA=${MYCHESS_NATS_DATA:-$HOME/.local/share/mychess-nats}
LOGS=.run
pids=()

cleanup() {
  trap - INT TERM EXIT
  for p in "${pids[@]:-}"; do [[ -n "$p" ]] && kill "$p" 2>/dev/null || true; done
  wait 2>/dev/null || true
}
trap cleanup INT TERM EXIT

[[ -f "$CONFIG" ]] || { cp mychess.example.toml "$CONFIG"; echo "created $CONFIG from mychess.example.toml"; }
[[ -n "${DEEPSEEK_API_KEY:-}" ]] || echo "warning: DEEPSEEK_API_KEY is not set (LLM players, commentary and TTS need it)" >&2
mkdir -p "$LOGS"

nats_up() { (exec 3<>/dev/tcp/127.0.0.1/4222) 2>/dev/null; }

start_nats() {
  if nats_up; then
    echo "NATS already running on :4222 (JetStream must be enabled) - reusing it"
    return
  fi
  command -v nats-server >/dev/null || { echo "nats-server not found" >&2; exit 1; }
  mkdir -p "$NATS_DATA"
  nats-server -js -sd "$NATS_DATA" >"$LOGS/nats.log" 2>&1 &
  pids+=($!)
  for _ in $(seq 50); do nats_up && return; sleep 0.1; done
  echo "NATS did not start, see $LOGS/nats.log" >&2; exit 1
}

case "${1:-app}" in
  app)
    uv sync --quiet
    start_nats
    echo "mychess at http://127.0.0.1:8000/  (Ctrl+C to stop)"
    uv run python -m mychess --config "$CONFIG" &
    pids+=($!)
    wait "${pids[-1]}"
    ;;
  llm)
    game=${2:?usage: ./start.sh llm GAME_ID [--name NAME] [--profile P] [--no-comments]}
    shift 2
    name=DeepSeek; profile=(); comments=1
    while (($#)); do
      case "$1" in
        --name) name=$2; shift 2;;
        --profile) profile=(--profile "$2"); shift 2;;
        --no-comments) comments=0; shift;;
        *) echo "unknown option: $1" >&2; exit 2;;
      esac
    done
    uv run python -m mychess.agents player --game "$game" --name "$name" "${profile[@]}" --config "$CONFIG" \
      >"$LOGS/player-$game.log" 2>&1 &
    pids+=($!)
    echo "player '$name' started, log: $LOGS/player-$game.log"
    if ((comments)); then
      uv run python -m mychess.agents commentator --game "$game" "${profile[@]}" --config "$CONFIG" \
        >"$LOGS/commentator-$game.log" 2>&1 &
      pids+=($!)
      echo "commentator started, log: $LOGS/commentator-$game.log"
    fi
    echo "Ctrl+C to stop"
    wait
    ;;
  *) echo "usage: ./start.sh [app | llm GAME_ID ...]" >&2; exit 2;;
esac
