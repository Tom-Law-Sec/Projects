#!/bin/sh
# Antigravity (agy) on home-server: stdio bridge to memgw internal URL. Token read from file, never inlined.
T=$(cat /etc/memgw/clients/antigravity.token 2>/dev/null) || exit 1
exec /home/<user>/.local/bin/npx -y mcp-remote http://127.0.0.1:8821/mcp --header "Authorization:Bearer $T"
