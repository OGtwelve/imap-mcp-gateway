#!/usr/bin/env bash
# Builds dist/mail-mcp.tar.gz: wheel, hash-locked requirements and deploy files.
set -euo pipefail
cd "$(dirname "$0")/.."
rm -rf dist && mkdir -p dist/mail-mcp
uv pip compile -q --python-version 3.12 --python-platform x86_64-manylinux_2_28 --generate-hashes --no-header \
  pyproject.toml -o dist/mail-mcp/requirements.lock
uv build -q --wheel -o dist/mail-mcp
rm -f dist/mail-mcp/.gitignore
cp deploy/{install.sh,config.toml,mail-mcp.service,nginx-http.conf,nginx-https.conf} dist/mail-mcp/
tar -C dist -czf dist/mail-mcp.tar.gz mail-mcp
sha256sum dist/mail-mcp.tar.gz
