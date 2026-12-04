# src/palatium_ai/domain/code_execute/isolation.py

"""Fail-closed container create spec for one-shot Python sandbox (ADR 0029)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from palatium_ai.domain.code_execute.types import CodeExecuteLimits


class SandboxIsolationSpec(BaseModel):
    """Declarative isolation flags — runner must apply every field."""

    model_config = ConfigDict(frozen=True)

    network_mode: str = "none"
    read_only_rootfs: bool = True
    cap_drop: tuple[str, ...] = ("ALL",)
    security_opt: tuple[str, ...] = ("no-new-privileges:true",)
    work_tmpfs_path: str = "/work"
    work_tmpfs_size_mb: int = Field(default=64, ge=8, le=512)
    user: str = "65534:65534"
    #: Forbidden mounts / env — contract tests assert absence.
    forbid_docker_sock: bool = True
    forbid_host_secrets_env: bool = True


DEFAULT_ISOLATION = SandboxIsolationSpec()


def docker_create_kwargs(
    *,
    image: str,
    limits: CodeExecuteLimits,
    isolation: SandboxIsolationSpec = DEFAULT_ISOLATION,
    binds: tuple[str, ...] = (),
    command: tuple[str, ...] = ("python", "/work/main.py"),
) -> dict[str, Any]:
    """Build kwargs for a Docker Engine create call (no docker.sock bind allowed)."""
    if any("docker.sock" in bind for bind in binds):
        msg = "docker.sock bind is forbidden"
        raise ValueError(msg)
    memory_bytes = limits.memory_mb * 1024 * 1024
    tmpfs = {
        isolation.work_tmpfs_path: f"size={isolation.work_tmpfs_size_mb}m,mode=1777",
        "/tmp": "size=16m,mode=1777",  # noqa: S108 — sandbox tmpfs size-cap, not host /tmp
    }
    return {
        "image": image,
        "command": list(command),
        "network_mode": isolation.network_mode,
        "user": isolation.user,
        "read_only": isolation.read_only_rootfs,
        "cap_drop": list(isolation.cap_drop),
        "security_opt": list(isolation.security_opt),
        "host_config": {
            "Memory": memory_bytes,
            "MemorySwap": memory_bytes,
            "NanoCpus": int(limits.cpus * 1_000_000_000),
            "PidsLimit": limits.pids_limit,
            "NetworkMode": isolation.network_mode,
            "ReadonlyRootfs": isolation.read_only_rootfs,
            "CapDrop": list(isolation.cap_drop),
            "SecurityOpt": list(isolation.security_opt),
            "Tmpfs": tmpfs,
            "Binds": list(binds),
            "AutoRemove": True,
        },
        "environment": {
            "HOME": isolation.work_tmpfs_path,
            "LANG": "C.UTF-8",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONUNBUFFERED": "1",
        },
        "working_dir": isolation.work_tmpfs_path,
    }
