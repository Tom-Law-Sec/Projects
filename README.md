# Selected projects

I build tools for AI assistants, mobile apps and self-hosted services. A recurring problem in my work is deciding what needs to cross a boundary. Which facts should follow a developer between AI tools? Which requests should a phone be allowed to make? When should an agent stop retrying?

## Projects

| Project | What I built | Where to start |
| --- | --- | --- |
| [Shared AI memory](ai-long-term-memory/) | An MCP server that carries decisions across Codex, Claude, Gemini, Antigravity and local models. A write is confirmed by reading it back from SQLite. | [Run the installer](ai-long-term-memory/#install-in-five-minutes) · [Cross-client test](ai-long-term-memory/local/check.py) |
| [Vela](vela-mobile-gateway/) | A mobile gateway for a personal assistant. It limits routes by device, streams responses and keeps upstream credentials on the server. | [Request handling](vela-mobile-gateway/gateway/app.py) · [Pairing and revocation](vela-mobile-gateway/gateway/auth.py) |
| [Hermes extensions](hermes-agent-setup/) | A memory provider and a retry controller that distinguishes repeated failures from polling and permission refusals. | [Retry logic](hermes-agent-setup/plugins/wrenext/stuck.py) · [Memory provider](hermes-agent-setup/plugins/memgw_memory/) |
| [Private infrastructure](infrastructure/) | Docker services behind a loopback HTTPS endpoint, with configuration checks and encrypted backups. | [Architecture](infrastructure/diagrams/architecture.mmd) · [Tests](infrastructure/tests/) |

## Android and web apps

**[Pulse](https://github.com/Tom-Law-Sec/pulse)** brings habits, workouts, notes and finances into one local-first Android app. Rust handles the domain logic and a Leptos interface runs inside Tauri.

**[Lore](https://github.com/Tom-Law-Sec/lore)** combines interactive diagrams, spaced repetition and coding exercises in a Rust and WebAssembly learning platform.

## Try a project

The [memory server](ai-long-term-memory/) is the quickest way to run something locally. It needs Python 3.11+ and works without a model account. Vela and Hermes include isolated checks for their core logic. Each project explains which external services a full deployment needs.

[Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [MIT license](LICENSE)
