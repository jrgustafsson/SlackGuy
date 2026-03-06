#!/bin/bash
set -euo pipefail

# ---------------------------------------------------------------------------
# handler.sh — manage KnowledgeBase instances
# ---------------------------------------------------------------------------

INSTANCES=("zyax" "terna")
SCRIPT=$(basename "$0")

usage() {
    echo "Usage: $SCRIPT <command> [args]"
    echo ""
    echo "Commands:"
    echo "  up              Build and start all instances"
    echo "  down            Stop all instances"
    echo "  restart         Restart all instances (down + up)"
    echo "  log <instance>  Tail bot logs for an instance (${INSTANCES[*]})"
    echo "  status          Show running containers for all instances"
    exit 1
}

require_instance() {
    local instance="$1"
    local env_file=".env.${instance}"
    if [[ ! -f "$env_file" ]]; then
        echo "Error: $env_file not found"
        exit 1
    fi
}

cmd_up() {
    for inst in "${INSTANCES[@]}"; do
        require_instance "$inst"
        echo "--- Starting $inst ---"
        BOT_ENV_FILE=".env.${inst}" docker compose --env-file ".env.${inst}" up --build -d
    done
    echo "All instances started."
}

cmd_down() {
    for inst in "${INSTANCES[@]}"; do
        require_instance "$inst"
        echo "--- Stopping $inst ---"
        BOT_ENV_FILE=".env.${inst}" docker compose --env-file ".env.${inst}" down
    done
    echo "All instances stopped."
}

cmd_log() {
    local instance="${1:-}"
    if [[ -z "$instance" ]]; then
        echo "Usage: $SCRIPT log <instance>"
        echo "Available: ${INSTANCES[*]}"
        exit 1
    fi
    require_instance "$instance"
    BOT_ENV_FILE=".env.${instance}" docker compose --env-file ".env.${instance}" logs -f bot
}

cmd_status() {
    for inst in "${INSTANCES[@]}"; do
        echo "--- $inst ---"
        BOT_ENV_FILE=".env.${inst}" docker compose --env-file ".env.${inst}" ps 2>/dev/null || echo "(not running)"
        echo ""
    done
}

# ---------------------------------------------------------------------------

[[ $# -lt 1 ]] && usage

case "$1" in
    up)      cmd_up ;;
    down)    cmd_down ;;
    restart) cmd_down; cmd_up ;;
    log)     cmd_log "${2:-}" ;;
    status)  cmd_status ;;
    *)       echo "Unknown command: $1"; usage ;;
esac
