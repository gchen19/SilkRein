#!/usr/bin/env bash
# Put the MCP Registry's command line tool in a folder: one version, its checksum compared.
#   .github/get_mcp_publisher.sh <folder>
# To move to a newer one, take the version and both checksums from the release's
# checksums file at github.com/modelcontextprotocol/registry/releases.
set -euo pipefail
version=1.8.28
case "$(uname -s)-$(uname -m)" in
  Linux-x86_64) file=linux_amd64 sum=8ba42ca239ce11eea875c006dd258e7992ee0bbac2ebc8adcb3a5aeeb9493943 ;;
  Darwin-arm64) file=darwin_arm64 sum=74c93333a31c716f93835c5aaa877ad1e571ab67feed2476043ba1dd3f6b286a ;;
  *) echo "get_mcp_publisher: no pinned build for $(uname -s) $(uname -m)" >&2; exit 1 ;;
esac
cd "$1"
curl -fsSL --retry 3 -o mcp-publisher.tar.gz \
  "https://github.com/modelcontextprotocol/registry/releases/download/v${version}/mcp-publisher_${file}.tar.gz"
if command -v sha256sum >/dev/null; then check=(sha256sum); else check=(shasum -a 256); fi
echo "${sum}  mcp-publisher.tar.gz" | "${check[@]}" -c - >/dev/null
tar xzf mcp-publisher.tar.gz mcp-publisher
