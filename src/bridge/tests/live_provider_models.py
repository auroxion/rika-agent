#!/usr/bin/env python3
"""Live proof that the model-list route reads the key the panel stored.

The providers panel stores a key through ``/api/keyring/store`` and then asks the
provider for its model list. That route used to read the keyring itself, under a
different attribute name than the one the store route writes, so it sent every
request unauthenticated and reported the provider's 401 as if the provider were
at fault. Nothing failed loudly: the button simply never worked for a keyed
provider.

So this puts a stand-in ``secret-tool`` on PATH, stores a key through the route
the panel uses, points a provider profile at a recording server, and checks the
key actually arrives in the request.

    python3 src/bridge/tests/live_provider_models.py
"""

from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bridge_process import Checks, boot, skip  # noqa: E402

KEY_NAME = "primary-api-key"
SECRET = "sk-live-provider-models"
MODEL_ID = "recorded-model"

#: A stand-in for the host keyring: the same command shape, a file per item. The
#: attribute name is part of the file name, because secret-tool matches the whole
#: attribute set: an item stored with ``key_name`` is not found by a lookup that
#: asks for ``account``.
_SECRET_TOOL = """#!/usr/bin/env bash
set -u
dir="${AIRA_FAKE_KEYRING:?}"
action="${1:-}"
shift || true
service=""
attribute=""
name=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    service) service="${2:-}"; shift 2 ;;
    key_name|account) attribute="$1"; name="${2:-}"; shift 2 ;;
    --label=*) shift ;;
    *) shift ;;
  esac
done
mkdir -p "$dir"
file="$dir/$(printf '%s' "${service}-${attribute}-${name}" | tr '/' '_')"
case "$action" in
  store) cat > "$file" ;;
  lookup) if [[ -s "$file" ]]; then cat "$file"; else exit 1; fi ;;
  *) exit 2 ;;
esac
"""


class _Recorder(BaseHTTPRequestHandler):
    seen: list[dict[str, str]] = []

    def do_GET(self) -> None:  # noqa: N802 - the adapter probes GET /models
        _Recorder.seen.append({key.lower(): value for key, value in self.headers.items()})
        body = json.dumps({"data": [{"id": MODEL_ID}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        return


def main() -> int:
    check = Checks()
    shim_dir = Path(tempfile.mkdtemp(prefix="aira-fake-keyring-"))
    keyring = shim_dir / "items"
    shim = shim_dir / "secret-tool"
    shim.write_text(_SECRET_TOOL, encoding="utf-8")
    shim.chmod(shim.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    os.environ["AIRA_FAKE_KEYRING"] = str(keyring)
    os.environ["PATH"] = f"{shim_dir}{os.pathsep}{os.environ.get('PATH', '')}"

    recorder = ThreadingHTTPServer(("127.0.0.1", 0), _Recorder)
    threading.Thread(target=recorder.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{recorder.server_port}/v1"
    try:
        with boot(prefix="aira-live-provider-models-") as bridge:
            status, payload = bridge.put(
                "/api/keyring/store",
                {"service": "aira-desktop", "key_name": KEY_NAME, "raw_key": SECRET},
            )
            check("the panel can store a key", status == 200, f"{status} {payload}"[:300])
            check(
                "the stored key has a reference a profile can name",
                isinstance(payload, dict) and payload.get("credential_reference") == f"keyring://aira-desktop/{KEY_NAME}",
                str(payload)[:300],
            )

            status, payload = bridge.get(f"/api/keyring/status?key_name={KEY_NAME}")
            check(
                "the status route agrees the key is present",
                status == 200 and payload.get("present") is True,
                f"{status} {payload}"[:300],
            )

            status, payload = bridge.put(
                "/api/providers/primary",
                {
                    "provider_id": "primary",
                    "display_name": "Recording provider",
                    "kind": "openai",
                    "credential_reference": f"keyring://aira-desktop/{KEY_NAME}",
                    "models": [
                        {"model_id": MODEL_ID, "capabilities": ["chat"], "context_window": 8192},
                    ],
                    "priority": 1,
                    "enabled": True,
                    "configuration": {"base_url": base_url},
                },
            )
            check("the profile can name the stored key", status == 200, f"{status} {payload}"[:300])

            _Recorder.seen = []
            status, payload = bridge.get("/api/providers/primary/remote-models")
            check("the model list comes back", status == 200, f"{status} {payload}"[:300])
            check(
                "the list holds the provider's models",
                isinstance(payload, dict) and payload.get("models") == [MODEL_ID],
                str(payload)[:300],
            )
            headers = _Recorder.seen[0] if _Recorder.seen else {}
            check("the provider was asked", bool(_Recorder.seen), "no request reached the provider")
            check(
                "the request carried the stored key",
                headers.get("authorization") == f"Bearer {SECRET}",
                f"authorization={headers.get('authorization')!r}",
            )
    except RuntimeError as error:
        return skip(str(error))
    finally:
        recorder.shutdown()
        recorder.server_close()
    return check.finish()


if __name__ == "__main__":
    raise SystemExit(main())
