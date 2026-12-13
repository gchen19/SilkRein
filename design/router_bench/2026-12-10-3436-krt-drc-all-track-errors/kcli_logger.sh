#!/bin/sh
# logs every real kicad-cli call that came through the KRT shim, then runs it
[ -n "$KCLI_LOG" ] && printf '%s\t%s\n' "$(date +%s)" "$*" >> "$KCLI_LOG"
exec /home/user/.local/bin/kicad-cli "$@"
