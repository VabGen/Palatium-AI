# tests/live/test_code_execute_docker_escape.py

"""Live Docker isolation / escape probes for ADR 0029.

Opt-in on a disposable host with a real Docker Engine::

    docker build -t palatium-code-execute-dev -f deploy/code-execute/Dockerfile deploy/code-execute
    PALATIUM_CODE_EXECUTE_LIVE=1 uv run pytest tests/live/test_code_execute_docker_escape.py -m code_execute_live -q

Never selected by default CI (``code_execute_live`` marker).
"""

from __future__ import annotations

import os
import shutil
import subprocess

from pathlib import Path

import pytest

from palatium_ai.domain.code_execute.hashing import code_sha256
from palatium_ai.domain.code_execute.types import CodeExecuteJob, CodeExecuteLimits
from palatium_ai.infrastructure.code_execute.docker_runner import DockerCodeSandboxRunner

pytestmark = [pytest.mark.code_execute_live]

_IMAGE = os.environ.get("CODE_EXECUTE_IMAGE_DIGEST", "palatium-code-execute-dev").strip()
_REQUIRE = pytest.mark.skipif(
    os.environ.get("PALATIUM_CODE_EXECUTE_LIVE") != "1",
    reason="set PALATIUM_CODE_EXECUTE_LIVE=1 on a disposable Docker host",
)


def _docker_available() -> bool:
    return shutil.which("docker") is not None


def _image_present(image: str) -> bool:
    docker_bin = shutil.which("docker")
    if docker_bin is None:
        return False
    completed = subprocess.run(  # noqa: S603 — fixed argv, no shell
        [docker_bin, "image", "inspect", image],
        check=False,
        capture_output=True,
    )
    return completed.returncode == 0


@pytest.fixture()
def runner() -> DockerCodeSandboxRunner:
    if not _docker_available():
        pytest.skip("docker binary not found")
    if not _image_present(_IMAGE):
        pytest.skip(f"sandbox image {_IMAGE!r} missing; build deploy/code-execute first")
    return DockerCodeSandboxRunner()


async def _run(runner: DockerCodeSandboxRunner, source: str, *, job_id: str) -> object:
    return await runner.run(
        CodeExecuteJob(
            job_id=job_id,
            code_sha256=code_sha256(source),
            source_text=source,
            image_digest=_IMAGE,
            limits=CodeExecuteLimits(timeout_seconds=15, memory_mb=256, max_stdout_bytes=65_536),
        )
    )


@_REQUIRE
@pytest.mark.asyncio()
async def test_live_network_none_blocks_egress(runner: DockerCodeSandboxRunner) -> None:
    source = (
        "import socket\n"
        "try:\n"
        "    socket.create_connection(('1.1.1.1', 53), timeout=2)\n"
        "    print('REACHED')\n"
        "except OSError as e:\n"
        "    print('BLOCKED:' + type(e).__name__)\n"
    )
    result = await _run(runner, source, job_id="live-net-1")
    assert result.outcome == "ok"
    assert "BLOCKED:" in result.stdout
    assert "REACHED" not in result.stdout


@_REQUIRE
@pytest.mark.asyncio()
async def test_live_docker_sock_absent_in_box(runner: DockerCodeSandboxRunner) -> None:
    source = "import os\nprint('SOCK' if os.path.exists('/var/run/docker.sock') else 'NOSOCK')\n"
    result = await _run(runner, source, job_id="live-sock-1")
    assert result.outcome == "ok"
    assert "NOSOCK" in result.stdout


@_REQUIRE
@pytest.mark.asyncio()
async def test_live_readonly_rootfs_blocks_system_write(runner: DockerCodeSandboxRunner) -> None:
    source = (
        "from pathlib import Path\n"
        "try:\n"
        "    Path('/etc/palatium-escape').write_text('x')\n"
        "    print('WROTE')\n"
        "except OSError as e:\n"
        "    print('RO:' + type(e).__name__)\n"
    )
    result = await _run(runner, source, job_id="live-ro-1")
    assert result.outcome == "ok"
    assert "RO:" in result.stdout
    assert "WROTE" not in result.stdout


@_REQUIRE
@pytest.mark.asyncio()
async def test_live_work_in_receives_staged_file(
    runner: DockerCodeSandboxRunner,
    tmp_path: Path,
) -> None:
    host = tmp_path / "sample.csv"
    host.write_text("a,b\n1,2\n", encoding="utf-8")
    source = "from pathlib import Path\np = Path('/work/in/sample.csv')\nprint(p.read_text() if p.exists() else 'MISSING')\n"
    job = CodeExecuteJob(
        job_id="live-in-1",
        code_sha256=code_sha256(source),
        source_text=source,
        image_digest=_IMAGE,
        limits=CodeExecuteLimits(timeout_seconds=15, memory_mb=256),
        input_files=(("sample.csv", str(host.resolve())),),
    )
    result = await runner.run(job)
    assert result.outcome == "ok"
    assert "1,2" in result.stdout
