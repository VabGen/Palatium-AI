# src/palatium_ai/infrastructure/code_execute/docker_runner.py

"""One-shot Docker runner (ADR 0029). Never mounts docker.sock into the job box.

When the API itself runs in Compose, host bind-mounts of API-tmp paths are invisible
to the Engine — source is therefore passed as base64 env (no script bind).
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import tarfile
import time

from pathlib import Path
from typing import Any

import httpx

from palatium_ai.core.logging import get_logger
from palatium_ai.domain.code_execute.isolation import docker_create_kwargs
from palatium_ai.domain.code_execute.types import (
    CodeExecuteJob,
    CodeExecuteOutcome,
    CodeExecuteResult,
)

logger = get_logger(__name__)

_ENGINE_BASE = "http://docker"
_DEFAULT_SOCK = "/var/run/docker.sock"
_API_VERSION = "v1.44"
# Inline loader: avoids bind-mounting API-container paths into the job box.
_LOADER = "import base64,os; exec(base64.b64decode(os.environ['PALATIUM_CODE_B64']).decode('utf-8'), {'__name__': '__main__'})"
# When inputs must be injected via put_archive (nested Engine), wait for /work/.ready.
_WAIT_LOADER = (
    "import base64,os,time;"
    "t0=time.time();"
    "ready='/work/.ready';"
    "while not os.path.exists(ready):"
    " time.sleep(0.05);"
    " if time.time()-t0>60: raise SystemExit('input staging timeout');"
    "exec(base64.b64decode(os.environ['PALATIUM_CODE_B64']).decode('utf-8'),"
    "{'__name__': '__main__'})"
)


class DockerCodeSandboxRunner:
    """Spawn an isolated one-shot container; hard wall-clock kill."""

    def __init__(
        self,
        *,
        docker_bin: str = "docker",
        docker_sock: str = _DEFAULT_SOCK,
    ) -> None:
        self._docker_bin = docker_bin
        self._docker_sock = docker_sock

    async def run(self, job: CodeExecuteJob) -> CodeExecuteResult:
        started = time.perf_counter()
        has_inputs = bool(job.input_files)
        # CLI can bind host paths; Engine (API-in-compose) injects via put_archive instead.
        binds = tuple(f"{host}:/work/in/{name}:ro" for name, host in job.input_files) if has_inputs else ()
        try:
            spec = docker_create_kwargs(
                image=job.image_digest,
                limits=job.limits,
                binds=binds,
                command=("python", "-c", _WAIT_LOADER if has_inputs else _LOADER),
            )
        except ValueError as exc:
            return CodeExecuteResult(
                job_id=job.job_id,
                outcome="denied",
                duration_ms=0,
                image_digest=job.image_digest,
                denied_reason=str(exc)[:256],
            )

        code_b64 = base64.b64encode(job.source_text.encode("utf-8")).decode("ascii")
        env = dict(spec.get("environment") or {})
        env["PALATIUM_CODE_B64"] = code_b64
        spec = {**spec, "environment": env}

        # Prefer Engine API over CLI when the socket is available (Compose `make up`).
        # Windows hosts have no AF_UNIX → AttributeError; fall back to ``docker`` CLI.
        try:
            if not await asyncio.to_thread(Path(self._docker_sock).exists):
                raise FileNotFoundError(self._docker_sock)
            return await self._run_via_engine(job=job, spec=spec, started=started)
        except FileNotFoundError:
            logger.info("code_execute.engine_socket_missing", sock=self._docker_sock)
        except (
            AttributeError,
            httpx.HTTPError,
            OSError,
            json.JSONDecodeError,
            KeyError,
            TypeError,
            ValueError,
        ) as exc:
            logger.warning(
                "code_execute.engine_fallback_cli",
                error=type(exc).__name__,
                detail=str(exc)[:200],
            )

        # CLI path: no wait marker needed when binds already expose /work/in.
        if has_inputs:
            cli_spec = {
                **spec,
                "command": ["python", "-c", _LOADER],
            }
            return await self._run_via_cli(job=job, spec=cli_spec, started=started)
        return await self._run_via_cli(job=job, spec=spec, started=started)

    async def _run_via_engine(
        self,
        *,
        job: CodeExecuteJob,
        spec: dict[str, Any],
        started: float,
    ) -> CodeExecuteResult:
        transport = httpx.AsyncHTTPTransport(uds=self._docker_sock)
        timeout = httpx.Timeout(job.limits.timeout_seconds + 5.0, connect=5.0)
        async with httpx.AsyncClient(
            transport=transport,
            base_url=_ENGINE_BASE,
            timeout=timeout,
        ) as client:
            # Nested Engine cannot see API-tmp bind sources — drop binds and inject via archive.
            engine_spec = spec
            if job.input_files:
                host = dict(spec.get("host_config") or {})
                host["Binds"] = []
                engine_spec = {**spec, "host_config": host, "command": ["python", "-c", _WAIT_LOADER]}
            create_body = _engine_create_body(engine_spec)
            create = await client.post(
                f"/{_API_VERSION}/containers/create",
                params={"name": f"palatium-ce-{job.job_id}"[:63]},
                json=create_body,
            )
            if create.status_code >= 400:
                return CodeExecuteResult(
                    job_id=job.job_id,
                    outcome="error",
                    duration_ms=_elapsed_ms(started),
                    stderr=create.text[: job.limits.max_stdout_bytes],
                    image_digest=job.image_digest,
                )
            container_id = str(create.json().get("Id") or "")
            if not container_id:
                return CodeExecuteResult(
                    job_id=job.job_id,
                    outcome="error",
                    duration_ms=_elapsed_ms(started),
                    stderr="engine create returned no Id",
                    image_digest=job.image_digest,
                )
            try:
                start = await client.post(f"/{_API_VERSION}/containers/{container_id}/start")
                if start.status_code >= 400:
                    return CodeExecuteResult(
                        job_id=job.job_id,
                        outcome="error",
                        duration_ms=_elapsed_ms(started),
                        stderr=start.text[: job.limits.max_stdout_bytes],
                        image_digest=job.image_digest,
                    )
                if job.input_files:
                    inject = await _inject_inputs_via_archive(
                        client,
                        container_id=container_id,
                        input_files=job.input_files,
                        max_stdout_bytes=job.limits.max_stdout_bytes,
                    )
                    if inject is not None:
                        return CodeExecuteResult(
                            job_id=job.job_id,
                            outcome="error",
                            duration_ms=_elapsed_ms(started),
                            stderr=inject,
                            image_digest=job.image_digest,
                        )
                try:
                    wait = await client.post(
                        f"/{_API_VERSION}/containers/{container_id}/wait",
                        timeout=httpx.Timeout(float(job.limits.timeout_seconds), connect=5.0),
                    )
                except httpx.TimeoutException:
                    await client.post(f"/{_API_VERSION}/containers/{container_id}/kill")
                    return CodeExecuteResult(
                        job_id=job.job_id,
                        outcome="timeout",
                        duration_ms=_elapsed_ms(started),
                        image_digest=job.image_digest,
                    )
                exit_code = int((wait.json() or {}).get("StatusCode", -1))
                logs = await client.get(
                    f"/{_API_VERSION}/containers/{container_id}/logs",
                    params={"stdout": "true", "stderr": "true", "timestamps": "false"},
                )
                stdout, stderr = _split_docker_logs(logs.content, max_bytes=job.limits.max_stdout_bytes)
                outcome = _outcome_from_exit(exit_code)
                return CodeExecuteResult(
                    job_id=job.job_id,
                    outcome=outcome,
                    exit_code=exit_code,
                    duration_ms=_elapsed_ms(started),
                    stdout=stdout,
                    stderr=stderr,
                    image_digest=job.image_digest,
                )
            finally:
                try:
                    await client.delete(
                        f"/{_API_VERSION}/containers/{container_id}",
                        params={"force": "true"},
                    )
                except Exception:  # noqa: BLE001  # best-effort remove; job outcome already decided
                    logger.debug("code_execute.container_delete_failed", container_id=container_id[:12])

    async def _run_via_cli(
        self,
        *,
        job: CodeExecuteJob,
        spec: dict[str, Any],
        started: float,
    ) -> CodeExecuteResult:
        cmd = self._build_cli(job=job, spec=spec)
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError:
            return CodeExecuteResult(
                job_id=job.job_id,
                outcome="error",
                duration_ms=_elapsed_ms(started),
                stderr="docker binary not found and engine socket unavailable",
                image_digest=job.image_digest,
            )
        try:
            stdout_b, stderr_b = await asyncio.wait_for(
                proc.communicate(),
                timeout=float(job.limits.timeout_seconds),
            )
        except TimeoutError:
            proc.kill()
            await proc.wait()
            return CodeExecuteResult(
                job_id=job.job_id,
                outcome="timeout",
                duration_ms=_elapsed_ms(started),
                image_digest=job.image_digest,
            )
        stdout = _clip(stdout_b.decode("utf-8", errors="replace"), job.limits.max_stdout_bytes)
        stderr = _clip(stderr_b.decode("utf-8", errors="replace"), job.limits.max_stdout_bytes)
        exit_code = proc.returncode if proc.returncode is not None else -1
        return CodeExecuteResult(
            job_id=job.job_id,
            outcome=_outcome_from_exit(exit_code),
            exit_code=exit_code,
            duration_ms=_elapsed_ms(started),
            stdout=stdout,
            stderr=stderr,
            image_digest=job.image_digest,
        )

    def _build_cli(self, *, job: CodeExecuteJob, spec: dict[str, Any]) -> list[str]:
        env_raw = spec.get("environment") or {}
        host_raw = spec.get("host_config") or {}
        if not isinstance(env_raw, dict) or not isinstance(host_raw, dict):
            msg = "invalid docker create spec"
            raise TypeError(msg)
        binds = tuple(str(b) for b in (host_raw.get("Binds") or []))
        cmd = [
            self._docker_bin,
            "run",
            "--rm",
            "--network",
            "none",
            "--read-only",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges:true",
            "--user",
            "65534:65534",
            "--memory",
            f"{job.limits.memory_mb}m",
            "--memory-swap",
            f"{job.limits.memory_mb}m",
            "--cpus",
            str(job.limits.cpus),
            "--pids-limit",
            str(job.limits.pids_limit),
            "--tmpfs",
            "/work:size=64m,mode=1777",
            "--tmpfs",
            "/tmp:size=16m,mode=1777",  # noqa: S108 — sandbox tmpfs size-cap, not host /tmp
            "-w",
            "/work",
        ]
        for key, value in env_raw.items():
            cmd.extend(["-e", f"{key}={value}"])
        for bind in binds:
            if "docker.sock" in bind:
                msg = "docker.sock bind is forbidden"
                raise ValueError(msg)
            cmd.extend(["-v", bind])
        cmd.extend([job.image_digest, "python", "-c", _LOADER])
        return cmd


def _engine_create_body(spec: dict[str, Any]) -> dict[str, Any]:
    host = dict(spec.get("host_config") or {})
    env = spec.get("environment") or {}
    if not isinstance(env, dict):
        msg = "invalid docker environment spec"
        raise TypeError(msg)
    return {
        "Image": spec["image"],
        "Cmd": list(spec.get("command") or ["python", "-c", _LOADER]),
        "User": spec.get("user") or "65534:65534",
        "WorkingDir": spec.get("working_dir") or "/work",
        "Env": [f"{k}={v}" for k, v in env.items()],
        "NetworkDisabled": True,
        "HostConfig": host,
    }


def _outcome_from_exit(exit_code: int) -> CodeExecuteOutcome:
    if exit_code == 0:
        return "ok"
    if exit_code == 137:
        return "oom"
    if exit_code < 0:
        return "killed"
    return "error"


def _elapsed_ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)


def _clip(text: str, max_bytes: int) -> str:
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text
    return raw[:max_bytes].decode("utf-8", errors="ignore")


def _split_docker_logs(raw: bytes, *, max_bytes: int) -> tuple[str, str]:
    """Decode multiplexed Docker log frames (stdout/stderr headers) into text streams."""
    stdout_parts: list[bytes] = []
    stderr_parts: list[bytes] = []
    offset = 0
    while offset + 8 <= len(raw):
        stream = raw[offset]
        size = int.from_bytes(raw[offset + 4 : offset + 8], "big")
        offset += 8
        chunk = raw[offset : offset + size]
        offset += size
        if stream == 1:
            stdout_parts.append(chunk)
        elif stream == 2:
            stderr_parts.append(chunk)
        else:
            stdout_parts.append(chunk)
    if not stdout_parts and not stderr_parts and raw:
        # Non-multiplexed fallback (tty / some engines).
        return _clip(raw.decode("utf-8", errors="replace"), max_bytes), ""
    stdout = _clip(b"".join(stdout_parts).decode("utf-8", errors="replace"), max_bytes)
    stderr = _clip(b"".join(stderr_parts).decode("utf-8", errors="replace"), max_bytes)
    return stdout, stderr


async def _inject_inputs_via_archive(
    client: httpx.AsyncClient,
    *,
    container_id: str,
    input_files: tuple[tuple[str, str], ...],
    max_stdout_bytes: int,
) -> str | None:
    """Copy staged host files into the running box ``/work/in`` then touch ``/work/.ready``.

    Returns an error stderr snippet on failure, or ``None`` on success.
    """
    for name, host_path in input_files:
        basename = Path(name).name
        if not basename or basename in {".", ".."}:
            return "invalid staged input name"
        try:
            data = await asyncio.to_thread(Path(host_path).read_bytes)
        except OSError as exc:
            return f"failed to read staged input: {exc}"[:max_stdout_bytes]
        archive = _tar_member(basename, data)
        put = await client.put(
            f"/{_API_VERSION}/containers/{container_id}/archive",
            params={"path": "/work/in"},
            content=archive,
            headers={"Content-Type": "application/x-tar"},
        )
        if put.status_code >= 400:
            return put.text[:max_stdout_bytes] or "put_archive /work/in failed"
    ready = _tar_member(".ready", b"1")
    ready_put = await client.put(
        f"/{_API_VERSION}/containers/{container_id}/archive",
        params={"path": "/work"},
        content=ready,
        headers={"Content-Type": "application/x-tar"},
    )
    if ready_put.status_code >= 400:
        return ready_put.text[:max_stdout_bytes] or "put_archive .ready failed"
    return None


def _tar_member(name: str, data: bytes) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        info = tarfile.TarInfo(name=name)
        info.size = len(data)
        info.mode = 0o644
        info.mtime = int(time.time())
        tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()
