#!/bin/bash
set -euo pipefail

# ---------------------------------------------------------------------------
# handler.sh — manage KnowledgeBase instances
#
# Every command accepts an optional instance name. When omitted, targets all.
#   ./handler.sh up              # start all instances
#   ./handler.sh up terna        # start only terna
#   ./handler.sh restart zyax    # restart only zyax
#   ./handler.sh log terna       # tail logs for terna
# ---------------------------------------------------------------------------

INSTANCES=("zyax" "terna")
SCRIPT=$(basename "$0")

usage() {
    echo "Usage: $SCRIPT <command> [instance]"
    echo ""
    echo "Commands:"
    echo "  up       [instance]   Build and start instance (or all)"
    echo "  down     [instance]   Stop instance (or all)"
    echo "  restart  [instance]   Restart instance (or all)"
    echo "  log      <instance>   Tail bot logs for an instance"
    echo "  logs     [instance]   Show last 50 lines (or all instances)"
    echo "  status   [instance]   Show running containers"
    echo "  build    [instance]   Build images without starting"
    echo "  pull     [instance]   Pull latest code and rebuild"
    echo ""
    echo "Instances: ${INSTANCES[*]}"
    echo ""
    echo "Examples:"
    echo "  $SCRIPT up                # start all"
    echo "  $SCRIPT up terna          # start only terna"
    echo "  $SCRIPT restart terna     # restart only terna"
    echo "  $SCRIPT down              # stop all"
    echo "  $SCRIPT log terna         # tail terna bot logs"
    echo "  $SCRIPT status            # show all containers"
    exit 1
}

# Resolve which instances to target
resolve_targets() {
    local instance="${1:-}"
    if [[ -z "$instance" ]]; then
        echo "${INSTANCES[@]}"
    else
        # Validate instance name
        local found=false
        for inst in "${INSTANCES[@]}"; do
            if [[ "$inst" == "$instance" ]]; then
                found=true
                break
            fi
        done
        if [[ "$found" == false ]]; then
            echo "Error: unknown instance '$instance'" >&2
            echo "Available: ${INSTANCES[*]}" >&2
            exit 1
        fi
        echo "$instance"
    fi
}

require_env_file() {
    local instance="$1"
    local env_file=".env.${instance}"
    if [[ ! -f "$env_file" ]]; then
        echo "Error: $env_file not found"
        exit 1
    fi
}

compose_cmd() {
    local instance="$1"
    shift
    require_env_file "$instance"
    BOT_ENV_FILE=".env.${instance}" docker compose --env-file ".env.${instance}" "$@"
}

cmd_up() {
    local targets
    read -ra targets <<< "$(resolve_targets "${1:-}")"
    for inst in "${targets[@]}"; do
        echo "--- Starting $inst ---"
        compose_cmd "$inst" up --build -d
    done
    echo "Done."
}

cmd_down() {
    local targets
    read -ra targets <<< "$(resolve_targets "${1:-}")"
    for inst in "${targets[@]}"; do
        echo "--- Stopping $inst ---"
        compose_cmd "$inst" down
    done
    echo "Done."
}

cmd_restart() {
    local targets
    read -ra targets <<< "$(resolve_targets "${1:-}")"
    for inst in "${targets[@]}"; do
        echo "--- Restarting $inst ---"
        compose_cmd "$inst" down
        compose_cmd "$inst" up --build -d
    done
    echo "Done."
}

cmd_log() {
    local instance="${1:-}"
    if [[ -z "$instance" ]]; then
        echo "Usage: $SCRIPT log <instance>"
        echo "Available: ${INSTANCES[*]}"
        exit 1
    fi
    resolve_targets "$instance" > /dev/null  # validate
    compose_cmd "$instance" logs -f bot
}

cmd_logs() {
    local targets
    read -ra targets <<< "$(resolve_targets "${1:-}")"
    for inst in "${targets[@]}"; do
        echo "--- $inst (last 50 lines) ---"
        compose_cmd "$inst" logs --tail 50 bot
        echo ""
    done
}

cmd_status() {
    local targets
    read -ra targets <<< "$(resolve_targets "${1:-}")"
    for inst in "${targets[@]}"; do
        echo "--- $inst ---"
        compose_cmd "$inst" ps 2>/dev/null || echo "(not running)"
        echo ""
    done
}

cmd_build() {
    local targets
    read -ra targets <<< "$(resolve_targets "${1:-}")"
    for inst in "${targets[@]}"; do
        echo "--- Building $inst ---"
        compose_cmd "$inst" build
    done
    echo "Done."
}

cmd_pull() {
    echo "--- Pulling latest code ---"
    git pull
    echo ""
    local targets
    read -ra targets <<< "$(resolve_targets "${1:-}")"
    for inst in "${targets[@]}"; do
        echo "--- Rebuilding and restarting $inst ---"
        compose_cmd "$inst" up --build -d
    done
    echo "Done."
}

# ---------------------------------------------------------------------------

[[ $# -lt 1 ]] && usage

case "$1" in
    up)      cmd_up "${2:-}" ;;
    down)    cmd_down "${2:-}" ;;
    restart) cmd_restart "${2:-}" ;;
    log)     cmd_log "${2:-}" ;;
    logs)    cmd_logs "${2:-}" ;;
    status)  cmd_status "${2:-}" ;;
    build)   cmd_build "${2:-}" ;;
    pull)    cmd_pull "${2:-}" ;;
    *)       echo "Unknown command: $1"; usage ;;
esac
