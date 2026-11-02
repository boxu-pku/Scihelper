from __future__ import annotations

import json
from pathlib import Path
from uuid import UUID
from zipfile import ZipFile

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi.testclient import TestClient

from backend.researchapp.app import create_app
from backend.researchapp.backup import create_backup, verify_backup
from backend.researchapp.secrets import SecretStore


class EmptyKeyring:
    def get_password(self, _service, _username):
        return None

    def set_password(self, _service, _username, _password):
        return None

    def delete_password(self, _service, _username):
        return None


@pytest.fixture
def learning_client(tmp_path: Path) -> TestClient:
    client = TestClient(
        create_app(
            data_dir=tmp_path,
            secret_store=SecretStore(EmptyKeyring(), {}),
            start_worker=False,
        )
    )
    assert client.get("/api/v1/session").status_code == 200
    return client


def test_research_qa_history_is_offline_persistent_source_anchored_and_concurrent(
    learning_client: TestClient,
) -> None:
    client = learning_client
    created = client.post("/api/v1/research-qa-sessions", json={"title": "辐射诊断问答"})
    assert created.status_code == 201 and created.headers["etag"] == '"1"'
    session = created.json()
    UUID(session["id"])
    source = client.post(
        "/api/v1/entries",
        json={
            "workspace_id": None,
            "kind": "literature",
            "title": "温度反演证据",
            "content": {"summary": "证据"},
        },
    )
    assert source.status_code == 201
    asset = next(
        item
        for item in client.get("/api/v1/assets").json()
        if item["kind"] == "entry" and item["id"] == source.json()["id"]
    )
    anchor = asset["anchor"]

    assert client.post(
        f"/api/v1/research-qa-sessions/{session['id']}/messages",
        json={"role": "user", "content": "温度如何反演？"},
    ).json()["error"] == "if_match_required"
    message_response = client.post(
        f"/api/v1/research-qa-sessions/{session['id']}/messages",
        headers={"If-Match": created.headers["etag"]},
        json={"role": "user", "content": "温度如何反演？", "sourceAnchors": [anchor]},
    )
    assert message_response.status_code == 201 and message_response.headers["etag"] == '"2"'
    message = message_response.json()
    UUID(message["id"])
    assert message["sourceAnchors"] == [anchor]
    assert client.get(
        f"/api/v1/research-qa-sessions/{session['id']}/messages"
    ).json() == [message]
    # Public local writes cannot impersonate a model. A future assistant reply
    # must be created by the durable provider-job path.
    rejected = client.post(
        f"/api/v1/research-qa-sessions/{session['id']}/messages",
        headers={"If-Match": '"2"'},
        json={"role": "assistant", "content": "伪造回答"},
    )
    assert rejected.status_code == 422

    stale_delete = client.delete(
        f"/api/v1/research-qa-sessions/{session['id']}", headers={"If-Match": '"1"'}
    )
    assert stale_delete.status_code == 409 and stale_delete.json()["error"] == "stale_revision"
    deleted = client.delete(
        f"/api/v1/research-qa-sessions/{session['id']}", headers={"If-Match": '"2"'}
    )
    assert deleted.status_code == 204
    assert client.get("/api/v1/research-qa-sessions").json() == []
    trashed = client.get(
        "/api/v1/research-qa-sessions", params={"include_deleted": True}
    ).json()[0]
    assert trashed["deletedAt"] and trashed["revision"] == 3
    restored = client.post(
        f"/api/v1/research-qa-sessions/{session['id']}/restore",
        headers={"If-Match": '"3"'},
        json={},
    )
    assert restored.status_code == 200 and restored.json()["revision"] == 4


def test_question_attempts_use_explainable_local_grading_and_real_mastery_priority(
    learning_client: TestClient,
) -> None:
    client = learning_client
    path_response = client.post("/api/v1/mastery-paths", json={"title": "辐射温度"})
    path = path_response.json()
    goals = client.get(f"/api/v1/mastery-paths/{path['id']}/goals").json()
    assert len(goals) == 1 and path["nextAction"]["kind"] == "unmastered_goal"

    unanswered = client.post(
        "/api/v1/questions",
        json={
            "prompt": "第一道问题",
            "referenceAnswer": "普朗克谱拟合",
            "masteryPathId": path["id"],
        },
    ).json()
    due_question = client.post(
        "/api/v1/questions",
        json={
            "prompt": "第二道问题",
            "referenceAnswer": "响应函数标定",
            "masteryPathId": path["id"],
        },
    ).json()
    current_path = client.get("/api/v1/mastery-paths").json()[0]
    assert current_path["unansweredCount"] == 2
    assert current_path["nextAction"] == {
        "kind": "unanswered_question", "id": unanswered["id"], "title": "第一道问题"
    }

    missing = client.post(
        f"/api/v1/questions/{due_question['id']}/attempts", json={"answer": "响应函数标定"}
    )
    assert missing.status_code == 409 and missing.json()["error"] == "if_match_required"
    first_attempt = client.post(
        f"/api/v1/questions/{due_question['id']}/attempts",
        headers={"If-Match": f'"{due_question["revision"]}"'},
        json={"answer": "响应函数标定"},
    )
    assert first_attempt.status_code == 201
    graded = first_attempt.json()
    assert graded["attempt"]["outcome"] == "correct"
    assert graded["attempt"]["gradingMethod"] == "local_token_overlap_v1"
    assert graded["question"]["intervalDays"] == 1
    assert graded["question"]["correctStreak"] == 1

    # Move the generated review into the past through an explicit concurrent
    # update, then answer the remaining question. Due review must outrank the
    # first unmastered goal.
    patched_due = client.patch(
        f"/api/v1/questions/{due_question['id']}",
        headers={"If-Match": first_attempt.headers["etag"]},
        json={"reviewAt": "2020-01-01T00:00:00Z"},
    ).json()
    assert patched_due["reviewAt"] == "2020-01-01T00:00:00.000Z"
    answered_first = client.post(
        f"/api/v1/questions/{unanswered['id']}/attempts",
        headers={"If-Match": f'"{unanswered["revision"]}"'},
        json={"answer": "普朗克谱拟合"},
    ).json()
    assert answered_first["question"]["wrong"] is False
    prioritized = client.get("/api/v1/mastery-paths").json()[0]
    assert prioritized["unansweredCount"] == 0
    assert prioritized["dueReviewCount"] == 1
    assert prioritized["nextAction"]["kind"] == "due_review"
    assert prioritized["nextAction"]["id"] == due_question["id"]

    future = client.patch(
        f"/api/v1/questions/{due_question['id']}",
        headers={"If-Match": f'"{patched_due["revision"]}"'},
        json={"reviewAt": "2030-01-01T00:00:00+00:00"},
    )
    assert future.status_code == 200
    goal_priority = client.get("/api/v1/mastery-paths").json()[0]
    assert goal_priority["nextAction"]["kind"] == "unmastered_goal"

    goal = client.get(f"/api/v1/mastery-paths/{path['id']}/goals").json()[0]
    mastered = client.patch(
        f"/api/v1/mastery-paths/{path['id']}/goals/{goal['id']}",
        headers={"If-Match": f'"{goal["revision"]}"'},
        json={"mastered": True},
    )
    assert mastered.status_code == 200
    completed = client.get("/api/v1/mastery-paths").json()[0]
    assert completed["masteredGoalCount"] == 1
    assert completed["nextAction"]["kind"] == "completed"


def test_no_reference_is_ungraded_and_does_not_fake_review_progress(
    learning_client: TestClient,
) -> None:
    client = learning_client
    question = client.post("/api/v1/questions", json={"prompt": "开放问题"}).json()
    result = client.post(
        f"/api/v1/questions/{question['id']}/attempts",
        headers={"If-Match": '"1"'},
        json={"answer": "我的研究记录"},
    ).json()
    assert result["attempt"]["outcome"] == "ungraded"
    assert result["attempt"]["score"] is None
    assert result["attempt"]["gradingMethod"] == "local_no_reference"
    assert result["question"]["reviewAt"] is None
    assert result["question"]["intervalDays"] == 0
    assert result["question"]["correctStreak"] == 0
    assert result["question"]["wrong"] is False


def test_learning_nested_content_soft_delete_restore_and_etags(
    learning_client: TestClient,
) -> None:
    client = learning_client
    session = client.post("/api/v1/research-qa-sessions", json={"title": "可恢复问答"}).json()
    created_message = client.post(
        f"/api/v1/research-qa-sessions/{session['id']}/messages",
        headers={"If-Match": '"1"'}, json={"role": "note", "content": "原记录"},
    ).json()
    updated = client.patch(
        f"/api/v1/research-qa-sessions/{session['id']}/messages/{created_message['id']}",
        headers={"If-Match": '"1"'}, json={"content": "修订记录", "sourceAnchors": []},
    )
    assert updated.status_code == 200 and updated.json()["revision"] == 2
    assert client.delete(
        f"/api/v1/research-qa-sessions/{session['id']}/messages/{created_message['id']}",
        headers={"If-Match": '"2"'},
    ).status_code == 204
    trashed = client.get(
        f"/api/v1/research-qa-sessions/{session['id']}/messages",
        params={"include_deleted": True},
    ).json()[0]
    assert trashed["deletedAt"] and trashed["revision"] == 3
    restored = client.post(
        f"/api/v1/research-qa-sessions/{session['id']}/messages/{created_message['id']}/restore",
        headers={"If-Match": '"3"'}, json={},
    )
    assert restored.status_code == 200 and restored.json()["revision"] == 4

    path_response = client.post("/api/v1/mastery-paths", json={"title": "可恢复路径"})
    path = path_response.json()
    goal = client.get(f"/api/v1/mastery-paths/{path['id']}/goals").json()[0]
    assert client.delete(
        f"/api/v1/mastery-paths/{path['id']}/goals/{goal['id']}",
        headers={"If-Match": '"1"'},
    ).status_code == 204
    deleted_goal = client.get(
        f"/api/v1/mastery-paths/{path['id']}/goals", params={"include_deleted": True}
    ).json()[0]
    assert client.post(
        f"/api/v1/mastery-paths/{path['id']}/goals/{goal['id']}/restore",
        headers={"If-Match": f'"{deleted_goal["revision"]}"'}, json={},
    ).status_code == 200
    current_path = client.get("/api/v1/mastery-paths").json()[0]
    assert client.delete(
        f"/api/v1/mastery-paths/{path['id']}",
        headers={"If-Match": f'"{current_path["revision"]}"'},
    ).status_code == 204
    trashed_path = client.get(
        "/api/v1/mastery-paths", params={"include_deleted": True}
    ).json()[0]
    assert trashed_path["deletedAt"]
    assert client.post(
        f"/api/v1/mastery-paths/{path['id']}/restore",
        headers={"If-Match": f'"{trashed_path["revision"]}"'}, json={},
    ).status_code == 200


def test_persona_and_skill_crud_versions_activation_and_recoverable_delete(
    learning_client: TestClient,
) -> None:
    client = learning_client
    defaults = client.get("/api/v1/personas").json()
    assert defaults and sum(item["active"] for item in defaults) == 1
    for item in defaults:
        UUID(item["id"])

    persona_response = client.post(
        "/api/v1/personas",
        json={"name": "可复现实验员", "description": "检查实验条件", "instructions": "记录哈希"},
    )
    persona = persona_response.json()
    activated = client.patch(
        f"/api/v1/personas/{persona['id']}",
        headers={"If-Match": persona_response.headers["etag"]},
        json={"active": True, "instructions": "记录输入、哈希与软件版本"},
    )
    assert activated.status_code == 200 and activated.json()["active"] is True
    current = client.get("/api/v1/personas").json()
    assert sum(item["active"] for item in current) == 1
    versions = client.get(f"/api/v1/personas/{persona['id']}/versions").json()
    assert [item["revision"] for item in versions] == [2, 1]
    assert client.delete(
        f"/api/v1/personas/{persona['id']}", headers={"If-Match": activated.headers["etag"]}
    ).status_code == 204
    trashed = next(
        item for item in client.get("/api/v1/personas", params={"include_deleted": True}).json()
        if item["id"] == persona["id"]
    )
    assert trashed["deletedAt"] and not trashed["active"]
    assert client.post(
        f"/api/v1/personas/{persona['id']}/restore",
        headers={"If-Match": f'"{trashed["revision"]}"'}, json={},
    ).json()["deletedAt"] is None

    skill_response = client.post(
        "/api/v1/skills",
        json={
            "name": "标定 SOP", "description": "先标定再反演",
            "content": "1. 暗场\n2. 响应函数", "version": "1.0.0", "enabled": True,
        },
    )
    skill = skill_response.json()
    UUID(skill["id"])
    revised = client.patch(
        f"/api/v1/skills/{skill['id']}",
        headers={"If-Match": skill_response.headers["etag"]},
        json={"content": "1. 暗场\n2. 响应函数\n3. 不确定度", "version": "1.1.0"},
    )
    assert revised.status_code == 200 and revised.json()["revision"] == 2
    skill_versions = client.get(f"/api/v1/skills/{skill['id']}/versions").json()
    assert [(item["revision"], item["version"]) for item in skill_versions] == [(2, "1.1.0"), (1, "1.0.0")]
    stale = client.patch(
        f"/api/v1/skills/{skill['id']}", headers={"If-Match": '"1"'},
        json={"enabled": False},
    )
    assert stale.status_code == 409 and stale.json()["error"] == "stale_revision"
    assert client.delete(
        f"/api/v1/skills/{skill['id']}", headers={"If-Match": revised.headers["etag"]}
    ).status_code == 204
    deleted_skill = next(
        item for item in client.get("/api/v1/skills", params={"include_deleted": True}).json()
        if item["id"] == skill["id"]
    )
    restored = client.post(
        f"/api/v1/skills/{skill['id']}/restore",
        headers={"If-Match": f'"{deleted_skill["revision"]}"'}, json={},
    ).json()
    assert restored["deletedAt"] is None and restored["enabled"] is False


def test_learning_authoritative_rows_are_in_portable_jsonl_backup(
    learning_client: TestClient,
    tmp_path: Path,
) -> None:
    client = learning_client
    session = client.post("/api/v1/research-qa-sessions", json={"title": "备份问答"}).json()
    client.post(
        f"/api/v1/research-qa-sessions/{session['id']}/messages",
        headers={"If-Match": '"1"'}, json={"role": "note", "content": "离线记录"},
    )
    path = client.post("/api/v1/mastery-paths", json={"title": "备份路径"}).json()
    question = client.post(
        "/api/v1/questions",
        json={"prompt": "备份问题", "referenceAnswer": "答案", "masteryPathId": path["id"]},
    ).json()
    client.post(
        f"/api/v1/questions/{question['id']}/attempts",
        headers={"If-Match": '"1"'}, json={"answer": "答案"},
    )
    repository = client.app.state.repository
    archive_path = create_backup(repository, tmp_path / "learning-portable.zip")
    verified = verify_backup(archive_path)
    assert verified["format"] == "researchapp-backup-v3"
    expected = {
        "mastery_goals", "persona_versions", "question_attempts",
        "research_qa_messages", "research_qa_sessions", "research_skill_versions",
    }
    with ZipFile(archive_path) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert expected <= set(manifest["records"]["tables"])
        for table in expected:
            rows = archive.read(f"records/{table}.jsonl").decode("utf-8").splitlines()
            assert rows, table
