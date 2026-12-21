# Vela mobile gateway

Vela connects a phone to a self-hosted AI assistant. I separated device access from the assistant's background work so the phone can receive streamed replies and notifications without holding the upstream service credentials.

| Component | Responsibility |
| --- | --- |
| [Gateway](gateway/app.py) | Accept requests on loopback, match allowed routes and forward streamed responses. |
| [Device authentication](gateway/auth.py) | Pair a device, issue short-lived access tokens, rotate refresh tokens and revoke a device. |
| [Mote](mote/) | Queue work, evaluate autonomy rules and manage notifications. |
| [Web companion](duo-web/) | Provide a browser interface. Some animation assets are omitted. |
| [Memory middleware](memgw_mw.py) | Connect the optional [HTTP memory gateway](../ai-long-term-memory/server/). |

## Run a local check

From this directory, run `python3 check.py`. The check uses an in-memory database to exercise pairing, one-time code use and revocation. It requires no network or private services.

## Integration requirements

The gateway is a component of a larger deployment. To run it with your own services, provide the following settings to `python3 -m gateway.app` from this directory.

- Set `GW_SECRET_FILE` and `MOTE_TOKEN_FILE` to protected files containing your own signing secret and Mote token. Set `GW_DB` to a writable private SQLite path.
- Point `MOTE_URL` and `OWUI_URL` at your services. Configure `OWUI_TOKEN_FILE` for routes requiring the upstream service identity.
- Set `DUO_WEB` to the absolute path of the included web directory. The default listener is `127.0.0.1:8831`.

Keep the listener private. Device provisioning, authenticated transport, service supervision and external backends are deployment responsibilities. The native phone app is outside this folder.
