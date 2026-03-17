#!/bin/bash
# Restore Claude Code config if missing (lost on rebuild, backup survives in volume)
if [ ! -f /root/.claude.json ] && [ -d /root/.claude/backups ]; then
    backup=$(ls -t /root/.claude/backups/.claude.json.backup.* 2>/dev/null | head -1)
    if [ -n "$backup" ]; then
        cp "$backup" /root/.claude.json
        echo "Restored Claude Code config from backup: $backup"
    fi
fi

exec "$@"
