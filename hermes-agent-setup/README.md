# Hermes agent extensions

I built two plugins for a self-hosted Hermes assistant. One carries project context between sessions. The other tracks repeated work so a conversation can stop when another attempt is unlikely to help.

## Retry controller

[Counter](plugins/wrenext/stuck.py) groups similar tool calls by conversation and compares their results. It distinguishes a repeated error from a new failure, ignores routine polling and respects permission refusals. The first intervention asks for a fresh attempt. Further repetition can trigger a configured handoff and finally stop the task.

Run `python3 check.py` from this folder to exercise the controller in memory. No model or provider account is required.

## Memory provider

[The provider](plugins/memgw_memory/) registers with Hermes through its memory provider interface. It recalls relevant notes before a turn and supports search, storage and session archival.

1. Run the [HTTP memory gateway](../ai-long-term-memory/server/) and provision a dedicated client token with the required permissions. The desktop stdio installer uses a different transport.
2. Install the `memgw_memory` plugin directory in your Hermes plugin location. Configure the service environment with `MEMGW_URL`, `MEMGW_TOKEN_FILE` and `MEMGW_NAMESPACE`.
3. Select the registered provider in your Hermes installation. Test with synthetic messages and check the archive before allowing personal conversations.

The full [Wren extension](plugins/wrenext/) includes package installation and optional provider calls. Review its commands, paths and approval boundaries before enabling it. This repository distributes the extensions separately from Hermes, its service configuration and credentials.
