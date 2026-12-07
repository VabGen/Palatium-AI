# tests/unit/test_skills_api.py

"""Skills API: the browser reads the catalog the agent reads, not a mock list."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from fastapi import FastAPI
from fastapi.testclient import TestClient

from palatium_ai.domain.skills.types import (
    SkillDetail,
    SkillFile,
    SkillFileContent,
    SkillReference,
    SkillSummary,
)
from palatium_ai.presentation.api.routers import skills
from palatium_ai.presentation.security.principal import AuthPrincipal

_SUMMARIES = (
    SkillSummary(
        name="meeting-minutes",
        description="Minutes are the record of decisions.",
        version="1.0.1",
        has_reference=False,
        category="planning",
    ),
    SkillSummary(
        name="answer-formatting",
        description="Shape the answer for the medium.",
        version="1.1.1",
        has_reference=True,
        category="documents",
    ),
)


class _FakeCatalog:
    """Minimal SkillCatalogPort: no filesystem, no cache — only the read methods."""

    def __init__(self) -> None:
        self.reference_calls: list[str] = []

    def list_summaries(self) -> tuple[SkillSummary, ...]:
        return _SUMMARIES

    def get_reference(self, name: str) -> SkillReference | None:
        self.reference_calls.append(name)
        if name != "answer-formatting":
            return None
        return SkillReference(
            name=name,
            kind="reference",
            content="# Agent body\n",
            truncated=False,
            path="reference.md",
        )

    def get_detail(self, name: str) -> SkillDetail | None:
        if name != "answer-formatting":
            return None
        return SkillDetail(
            name=name,
            description="Shape the answer for the medium.",
            version="1.1.1",
            category="documents",
            files=(
                SkillFile(path="SKILL.md", size=120),
                SkillFile(path="reference.md", size=12),
            ),
        )

    def read_file(self, name: str, path: str) -> SkillFileContent | None:
        if name != "answer-formatting":
            return None
        if path == "SKILL.md":
            return SkillFileContent(path=path, content="---\nname: answer-formatting\n---\n# Skill\n", truncated=False)
        if path == "reference.md":
            return SkillFileContent(path=path, content="# Reference\n", truncated=False)
        return None

    def format_catalog(
        self,
        *,
        max_chars: int,
        query: str = "",
        exclude: frozenset[str] = frozenset(),
    ) -> str:
        return ""


class _FakeWorkspace:
    """Minimal SkillWorkspacePort: in-memory opt-outs, same contract as Postgres."""

    def __init__(self) -> None:
        self.disabled: set[str] = set()
        self.calls: list[tuple[str, str | None, str, bool]] = []

    async def disabled_names(self, *, user_id: str, org_id: str | None = None) -> frozenset[str]:
        return frozenset(self.disabled)

    async def set_disabled(
        self,
        *,
        user_id: str,
        org_id: str | None = None,
        name: str,
        disabled: bool,
    ) -> None:
        self.calls.append((user_id, org_id, name, disabled))
        if disabled:
            self.disabled.add(name)
        else:
            self.disabled.discard(name)


@pytest.fixture()
def skills_client(monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, _FakeCatalog, _FakeWorkspace]:
    app = FastAPI()
    app.include_router(skills.router, prefix="/api/skills")
    app.state.settings = SimpleNamespace(
        skills=SimpleNamespace(draft_max_files=3, draft_max_file_bytes=1024),
    )
    catalog = _FakeCatalog()
    workspace = _FakeWorkspace()
    monkeypatch.setattr(
        skills,
        "get_app_resources",
        lambda _app: SimpleNamespace(
            skill_catalog=catalog,
            skill_workspace=workspace,
            attachment_ports=None,
        ),
    )
    monkeypatch.setattr(
        skills,
        "get_principal",
        lambda _req: AuthPrincipal(subject="user-1", org_id="org-1", roles=frozenset({"user"})),
    )
    return TestClient(app), catalog, workspace


def test_list_returns_every_card_with_its_declared_area(
    skills_client: tuple[TestClient, _FakeCatalog],
) -> None:
    client, _catalog, _workspace = skills_client

    response = client.get("/api/skills/")

    assert response.status_code == 200
    payload = response.json()
    assert payload["count"] == len(_SUMMARIES)
    first, second = payload["items"]
    assert first["name"] == "meeting-minutes"
    assert first["category"] == "planning"
    assert second["has_reference"] is True
    assert second["category"] == "documents"
    assert payload["categories"][0] == "documents"


def test_list_respects_pagination_bounds(skills_client: tuple[TestClient, _FakeCatalog]) -> None:
    client, _catalog, _workspace = skills_client

    response = client.get("/api/skills/", params={"limit": 1, "offset": 1})

    payload = response.json()
    assert payload["count"] == len(_SUMMARIES)
    assert [item["name"] for item in payload["items"]] == ["answer-formatting"]


def test_reference_returns_body(skills_client: tuple[TestClient, _FakeCatalog]) -> None:
    client, catalog, _workspace = skills_client

    response = client.get("/api/skills/answer-formatting")

    assert response.status_code == 200
    payload = response.json()
    assert payload["kind"] == "reference"
    # The tree's selected row must be the file the body actually came from.
    assert payload["path"] == "reference.md"
    # The UI gets the stored file, not the agent's frontmatter-stripped body.
    assert payload["content"] == "# Reference\n"
    assert [item["path"] for item in payload["files"]] == ["SKILL.md", "reference.md"]
    assert catalog.reference_calls == ["answer-formatting"]


def test_listed_file_is_readable(skills_client: tuple[TestClient, _FakeCatalog]) -> None:
    client, _catalog, _workspace = skills_client

    response = client.get("/api/skills/answer-formatting/files/SKILL.md")

    assert response.status_code == 200
    assert response.json() == {
        "path": "SKILL.md",
        "content": "---\nname: answer-formatting\n---\n# Skill\n",
        "truncated": False,
    }


@pytest.mark.parametrize(
    "path",
    ("..%2F..%2Fetc%2Fpasswd", "SKILL.md%2F..", "modules%2Fx.md"),
)
def test_unlisted_or_traversal_file_is_404(
    skills_client: tuple[TestClient, _FakeCatalog],
    path: str,
) -> None:
    client, _catalog, _workspace = skills_client

    response = client.get(f"/api/skills/answer-formatting/files/{path}")

    assert response.status_code == 404


def test_unknown_skill_is_404(skills_client: tuple[TestClient, _FakeCatalog, _FakeWorkspace]) -> None:
    client, _catalog, _workspace = skills_client

    response = client.get("/api/skills/does-not-exist")

    assert response.status_code == 404


def test_removed_skill_stays_listed_but_marked_not_installed(
    skills_client: tuple[TestClient, _FakeCatalog, _FakeWorkspace],
) -> None:
    client, _catalog, workspace = skills_client
    workspace.disabled.add("meeting-minutes")

    payload = client.get("/api/skills/").json()

    flags = {item["name"]: item["installed"] for item in payload["items"]}
    # Kimi parity: "Добавлено" is a filter over the same catalog, not a second list.
    assert flags == {"meeting-minutes": False, "answer-formatting": True}


def test_put_state_removes_and_restores_for_the_caller(
    skills_client: tuple[TestClient, _FakeCatalog, _FakeWorkspace],
) -> None:
    client, _catalog, workspace = skills_client

    removed = client.put("/api/skills/meeting-minutes/state", json={"installed": False})
    assert removed.status_code == 200
    assert removed.json() == {"name": "meeting-minutes", "installed": False}
    assert workspace.calls == [("user-1", "org-1", "meeting-minutes", True)]

    restored = client.put("/api/skills/meeting-minutes/state", json={"installed": True})
    assert restored.json() == {"name": "meeting-minutes", "installed": True}
    assert workspace.calls[-1] == ("user-1", "org-1", "meeting-minutes", False)
    assert workspace.disabled == set()


def test_put_state_rejects_a_name_outside_the_catalog(
    skills_client: tuple[TestClient, _FakeCatalog, _FakeWorkspace],
) -> None:
    client, _catalog, workspace = skills_client

    response = client.put("/api/skills/invented-skill/state", json={"installed": False})

    # A row for a name we cannot load would filter nothing and lie about the page.
    assert response.status_code == 404
    assert workspace.calls == []


def test_unwired_workspace_keeps_the_list_readable(monkeypatch: pytest.MonkeyPatch) -> None:
    app = FastAPI()
    app.include_router(skills.router, prefix="/api/skills")
    app.state.settings = SimpleNamespace(
        skills=SimpleNamespace(draft_max_files=3, draft_max_file_bytes=1024),
    )
    monkeypatch.setattr(
        skills,
        "get_app_resources",
        lambda _app: SimpleNamespace(skill_catalog=_FakeCatalog(), skill_workspace=None, attachment_ports=None),
    )
    monkeypatch.setattr(
        skills,
        "get_principal",
        lambda _req: AuthPrincipal(subject="user-1", org_id=None, roles=frozenset({"user"})),
    )
    client = TestClient(app)

    listed = client.get("/api/skills/")
    assert listed.status_code == 200
    assert all(item["installed"] for item in listed.json()["items"])

    switched = client.put("/api/skills/meeting-minutes/state", json={"installed": False})
    assert switched.status_code == 503


def test_unwired_catalog_is_503(monkeypatch: pytest.MonkeyPatch) -> None:
    app = FastAPI()
    app.include_router(skills.router, prefix="/api/skills")
    app.state.settings = SimpleNamespace(
        skills=SimpleNamespace(draft_max_files=3, draft_max_file_bytes=1024),
    )
    monkeypatch.setattr(
        skills,
        "get_app_resources",
        lambda _app: SimpleNamespace(skill_catalog=None, skill_workspace=None, attachment_ports=None),
    )
    monkeypatch.setattr(
        skills,
        "get_principal",
        lambda _req: AuthPrincipal(subject="user-1", org_id=None, roles=frozenset({"user"})),
    )

    response = TestClient(app).get("/api/skills/")

    assert response.status_code == 503
