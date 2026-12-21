# Vela mobile gateway

Small, deny-by-default gateway that lets a phone reach a personal AI assistant ("Vela") running at home, plus the background service behind it.

- `gateway/`: the only phone-reachable surface. Allowlist of routes, streams server-sent events unbuffered, keeps all backend credentials server-side so the phone never sees them.
- `mote/`: background core with a queue, notifications, autonomy rules and an untrusted-content wrapper (`untrusted.py`).
- `duo-web/`: small browser front end (script and styles only; the mascot animations are left out).
- `memgw_mw.py`: shared long-term memory hook (see the `ai-long-term-memory` folder).

Hostnames and addresses are replaced with placeholders; firewall rules and service files are not included (`chat.example.com`). Credentials are read from files and env files on the server, never stored here.
