# AI long-term memory (memgw)

A small shared long-term memory service for AI assistants: one gateway that Claude Code, Claude chat, Antigravity, Hermes/Ada, Vela and Open WebUI all read from and write to.

- FastAPI + SQLite (WAL, FTS5 keyword search) with in-memory vector search and reciprocal-rank fusion
- REST API and a minimal MCP endpoint (JSON-RPC over `/mcp`)
- Per-client bearer tokens on the internal listener; Cloudflare Access JWT validation on the public one
- Raw conversation archive plus a distilled layer, built nightly by a local model (no cloud model in the path)
- Namespaces (folders) created on first use; isolated `hive:` namespaces for per-target work
- Client integrations in `clients/`, design notes in `SPEC.md`

Hostnames, addresses, IDs and usernames in this copy are placeholders (`memory.example.com`, `100.64.0.10`, `<tunnel-id>`, `<user>`). Tokens and secrets are never stored in the repo: they live in an env file on the server.
