"""Unit and ASGI integration tests for ``GET /api/batches/{batch_id}/logs.zip``."""

from __future__ import annotations

import asyncio
import io
import json
import zipfile
from pathlib import Path
from typing import cast

from harness.console.backend import composition
from harness.console.backend.api.app import create_app
from harness.console.backend.api.request_router import RequestRouter
from harness.console.backend.application.batch_logs import BatchLogsQuery
from harness.console.backend.application.decisions import DecisionService
from harness.console.backend.application.events import OrchestrationEvents
from harness.console.backend.application.jobs import JobService
from harness.console.backend.application.screens import ScreenService
from harness.console.backend.application.snapshots import SnapshotService
from harness.console.backend.domain.batch_logs import (
    BatchLogLedgerUnavailable,
    redact_line,
)

PORT = 48125
TOKEN = "z" * 43


class _Runtime:
    port = PORT
    token = TOKEN
    closing = False

    def __init__(self, router: RequestRouter, static_root: Path) -> None:
        self.router = router
        self.static_root = static_root

    def client_opened(self) -> None:
        return None

    def client_closed(self) -> None:
        return None


def _runtime(repo: Path, *, batch_logs: BatchLogsQuery | None = None) -> _Runtime:
    parts = composition.compose(
        repo,
        snapshots=cast(SnapshotService, object()),
        jobs=cast(JobService, object()),
        decisions=cast(DecisionService, object()),
        events=cast(OrchestrationEvents, object()),
        screens=cast(ScreenService, object()),
        workers=composition.worker_steps_query(repo, poll_seconds=0.01),
    )
    if batch_logs is not None:
        parts.router.batch_logs = batch_logs
    return _Runtime(parts.router, repo / "no-build")


async def _http_get(
    app: object,
    path: str,
    *,
    query: bytes = b"",
    headers: list[tuple[bytes, bytes]] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    req_headers = (
        headers
        if headers is not None
        else [
            (b"host", f"127.0.0.1:{PORT}".encode()),
            (b"authorization", f"Bearer {TOKEN}".encode()),
        ]
    )
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": query,
        "headers": req_headers,
        "server": ("127.0.0.1", PORT),
        "client": ("127.0.0.1", 54321),
    }
    sent = False

    async def receive() -> dict[str, object]:
        nonlocal sent
        sent = True
        return {"type": "http.request", "body": b"", "more_body": False}

    status = 0
    raw_headers: list[tuple[bytes, bytes]] = []
    body = bytearray()

    async def send(message: dict[str, object]) -> None:
        nonlocal status, raw_headers
        if message["type"] == "http.response.start":
            status = int(cast(int, message["status"]))
            raw_headers = list(
                cast(list[tuple[bytes, bytes]], message.get("headers", []))
            )
        elif message["type"] == "http.response.body":
            body.extend(cast(bytes, message.get("body", b"")))

    await app(scope, receive, send)  # type: ignore[operator]
    decoded_headers = {
        k.decode("latin-1").lower(): v.decode("latin-1") for k, v in raw_headers
    }
    return status, decoded_headers, bytes(body)


def _seed_batch(repo: Path, *, state: str = "active") -> None:
    root = repo / ".harness/orchestration/state"
    (root / "batches").mkdir(parents=True)
    (root / "dispatches").mkdir()
    (root / "dispatch-status").mkdir()

    # Structured dispatch with a secret token and a long line (> 9000 chars).
    events = repo / ".harness/.sandboxes/logs/workers/launch-1/events.jsonl"
    events.parent.mkdir(parents=True)
    long_tail = "x" * 9200
    events.write_text(
        json.dumps({"type": "result", "result": "api_key=sk-supersecret12345 ok"})
        + "\n"
        + f"tail={long_tail}\n",
        encoding="utf-8",
    )
    # Plain dispatch whose log file exists.
    plain_log = repo / ".harness/.sandboxes/scratch/worker-logs/dispatch-p.log"
    plain_log.parent.mkdir(parents=True)
    plain_log.write_text("codex started\nTOKEN=ghp_deadbeef999999\n", encoding="utf-8")

    (root / "batches/batch-1.json").write_text(
        json.dumps(
            {
                "batch_id": "batch-1",
                "ticket": "#1622",
                "branch": "feature/issue-1622-sessions-batch-ux",
                "state": state,
                "created_at": "2026-12-25T10:00:00Z",
                "dispatches": [
                    {"dispatch_id": "dispatch-s"},
                    {"dispatch_id": "dispatch-p"},
                    {"dispatch_id": "dispatch-m"},
                    {"dispatch_id": "dispatch-x"},
                ],
            }
        ),
        encoding="utf-8",
    )
    (root / "dispatches/dispatch-s.json").write_text(
        json.dumps(
            {
                "dispatch_id": "dispatch-s",
                "role": "developer",
                "resolved_runtime": "claude",
                "state": "working",
                "resolved_transport": "external",
            }
        ),
        encoding="utf-8",
    )
    (root / "dispatch-status/dispatch-s.json").write_text(
        json.dumps(
            {
                "dispatch_id": "dispatch-s",
                "state": "working",
                "adapter_receipt": {
                    "protocol": "harness-worker-v1",
                    "dispatch_id": "dispatch-s",
                    "log_path": str(events),
                },
            }
        ),
        encoding="utf-8",
    )
    (root / "dispatches/dispatch-p.json").write_text(
        json.dumps(
            {
                "dispatch_id": "dispatch-p",
                "role": "code-review",
                "resolved_runtime": "codex",
                "state": "reported",
                "resolved_transport": "external",
                "report_staging_path": str(
                    repo / ".harness/.sandboxes/scratch/inbox/dispatch-p.json"
                ),
            }
        ),
        encoding="utf-8",
    )
    (root / "dispatches/dispatch-m.json").write_text(
        json.dumps(
            {
                "dispatch_id": "dispatch-m",
                "role": "architect",
                "resolved_runtime": "claude",
                "state": "working",
                "resolved_transport": "external",
                "report_staging_path": str(
                    repo / ".harness/.sandboxes/scratch/inbox/dispatch-m.json"
                ),
            }
        ),
        encoding="utf-8",
    )
    # dispatch-x intentionally has a receipt pointing outside harness storage.
    outside = repo / "outside.log"
    outside.write_text("MUST_NOT_LEAK\n", encoding="utf-8")
    (root / "dispatches/dispatch-x.json").write_text(
        json.dumps(
            {
                "dispatch_id": "dispatch-x",
                "role": "developer",
                "resolved_runtime": "claude",
                "state": "working",
                "resolved_transport": "external",
            }
        ),
        encoding="utf-8",
    )
    (root / "dispatch-status/dispatch-x.json").write_text(
        json.dumps(
            {
                "dispatch_id": "dispatch-x",
                "state": "working",
                "adapter_receipt": {
                    "protocol": "harness-worker-v1",
                    "dispatch_id": "dispatch-x",
                    "log_path": str(outside),
                },
            }
        ),
        encoding="utf-8",
    )


def test_redact_line_preserves_length_past_8192_and_scrubs_secrets() -> None:
    raw = "prefix " + ("a" * 9000) + " token=mysecretvalue123 suffix\n"
    redacted = redact_line(raw)
    assert "mysecretvalue123" not in redacted
    assert "<redacted>" in redacted
    assert len(redacted) > 9000
    assert redacted.endswith("\n")


def test_batch_logs_zip_active_batch_manifest_redaction_and_headers(
    tmp_path: Path,
) -> None:
    _seed_batch(tmp_path, state="active")
    app = create_app(_runtime(tmp_path))

    status, headers, body = asyncio.run(_http_get(app, "/api/batches/batch-1/logs.zip"))
    assert status == 200
    assert headers["content-type"] == "application/zip"
    assert (
        headers["content-disposition"]
        == 'attachment; filename="batch-batch-1-logs.zip"'
    )
    assert headers["cache-control"] == "no-store"
    assert headers["x-content-type-options"] == "nosniff"

    with zipfile.ZipFile(io.BytesIO(body), "r") as zf:
        names = set(zf.namelist())
        assert "manifest.json" in names
        assert "dispatches/dispatch-s/structured.jsonl" in names
        assert "dispatches/dispatch-p/plain.log" in names
        assert "dispatches/dispatch-m/plain.log" not in names
        assert "dispatches/dispatch-x/structured.jsonl" not in names

        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        assert manifest["batch_id"] == "batch-1"
        assert manifest["ticket"] == "#1622"
        assert manifest["batch_state"] == "active"
        assert manifest["batch_created_at"] == "2026-12-25T10:00:00Z"
        by_id = {entry["dispatch_id"]: entry for entry in manifest["dispatches"]}
        assert by_id["dispatch-s"]["status"] == "included"
        assert by_id["dispatch-p"]["status"] == "included"
        assert by_id["dispatch-m"]["status"] == "missing"
        assert by_id["dispatch-x"]["status"] == "outside_storage"

        structured = zf.read("dispatches/dispatch-s/structured.jsonl").decode("utf-8")
        assert "sk-supersecret12345" not in structured
        assert "<redacted>" in structured
        assert len(structured) > 9200

        plain = zf.read("dispatches/dispatch-p/plain.log").decode("utf-8")
        assert "ghp_deadbeef999999" not in plain
        assert "<redacted>" in plain

        for name in names:
            assert "MUST_NOT_LEAK" not in zf.read(name).decode(
                "utf-8", errors="replace"
            )


def test_batch_logs_zip_accepts_same_origin_cookie_without_origin_header(
    tmp_path: Path,
) -> None:
    _seed_batch(tmp_path)
    app = create_app(_runtime(tmp_path))

    status, _, _ = asyncio.run(
        _http_get(
            app,
            "/api/batches/batch-1/logs.zip",
            headers=[
                (b"host", f"127.0.0.1:{PORT}".encode()),
                (b"cookie", f"console_token_{PORT}={TOKEN}".encode()),
            ],
        )
    )
    assert status == 200

    cross_site, _, _ = asyncio.run(
        _http_get(
            app,
            "/api/batches/batch-1/logs.zip",
            headers=[
                (b"host", f"127.0.0.1:{PORT}".encode()),
                (b"cookie", f"console_token_{PORT}={TOKEN}".encode()),
                (b"sec-fetch-site", b"cross-site"),
            ],
        )
    )
    assert cross_site == 401


def test_batch_logs_zip_error_statuses_and_query_rejection(tmp_path: Path) -> None:
    _seed_batch(tmp_path)
    app = create_app(_runtime(tmp_path))

    unauth, _, _ = asyncio.run(
        _http_get(
            app,
            "/api/batches/batch-1/logs.zip",
            headers=[(b"host", f"127.0.0.1:{PORT}".encode())],
        )
    )
    assert unauth == 401

    invalid, _, _ = asyncio.run(_http_get(app, "/api/batches/bad.id!/logs.zip"))
    assert invalid == 400

    missing, _, _ = asyncio.run(_http_get(app, "/api/batches/no-such-batch/logs.zip"))
    assert missing == 404

    with_query, _, _ = asyncio.run(
        _http_get(app, "/api/batches/batch-1/logs.zip", query=b"foo=bar")
    )
    assert with_query == 404

    def _fail(_repo: Path, _batch_id: str) -> None:
        raise BatchLogLedgerUnavailable("store down")

    unavailable_app = create_app(
        _runtime(tmp_path, batch_logs=BatchLogsQuery(tmp_path, _fail))  # type: ignore[arg-type]
    )
    unavailable, _, _ = asyncio.run(
        _http_get(unavailable_app, "/api/batches/batch-1/logs.zip")
    )
    assert unavailable == 503
