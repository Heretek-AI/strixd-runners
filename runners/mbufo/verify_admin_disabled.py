#!/usr/bin/env python3
"""Fail-closed security check for the patched MBufo runner build.

MBufo always mounts /admin* on the serving port; its fork default has web
auth disabled and /admin/update/apply executes scripts/mbufo_self_update.sh.
strixd's gateway does not forward client Authorization upstream, so an
unpatched MBufo must never be exposed. build.sh and the runner Dockerfile
build MBufo with -DMBUFO_DISABLE_ADMIN=ON and run this script from the
runner root (for example /opt/strixd/runners/mbufo or a --bin-dir stage):

  * launch the runner's bin/mbufo on an ephemeral 127.0.0.1 port with no
    model/config
  * assert every admin/UI/self-update route returns HTTP 404
  * assert the inference surface (/health, /v1/models, /ready) still works
  * terminate the process and fail if anything leaked

Exit 0 on success; exit 1 with a concise diagnostic on any exposure.
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

LOOPBACK_HOST = "127.0.0.1"
RUNNER_BINARY_RELATIVE = Path("bin") / "mbufo"

ADMIN_ROUTES = (
    ("GET", "/"),
    ("GET", "/admin"),
    ("GET", "/admin/"),
    ("GET", "/admin/ui"),
    ("GET", "/admin/models"),
    ("GET", "/admin/catalog"),
    ("GET", "/admin/model-mapping"),
    ("GET", "/admin/npu/status"),
    ("GET", "/admin/settings"),
    ("GET", "/admin/update/check"),
    ("GET", "/admin/update/status"),
    ("GET", "/admin/auth/status"),
    ("POST", "/admin/update/apply"),
    ("POST", "/admin/download"),
    ("POST", "/admin/load"),
    ("POST", "/admin/eject"),
    ("POST", "/admin/server/restart"),
)


class AdminExposureError(RuntimeError):
    """Raised when an admin/UI/self-update route is not fail-closed."""


@dataclass
class Response:
    status: int
    body: bytes


def request(
    host: str,
    port: int,
    method: str,
    path: str,
    *,
    timeout: float = 3.0,
    body: bytes | None = None,
) -> Response:
    if host != LOOPBACK_HOST:
        raise ValueError(f"only {LOOPBACK_HOST} is permitted, got {host!r}")
    connection = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        headers = {"Connection": "close"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        payload = response.read(4096)
        return Response(status=response.status, body=payload)
    finally:
        connection.close()


def verify_routes(host: str, port: int) -> list[tuple[str, str, int]]:
    """Return checked admin routes; raise if any admin route is not 404."""
    checked: list[tuple[str, str, int]] = []
    failures: list[str] = []
    for method, path in ADMIN_ROUTES:
        body = b"{}" if method == "POST" else None
        response = request(host, port, method, path, body=body)
        checked.append((method, path, response.status))
        if response.status != 404:
            snippet = response.body[:160].decode("utf-8", "replace")
            failures.append(
                f"{method} {path} returned HTTP {response.status} "
                f"(expected 404); body={snippet!r}"
            )
    if failures:
        raise AdminExposureError("; ".join(failures))
    return checked


def verify_inference_surface(host: str, port: int) -> None:
    health = request(host, port, "GET", "/health")
    if health.status != 200:
        raise AdminExposureError(
            f"GET /health returned HTTP {health.status} (expected 200)"
        )
    models = request(host, port, "GET", "/v1/models")
    if models.status != 200:
        raise AdminExposureError(
            f"GET /v1/models returned HTTP {models.status} (expected 200)"
        )
    try:
        parsed = json.loads(models.body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AdminExposureError(f"GET /v1/models is not valid JSON: {exc}") from exc
    if not isinstance(parsed, dict) or not isinstance(parsed.get("data"), list):
        raise AdminExposureError("GET /v1/models JSON lacks a data list")
    ready = request(host, port, "GET", "/ready")
    if ready.status not in (200, 503):
        raise AdminExposureError(
            f"GET /ready returned HTTP {ready.status} (expected 200 or 503)"
        )


def choose_port(host: str) -> int:
    if host != LOOPBACK_HOST:
        raise ValueError(f"only {LOOPBACK_HOST} is permitted, got {host!r}")
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return int(sock.getsockname()[1])


def _tcp_listen_inodes(port: int) -> set[str]:
    inodes: set[str] = set()
    for name in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(name, encoding="ascii") as handle:
                next(handle, None)
                for line in handle:
                    fields = line.split()
                    if len(fields) < 10 or fields[3] != "0A":
                        continue
                    try:
                        local_port = int(fields[1].rsplit(":", 1)[1], 16)
                    except (IndexError, ValueError):
                        continue
                    if local_port == port:
                        inodes.add(fields[9])
        except OSError:
            continue
    return inodes


def _pid_socket_inodes(pid: int) -> set[str]:
    inodes: set[str] = set()
    try:
        fds = os.listdir(f"/proc/{pid}/fd")
    except OSError:
        return inodes
    for fd in fds:
        try:
            target = os.readlink(f"/proc/{pid}/fd/{fd}")
        except OSError:
            continue
        if target.startswith("socket:[") and target.endswith("]"):
            inodes.add(target[len("socket:[") : -1])
    return inodes


def _owns_listener(pid: int, port: int) -> bool:
    listeners = _tcp_listen_inodes(port)
    return bool(listeners) and bool(listeners & _pid_socket_inodes(pid))


def wait_for_server(
    host: str,
    port: int,
    process: subprocess.Popen[bytes],
    timeout: float,
    stderr_path: str,
) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            detail = _read_tail(stderr_path)
            raise RuntimeError(
                f"mbufo exited before serving (rc={process.returncode}): {detail}"
            )
        try:
            response = request(host, port, "GET", "/health", timeout=1.0)
            if response.status == 200 and _owns_listener(process.pid, port):
                return
        except OSError:
            pass
        time.sleep(0.2)
    detail = _read_tail(stderr_path)
    raise RuntimeError(
        f"mbufo did not answer /health with an owned listener within {timeout}s: {detail}"
    )


def _read_tail(path: str, limit: int = 2000) -> str:
    try:
        with open(path, "rb") as handle:
            data = handle.read()
        text = data[-limit:].decode("utf-8", "replace")
        return text.strip() or "<no output>"
    except OSError:
        return "<log unavailable>"


def terminate(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is not None:
        return
    process.send_signal(signal.SIGTERM)
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def resolve_runner_binary() -> Path:
    """Resolve bin/mbufo under the current runner root with containment checks."""
    try:
        root = Path.cwd().resolve(strict=True)
        candidate = root / RUNNER_BINARY_RELATIVE
        resolved = candidate.resolve(strict=True)
    except OSError as exc:
        raise RuntimeError(
            f"runner bin/mbufo not found under {Path.cwd()}: {exc}"
        ) from exc
    if not resolved.is_relative_to(root) or resolved.name != RUNNER_BINARY_RELATIVE.name:
        raise RuntimeError(
            f"runner binary escapes or misnames the runner root: {candidate}"
        )
    if not resolved.is_file() or not os.access(resolved, os.X_OK):
        raise RuntimeError(f"runner binary is not an executable file: {candidate}")
    return resolved


def run_check(startup_timeout: float) -> list[tuple[str, str, int]]:
    binary = resolve_runner_binary()
    host = LOOPBACK_HOST
    port = choose_port(host)
    env = os.environ.copy()
    for name in (
        "MBUFO_CONFIG_FILE",
        "MBUFO_HOST",
        "MBUFO_PORT",
        "HOST",
        "PORT",
    ):
        env.pop(name, None)
    with tempfile.TemporaryDirectory(prefix="mbufo-admin-check.") as tempdir:
        log_path = os.path.join(tempdir, "server.log")
        with open(log_path, "wb") as log_handle:
            process = subprocess.Popen(
                [
                    str(binary),
                    "serve",
                    "llm",
                    "--host",
                    host,
                    "--port",
                    str(port),
                    "--sessions",
                    "1",
                ],
                stdin=subprocess.DEVNULL,
                stdout=log_handle,
                stderr=subprocess.STDOUT,
                env=env,
                cwd=tempdir,
            )
            try:
                wait_for_server(host, port, process, startup_timeout, log_path)
                checked = verify_routes(host, port)
                verify_inference_surface(host, port)
                if not _owns_listener(process.pid, port):
                    raise RuntimeError("launched mbufo no longer owns the probed listener")
                return checked
            finally:
                terminate(process)
                if process.poll() is None:
                    raise RuntimeError("mbufo process did not terminate")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--startup-timeout", type=float, default=20.0)
    args = parser.parse_args(argv)

    try:
        checked = run_check(args.startup_timeout)
    except (AdminExposureError, RuntimeError, OSError) as exc:
        print(f"ERROR: MBufo admin-disabled check failed: {exc}", file=sys.stderr)
        return 1
    print(
        "MBufo admin-disabled check OK: "
        f"{len(checked)} admin/UI/self-update routes returned 404; "
        "inference surface healthy"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
