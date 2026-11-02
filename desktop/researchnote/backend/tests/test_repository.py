from __future__ import annotations

import pytest

from backend.researchapp.errors import Conflict, NotFound, ValidationFailure


def test_workspace_entry_and_etag_concurrency(repository) -> None:
    workspace = repository.create_workspace("高能量密度物理", "冲击压缩研究")
    assert workspace["revision"] == 1
    assert repository.etag(workspace) == '"1"'

    entry = repository.create_entry(
        "experiment-diary",
        "Shot 001",
        {"date": "2026-07-21", "result": "有效"},
        workspace["id"],
    )
    assert entry["workspace_id"] == workspace["id"]
    assert repository.list_entries(workspace["id"])[0]["content"]["result"] == "有效"

    updated = repository.update_workspace(workspace["id"], 1, description="已更新")
    assert updated["revision"] == 2
    with pytest.raises(Conflict, match="stale_revision"):
        repository.update_workspace(workspace["id"], 1, name="覆盖")


def test_entry_update_trash_and_restore_are_revision_protected(repository) -> None:
    workspace = repository.create_workspace("诊断实验")
    entry = repository.create_entry(
        "experiment", "Shot 002", {"result": "原始"}, workspace["id"]
    )
    updated = repository.update_entry(
        entry["id"], 1, {"title": "Shot 002 校正", "content": {"result": "有效"}}
    )
    assert updated["revision"] == 2
    assert updated["content"] == {"result": "有效"}
    with pytest.raises(Conflict) as stale_update:
        repository.update_entry(entry["id"], 1, {"title": "过期覆盖"})
    assert stale_update.value.code == "stale_revision"

    deleted = repository.delete_entry(entry["id"], 2)
    assert deleted["revision"] == 3 and deleted["deleted_at"] is not None
    assert repository.list_entries() == []
    assert repository.list_deleted_entries()[0]["id"] == entry["id"]
    with pytest.raises(NotFound):
        repository.get_entry(entry["id"])
    with pytest.raises(Conflict) as stale_restore:
        repository.restore_entry(entry["id"], 2)
    assert stale_restore.value.code == "stale_revision"

    restored = repository.restore_entry(entry["id"], 3)
    assert restored["revision"] == 4
    assert restored["deleted_at"] is None
    assert repository.list_deleted_entries() == []
    with repository.database.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM entries WHERE id=?", (entry["id"],)).fetchone()[0] == 1


def test_imported_entry_content_is_read_only(repository) -> None:
    entry = repository.create_entry(
        "note",
        "迁移记录",
        {
            "html": "<p>原始正文</p>",
            "attachments": [{"id": "legacy-attachment"}],
            "_migration": {
                "source": "keyDiaryModel",
                "sourceVersion": "15.0-direction-binding",
                "recordRole": "record",
            },
        },
    )

    with pytest.raises(ValidationFailure, match="imported entry content is read-only"):
        repository.update_entry(
            entry["id"],
            entry["revision"],
            {"content": {"format": "html", "html": "覆盖正文"}},
        )

    unchanged = repository.get_entry(entry["id"])
    assert unchanged["content"]["attachments"] == [{"id": "legacy-attachment"}]
    assert unchanged["content"]["_migration"]["source"] == "keyDiaryModel"


def test_deleting_direction_detaches_active_and_trashed_entries(repository) -> None:
    workspace = repository.create_workspace("待删除方向")
    active = repository.create_entry("progress", "活动记录", {}, workspace["id"])
    trashed = repository.create_entry("idea", "已删记录", {}, workspace["id"])
    repository.delete_entry(trashed["id"], 1)

    deleted_workspace = repository.delete_workspace(workspace["id"], 1)

    assert deleted_workspace["deleted_at"] is not None
    assert repository.get_entry(active["id"])["workspace_id"] is None
    deleted_entry = next(item for item in repository.list_deleted_entries() if item["id"] == trashed["id"])
    assert deleted_entry["workspace_id"] is None
    with pytest.raises(NotFound):
        repository.get_workspace(workspace["id"])

    trashed_workspaces = repository.list_workspaces(include_deleted=True)
    assert [item["id"] for item in trashed_workspaces if item["deleted_at"]] == [workspace["id"]]
    with pytest.raises(Conflict) as stale_restore:
        repository.restore_workspace(workspace["id"], 1)
    assert stale_restore.value.code == "stale_revision"

    restored_workspace = repository.restore_workspace(workspace["id"], 2)
    assert restored_workspace["revision"] == 3
    assert restored_workspace["deleted_at"] is None
    # Restoring the direction never guesses which detached history should be rebound.
    assert repository.get_entry(active["id"])["workspace_id"] is None
    assert next(
        item for item in repository.list_deleted_entries() if item["id"] == trashed["id"]
    )["workspace_id"] is None


def test_document_revisions_are_immutable(repository) -> None:
    document = repository.create_document("论文草稿", "# 标题\n初稿")
    updated = repository.update_document(document["id"], 1, content="# 标题\n第二稿", label="人工保存")

    assert updated["revision"] == 2
    assert len(repository.list_revisions(document["id"])) == 2
    assert repository.list_revisions(document["id"])[-1]["content"] == "# 标题\n初稿"
    with pytest.raises(Conflict) as failure:
        repository.update_document(document["id"], 1, content="过期覆盖")
    assert failure.value.code == "stale_revision"


def test_ai_proposal_is_diff_first_and_applies_once(repository) -> None:
    document = repository.create_document("摘要", "实验结果很好。")
    proposal = repository.create_ai_proposal(
        document["id"],
        base_revision_id=document["current_revision_id"],
        base_hash=document["content_hash"],
        mode="polish",
        selection_start=0,
        selection_end=7,
        original_text="实验结果很好。",
        replacement="实验结果呈现出显著改善。",
        citations=[{"sourceId": "source-1", "quoteHash": "abc"}],
    )

    # Creating a proposal never mutates the authoritative document.
    assert repository.get_document(document["id"])["content"] == "实验结果很好。"
    result = repository.apply_ai_proposal(proposal["id"])
    assert result["proposal"]["status"] == "accepted"
    assert result["document"]["content"] == "实验结果呈现出显著改善。"
    assert result["document"]["revision"] == 2
    with pytest.raises(Conflict) as failure:
        repository.apply_ai_proposal(proposal["id"])
    assert failure.value.code == "proposal_already_resolved"


def test_ai_proposal_cannot_overwrite_a_newer_document(repository) -> None:
    document = repository.create_document("结果", "旧内容")
    proposal = repository.create_ai_proposal(
        document["id"],
        base_revision_id=document["current_revision_id"],
        base_hash=document["content_hash"],
        mode="rewrite",
        selection_start=0,
        selection_end=3,
        original_text="旧内容",
        replacement="AI 内容",
    )
    repository.update_document(document["id"], 1, content="用户继续编辑")

    with pytest.raises(Conflict) as failure:
        repository.apply_ai_proposal(proposal["id"])
    assert failure.value.code == "stale_revision"
    assert repository.get_document(document["id"])["content"] == "用户继续编辑"


def test_ai_proposal_validates_selection(repository) -> None:
    document = repository.create_document("结果", "abcdef")
    with pytest.raises(Conflict) as failure:
        repository.create_ai_proposal(
            document["id"],
            base_revision_id=document["current_revision_id"],
            base_hash=document["content_hash"],
            mode="rewrite",
            selection_start=1,
            selection_end=3,
            original_text="wrong",
            replacement="x",
        )
    assert failure.value.code == "selection_mismatch"

    with pytest.raises(ValidationFailure):
        repository.create_ai_proposal(
            document["id"],
            base_revision_id=document["current_revision_id"],
            base_hash=document["content_hash"],
            mode="rewrite",
            selection_start=1,
            selection_end=99,
            original_text="",
            replacement="x",
        )


def test_persisted_job_lifecycle(repository) -> None:
    job = repository.create_job("index", {"source_id": "s1"})
    assert job["status"] == "queued"
    assert job["payload"] == {"source_id": "s1"}
    finished = repository.update_job(job["id"], "completed", progress=1, result={"chunks": 4})
    assert finished["result"] == {"chunks": 4}
    assert repository.get_job(job["id"])["status"] == "completed"


def test_default_model_profiles_are_non_secret_metadata(repository) -> None:
    profiles = repository.ensure_default_model_profiles()
    assert {profile["id"] for profile in profiles} == {"openai", "ollama", "lm-studio"}
    assert all("api_key" not in profile for profile in profiles)


def test_supporting_migration_entries_are_hidden_from_normal_record_lists(repository) -> None:
    visible = repository.create_entry("note", "可见记录", {"body": "content"})
    supporting = repository.create_entry(
        "legacy_structure",
        "迁移结构容器",
        {"_migration": {"recordRole": "structure"}},
    )

    assert [item["id"] for item in repository.list_entries()] == [visible["id"]]
    assert {item["id"] for item in repository.list_entries(include_supporting=True)} == {
        visible["id"],
        supporting["id"],
    }


def test_running_job_is_requeued_only_by_explicit_service_recovery(repository) -> None:
    job = repository.create_job("compile", {})
    repository.update_job(job["id"], "running", progress=0.4)
    repository.initialize()
    assert repository.get_job(job["id"])["status"] == "running"
    repository.recover_interrupted_jobs()

    recovered = repository.get_job(job["id"])
    assert recovered["status"] == "queued"
    assert recovered["error"] == "recovered_after_restart"
