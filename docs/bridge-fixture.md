# The bridge fixture: the real bridge, seeded, for panel checks

`src/bridge/tests/bridge_fixture.py` starts the real bridge on a fixed port with
a known token and a seeded store, so a browser harness checks a panel against
the bridge itself rather than against a hand-written imitation of its API.

```bash
python3 src/bridge/tests/bridge_fixture.py
```

Any Python with `fastapi`, `uvicorn` and `websockets` installed will do; the
development box uses a venv at `/tmp/airaenv`.

It is a long-running process, so start it the way the harness that needs it
starts anything else: as a child of that harness, or under a supervisor. A bare
`... &` from a shell that exits when the command returns takes the fixture with
it, and the panels then fail with a bridge that is not there. Wait for the JSON
object on stdout before pointing a browser at it, and stop it by ending the
process (Ctrl-C, `SIGTERM`, or `timeout`).

Only one fixture per port. If something is already listening there, the fixture
refuses to start and says so, because a second one would either fail inside
uvicorn or seed into the first one's store and report a duplicate skill. Set
`AIRA_FIXTURE_PORT` to use another port.

It prints one JSON object when the seed is in place and then serves until it is
stopped. That object is the contract:

| field | meaning |
| --- | --- |
| `base_url` | `http://127.0.0.1:8798` unless `AIRA_FIXTURE_PORT` says otherwise |
| `token` | the bridge token, sent as the `x-aira-bridge-token` header |
| `socket` | `ws://127.0.0.1:8798/ws`, the chat socket |
| `seed` | ids of everything seeded, for a harness to assert against |
| `data_dir` | the throwaway store; `AIRA_FIXTURE_KEEP=1` keeps it for inspection |
| `faked` | the two things that are not real, and where they are |

## Pointing a browser harness at it

The web app already knows how to attach to a running bridge without a code
change: the `bridge` and `bridgeToken` query parameters (see
`web/src/lib/bridge/config.ts`) are read on load, stored in `sessionStorage` for
that tab, and stripped from the address bar. So a harness loads:

```
http://127.0.0.1:5180/?bridge=http://127.0.0.1:8798&bridgeToken=<token from the JSON>
```

Instead of a stand-in, that page now talks to the real bridge: the same store,
the same router, the same run loop, the same websocket protocol. A build can
also bake it in with `VITE_AIRA_API_URL` and `VITE_AIRA_BRIDGE_TOKEN`.

Any loopback origin on any port is accepted (CORS and the socket agree on that
rule), so the harness may serve `web/dist` from whichever port it likes. The
token, not the origin, is the boundary: a request without it is refused with
`401`.

## What is seeded

Every object is created through the bridge's own routes, so the seed exercises
the write paths a panel uses.

- **Setup** complete, profile name "Fixture User", two interests.
- **Two providers**, `fixture-primary` (model `fixture-model`) and
  `fixture-secondary` (`fixture-model-small`), both enabled, both pointed at the
  local fake provider, so the model picker has a real choice.
- **A project** "Invoice pipeline" with an instruction, containing the chat
  "Invoice sorting".
- **A chat with two branches**: "Branching chat" holds one user message with two
  assistant replies; the newest reply is the active branch.
- **A prompt preset** "Release notes".
- **Two skills** (`invoice-sorter`, `test-writer`); `invoice-sorter` is
  activated in the branching chat.
- **A bot** `aira_fixture_bot`, disabled on purpose: enabling it would start a
  real Telegram poll loop.

A turn streamed through the socket on the fixture answers with the fixed text
`Fixture answer: the bridge answered this turn.` and records
`fixture-primary/fixture-model` as the answering model, so a panel can assert on
both the words and the attribution.

## What is still faked

Two things, both outside the bridge:

1. **The provider.** A local HTTP server that streams one SSE answer. It is
   deterministic on purpose: the same words every run. Panels must not assert on
   model quality, only on what the bridge does with an answer.
2. **The container sandbox.** A unix socket that answers the engine's ping,
   because this environment has no podman socket. Nothing runs a container, so
   anything a panel does that needs a real sandbox (file writes inside a
   machine, terminal commands) is out of scope for this fixture.

Everything between them is real, which is the point: the store, migrations, the
provider orchestrator, the conversation runtime, approvals, the websocket
protocol and the REST contracts are the shipping ones.

## Why the seed sets `HOME`

User-scope skills live under `$HOME/.config/aira-desktop/skills`, not in the
data directory. The fixture gives the bridge its own `HOME` inside the throwaway
data directory so a fixture run leaves nothing behind in the machine's real
profile and a second run cannot collide with the first run's leftovers.

## Relationship to the live harness

`src/bridge/tests/live_bridge.py` is the fast check (`all checks passed`, ~3s)
that the bridge boots, serves its routes and answers a turn. Run it after any
bridge change. The fixture is the longer-lived sibling a browser harness points
at. Both fake the same two things, both start the bridge the way a user does
(`uvicorn aira_backend:app` as a subprocess, never `fastapi.testclient`), and
both use the bridge's real `/ws`.
