# The live bridge harness

`src/bridge/tests/live_bridge.py` boots the real bridge and drives it end to end.
It is the check to run before believing any panel, wire format or route works,
because it uses the bridge itself rather than a stand-in.

```bash
python3 src/bridge/tests/live_bridge.py
```

Run it with any Python that has `fastapi`, `uvicorn` and `websockets` installed
(the development box uses a venv at `/tmp/airaenv`). No environment setup is
needed: no `PYTHONPATH`, no running sandbox, no provider account, no network. It exits 0 when every check passes and 1 with the failing
check names otherwise. `AIRA_LIVE_KEEP=1` keeps the temporary data directory so
you can read `bridge.log` and the SQLite store afterwards.

## What it does

1. Imports the bridge in a child interpreter with an empty `PYTHONPATH`, which is
   the contract that the bridge finds the contract packages in the tree itself.
2. Starts a unix socket that answers the container engine's ping, so the bridge
   can boot without podman.
3. Starts a fake OpenAI-compatible provider that streams one SSE answer.
4. Boots `uvicorn aira_backend:app` as a real process on a free port, with its
   own data directory and bridge token.
5. Reads the token from `<data dir>/bridge.token`, then calls REST:
   `/health`, `/api/capabilities`, `/api/conversations`,
   `PUT /api/providers/{id}`, `POST /api/conversations`.
6. Opens the real `/ws` chat socket, authenticates, sends one message and reads
   the streamed frames.
7. Checks the turn was stored, that the provider was really called, that the
   assistant message records the answering model (`provider/model`), and that
   `/api/conversations/{id}/provider-status` answers.

Only the sandbox and the provider are faked. Everything between them is the real
bridge: the store, the router, the provider orchestrator, the conversation
runtime and the websocket protocol.

## Why the bridge could not boot before

The bridge imports its contract packages (`background_worker`, `activity_journal`,
`desktop_store`, and the rest) from `src/micro/<name>/src`. The launcher,
`aira.py`, builds `PYTHONPATH` for the bridge it spawns (`build_python_path`),
but the bridge started any other way (a harness, a test,
`python src/bridge/aira_backend.py`) had no way to find them and died on the
first import with `ModuleNotFoundError: No module named 'background_worker'`.

`aira_backend.py` now bootstraps those paths itself
(`_bootstrap_contract_packages`) for both the source layout
(`src/micro/*/src`, `src/external`) and a packaged one, and it passes the same
directories to the detached background worker, which is a child interpreter and
does not inherit `sys.path`.

## Asking the fake provider for a tool call

`boot(tool_call={"name": ..., "arguments": {...}})` makes the fake provider
answer with one OpenAI tool call instead of text, and the follow-up request that
carries the tool result gets the plain answer. That is how a suite proves the
agent loop really reaches a tool, for example the memory consent card.

Build those frames with `json.dumps`. A hand-written format string is how the
fake shipped for a while with `"function":{{"name": ...}}` in it: the frame was
invalid JSON, the adapter skipped it, and every run that asked for a tool call
finished with an empty answer and no tool call, which reads like an agent-loop
bug and is a broken fixture. `src/bridge/tests/live_memory.py` asserts the tool
call and the tool result reach the socket, so that shape cannot rot silently.

## Writing your own check

Copy the shape of this file: fake the two edges (sandbox socket, provider), start
the bridge as a subprocess, read the token from the data directory, then drive
the routes and the socket. Do not use `fastapi.testclient` for the check you
intend to trust: it skips process start-up, the real socket and the lifespan
work, which is where the bridge's own bugs have been.

## The seeded fixture a browser harness points at

`src/bridge/tests/bridge_fixture.py` is this harness made long-lived and seeded:
the same real bridge on a fixed port (`8798`) with a known token and a store
holding a project, a branched chat, two providers, a prompt preset, two skills
and a bot. Point a panel harness at it instead of a stand-in bridge; see
[bridge-fixture.md](bridge-fixture.md) for the contract and the seed inventory.
