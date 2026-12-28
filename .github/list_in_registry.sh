#!/usr/bin/env bash
# List a release in the MCP Registry, or rehearse it.
#   .github/list_in_registry.sh <mcp-publisher> <server.json>             # in a workflow
#   .github/list_in_registry.sh <mcp-publisher> <server.json> --rehearse  # sends nothing
# The rehearsal gives the same command to a tool that is not logged in. It passes only when
# the missing login is what stops it: a wrong argument stops it earlier (#997).
set -euo pipefail
tool=$1 entry=$2
# The flags go before the file. --skip-existing: an entry that is there already is no failure.
publish=("$tool" publish --skip-existing "$entry")

if [ "${3:-}" = --rehearse ]; then
  "$tool" validate "$entry"
  nobody=$(mktemp -d)
  said=$(env -u XDG_CONFIG_HOME HOME="$nobody" "${publish[@]}" 2>&1 || true)
  rm -rf "$nobody"
  case "$said" in
    *"not authenticated"*) echo "list_in_registry: rehearsed, only the login is missing"; exit 0 ;;
  esac
  echo "list_in_registry: publish did not get as far as the login: $said" >&2
  exit 1
fi

for attempt in 1 2 3 4 5; do
  "$tool" login github-oidc && "${publish[@]}" && exit 0
  echo "attempt ${attempt} failed; trying again in 30 s"
  sleep 30
done
echo "::error::The registry does not have this release. Run the workflow 'MCP Registry' with its tag."
exit 1
