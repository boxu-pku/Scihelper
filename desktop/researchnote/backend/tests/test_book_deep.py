from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

import backend.researchapp.book_repository as book_repository_module

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi.testclient import TestClient

from backend.researchapp.app import create_app
from backend.researchapp.providers import ProviderResult


class RecordingProvider:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def generate(self, **request) -> ProviderResult:
        self.calls.append(request)
        return ProviderResult(text=f"model:{request['operation']}", trace=["test"])


@pytest.fixture
def book_client(tmp_path: Path) -> tuple[TestClient, RecordingProvider]:
    provider = RecordingProvider()
    client = TestClient(create_app(
        data_dir=tmp_path, provider_adapter=provider, start_worker=False,
    ))
    assert client.get("/api/v1/session").status_code == 200
    return client, provider


def compile_book(client: TestClient) -> tuple[dict, dict, dict]:
    notebook = client.post("/api/v1/notebooks", json={"title": "来源笔记"}).json()
    record = client.post(
        f"/api/v1/notebooks/{notebook['id']}/records",
        headers={"If-Match": f'"{notebook["revision"]}"'},
        json={"title": "固定证据", "content": "实验温度稳定在 128 eV，冲击速度保持稳定。"},
    ).json()
    source = {
        "kind": "notebook_record", "id": record["id"], "title": record["title"],
        "version": str(record["revision"]),
        "fingerprint": hashlib.sha256(record["content"].encode()).hexdigest(),
    }
    created_response = client.post("/api/v1/books", json={
        "title": "交互读本", "audience": "研究生", "goal": "理解固定证据",
        "sourceRefs": [source],
    })
    assert created_response.status_code == 201
    created = created_response.json()
    proposal_response = client.post(
        f"/api/v1/books/{created['book']['id']}/proposal/confirm",
        headers={"If-Match": created_response.headers["etag"]},
        json={"proposalId": created["proposal"]["id"]},
    )
    assert proposal_response.status_code == 200
    compile_response = client.post(
        f"/api/v1/books/{created['book']['id']}/spine/confirm",
        headers={"If-Match": proposal_response.headers["etag"]},
        json={"spineId": proposal_response.json()["id"]},
    )
    assert compile_response.status_code == 200
    client.app.state.job_worker.run_until_idle(timeout=5)
    assert client.get(f"/api/v1/jobs/{compile_response.json()['id']}").json()["status"] == "completed"
    book = client.get(f"/api/v1/books/{created['book']['id']}").json()
    intro = client.get(
        f"/api/v1/books/{book['id']}/pages/{book['chapters'][0]['pages'][0]['id']}"
    ).json()
    return book, intro, record


def queue_book_compile(
    client: TestClient, *, source_count: int = 2,
) -> tuple[str, str, str]:
    source_refs: list[dict] = []
    for index in range(source_count):
        notebook = client.post(
            "/api/v1/notebooks", json={"title": f"恢复来源 {index + 1}"}
        ).json()
        content = f"固定来源 {index + 1} 的内容与证据。"
        record = client.post(
            f"/api/v1/notebooks/{notebook['id']}/records",
            headers={"If-Match": f'"{notebook["revision"]}"'},
            json={"title": f"来源 {index + 1}", "content": content},
        ).json()
        source_refs.append({
            "kind": "notebook_record",
            "id": record["id"],
            "title": record["title"],
            "version": str(record["revision"]),
            "fingerprint": hashlib.sha256(content.encode()).hexdigest(),
        })
    created_response = client.post("/api/v1/books", json={
        "title": "可恢复编译读本",
        "audience": "研究生",
        "goal": "验证逐页持久化",
        "sourceRefs": source_refs,
    })
    assert created_response.status_code == 201
    created = created_response.json()
    book_id = created["book"]["id"]
    spine_response = client.post(
        f"/api/v1/books/{book_id}/proposal/confirm",
        headers={"If-Match": created_response.headers["etag"]},
        json={"proposalId": created["proposal"]["id"]},
    )
    assert spine_response.status_code == 200
    spine_id = spine_response.json()["id"]
    compile_response = client.post(
        f"/api/v1/books/{book_id}/spine/confirm",
        headers={"If-Match": spine_response.headers["etag"]},
        json={"spineId": spine_id},
    )
    assert compile_response.status_code == 200
    return book_id, spine_id, compile_response.json()["id"]


def test_compiler_materializes_all_twelve_safe_source_grounded_types(book_client) -> None:
    client, _provider = book_client
    book, intro, record = compile_book(client)
    assert [block["type"] for block in intro["blocks"]] == [
        "text", "heading", "callout", "formula", "code", "image", "mermaid",
        "quiz", "flashcard", "timeline", "deep_reading", "user_note",
    ]
    assert all(len(block["contentHash"]) == 64 for block in intro["blocks"])
    assert all(block["metadata"]["sourceGrounded"] is True for block in intro["blocks"])
    assert all(block["metadata"]["generator"] == "local" for block in intro["blocks"])
    assert all(block["metadata"]["generationMode"] == "deterministic" for block in intro["blocks"])
    assert all(block["sourceAnchors"][0]["sourceId"] == record["id"] for block in intro["blocks"])
    assert intro["blocks"][5]["content"].startswith("/brand/")
    assert "click " not in intro["blocks"][6]["content"].lower()
    assert len(book["contentHash"]) == 64
    assert all(len(chapter["contentHash"]) == 64 for chapter in book["chapters"])

    invalid_remote = client.post(
        f"/api/v1/books/{book['id']}/pages/{intro['id']}/blocks",
        headers={"If-Match": f'"{intro["revision"]}"'},
        json={"type": "image", "content": "https://tracking.example/private.png",
              "metadata": {"alt": "隐式外联"}},
    )
    assert invalid_remote.status_code == 422
    invalid_mermaid = client.post(
        f"/api/v1/books/{book['id']}/pages/{intro['id']}/blocks",
        headers={"If-Match": f'"{intro["revision"]}"'},
        json={"type": "mermaid", "content": 'flowchart LR\n click A href "javascript:x"'},
    )
    assert invalid_mermaid.status_code == 422


def test_block_failure_commits_other_blocks_and_pages_then_retry_skips_completed_pages(
    book_client, monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _provider = book_client
    original_normalize = book_repository_module.normalize_typed_block

    def fail_formula(block_type, content, metadata=None):
        if block_type == "formula":
            raise RuntimeError("injected formula normalization failure")
        return original_normalize(block_type, content, metadata)

    monkeypatch.setattr(
        book_repository_module, "normalize_typed_block", fail_formula
    )
    book_id, spine_id, job_id = queue_book_compile(client, source_count=2)
    client.app.state.job_worker.run_until_idle(timeout=5)

    failed_job = client.get(f"/api/v1/jobs/{job_id}").json()
    assert failed_job["status"] == "completed"
    assert failed_job["result"]["failedBlockCount"] == 1
    assert failed_job["result"]["failedPageCount"] == 1
    book = client.get(f"/api/v1/books/{book_id}").json()
    assert book["status"] == "partial" and book["pageCount"] == 3
    pages = [
        page
        for chapter in book["chapters"]
        for page in chapter["pages"]
    ]
    assert [page["status"] for page in pages] == ["partial", "ready", "ready"]
    intro = client.get(f"/api/v1/books/{book_id}/pages/{pages[0]['id']}").json()
    assert len(intro["blocks"]) == len(book_repository_module.BOOK_BLOCK_TYPES)
    failed_block = next(block for block in intro["blocks"] if block["status"] == "error")
    assert failed_block["error"] == "injected formula normalization failure"
    assert failed_block["metadata"]["compileSlot"] == 3

    ready_before = {
        page["id"]: (
            detail["revision"],
            detail["contentHash"],
        )
        for page in pages[1:]
        for detail in [
            client.get(f"/api/v1/books/{book_id}/pages/{page['id']}").json()
        ]
    }
    with client.app.state.repository.database.connect() as connection:
        versions_before = {
            page["id"]: int(connection.execute(
                "SELECT COUNT(*) FROM book_page_versions WHERE page_id=?",
                (page["id"],),
            ).fetchone()[0])
            for page in pages[1:]
        }

    monkeypatch.setattr(
        book_repository_module, "normalize_typed_block", original_normalize
    )
    retry = client.app.state.repository.create_job(
        "book_compile", {"book_id": book_id, "spine_id": spine_id}
    )
    client.app.state.job_worker.run_until_idle(timeout=5)
    retried_job = client.get(f"/api/v1/jobs/{retry['id']}").json()
    assert retried_job["status"] == "completed"
    assert retried_job["result"]["compiledPageCount"] == 1
    assert retried_job["result"]["skippedPageCount"] == 2
    assert retried_job["result"]["failedBlockCount"] == 0
    recovered_book = client.get(f"/api/v1/books/{book_id}").json()
    assert recovered_book["status"] == "ready"
    recovered_pages = [
        page
        for chapter in recovered_book["chapters"]
        for page in chapter["pages"]
    ]
    assert all(page["status"] == "ready" for page in recovered_pages)
    assert {
        page["id"]: (
            detail["revision"],
            detail["contentHash"],
        )
        for page in recovered_pages[1:]
        for detail in [
            client.get(f"/api/v1/books/{book_id}/pages/{page['id']}").json()
        ]
    } == ready_before
    with client.app.state.repository.database.connect() as connection:
        assert {
            page["id"]: int(connection.execute(
                "SELECT COUNT(*) FROM book_page_versions WHERE page_id=?",
                (page["id"],),
            ).fetchone()[0])
            for page in recovered_pages[1:]
        } == versions_before


def test_book_compile_restart_resumes_after_committed_page_and_replay_is_idempotent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    first_client = TestClient(create_app(data_dir=tmp_path, start_worker=False))
    assert first_client.get("/api/v1/session").status_code == 200
    book_id, spine_id, job_id = queue_book_compile(first_client, source_count=2)
    first_repository = first_client.app.state.repository
    claimed = first_repository.claim_next_job({"book_compile"})
    assert claimed is not None and claimed["id"] == job_id

    class SimulatedProcessExit(BaseException):
        pass

    original_progress = first_repository.set_job_progress

    def stop_after_first_commit(identifier, *, stage, progress=None, message=None):
        result = original_progress(
            identifier, stage=stage, progress=progress, message=message
        )
        if message == "Committed page 1/3":
            raise SimulatedProcessExit
        return result

    monkeypatch.setattr(
        first_repository, "set_job_progress", stop_after_first_commit
    )
    with pytest.raises(SimulatedProcessExit):
        first_repository.execute_book_compile_job(claimed)
    assert first_repository.get_job(job_id)["status"] == "running"
    with first_repository.database.connect() as connection:
        committed = connection.execute(
            """SELECT id,revision,content_hash FROM book_pages
               WHERE book_id=? AND deleted_at IS NULL""",
            (book_id,),
        ).fetchall()
        assert len(committed) == 1
        first_page_before = dict(committed[0])
        assert connection.execute(
            "SELECT COUNT(*) FROM book_page_versions WHERE page_id=?",
            (first_page_before["id"],),
        ).fetchone()[0] == 1

    restarted_client = TestClient(create_app(data_dir=tmp_path, start_worker=False))
    assert restarted_client.get("/api/v1/session").status_code == 200
    restarted_repository = restarted_client.app.state.repository
    assert restarted_repository.recover_interrupted_jobs() == 1
    progress_checkpoints: list[tuple[float, str | None, int]] = []
    restarted_progress = restarted_repository.set_job_progress

    def record_progress(identifier, *, stage, progress=None, message=None):
        result = restarted_progress(
            identifier, stage=stage, progress=progress, message=message
        )
        with restarted_repository.database.connect() as connection:
            page_count = int(connection.execute(
                """SELECT COUNT(*) FROM book_pages
                   WHERE book_id=? AND deleted_at IS NULL""",
                (book_id,),
            ).fetchone()[0])
        progress_checkpoints.append((float(result["progress"]), message, page_count))
        return result

    monkeypatch.setattr(restarted_repository, "set_job_progress", record_progress)
    restarted_client.app.state.job_worker.run_until_idle(timeout=5)
    recovered_job = restarted_repository.get_job(job_id)
    assert recovered_job["status"] == "completed"
    assert recovered_job["result"]["skippedPageCount"] == 1
    assert recovered_job["result"]["compiledPageCount"] == 2
    committed_checkpoints = [
        checkpoint
        for checkpoint in progress_checkpoints
        if checkpoint[1] and checkpoint[1].startswith("Committed page")
    ]
    assert [checkpoint[2] for checkpoint in committed_checkpoints] == [1, 2, 3]
    assert [checkpoint[0] for checkpoint in progress_checkpoints] == sorted(
        checkpoint[0] for checkpoint in progress_checkpoints
    )
    with restarted_repository.database.connect() as connection:
        first_page_after = dict(connection.execute(
            "SELECT id,revision,content_hash FROM book_pages WHERE id=?",
            (first_page_before["id"],),
        ).fetchone())
        assert first_page_after == first_page_before
        assert connection.execute(
            "SELECT COUNT(*) FROM book_page_versions WHERE page_id=?",
            (first_page_before["id"],),
        ).fetchone()[0] == 1

    recovered_page = restarted_client.get(
        f"/api/v1/books/{book_id}/pages/{first_page_before['id']}"
    ).json()
    edited_block = recovered_page["blocks"][0]
    manual_content = "用户在恢复后手工补写的内容，重复编译不得覆盖。"
    manual_edit = restarted_client.patch(
        (
            f"/api/v1/books/{book_id}/pages/{first_page_before['id']}"
            f"/blocks/{edited_block['id']}"
        ),
        headers={"If-Match": f'"{edited_block["revision"]}"'},
        json={"content": manual_content},
    )
    assert manual_edit.status_code == 200
    assert next(
        block
        for block in manual_edit.json()["blocks"]
        if block["id"] == edited_block["id"]
    )["content"] == manual_content
    with restarted_repository.database.connect() as connection:
        domain_before_replay = [
            tuple(row)
            for row in connection.execute(
                """SELECT p.id,p.revision,p.content_hash,
                          (SELECT COUNT(*) FROM book_page_versions v WHERE v.page_id=p.id)
                   FROM book_pages p
                   WHERE p.book_id=? AND p.deleted_at IS NULL
                   ORDER BY p.chapter_id,p.position,p.id""",
                (book_id,),
            ).fetchall()
        ]

    replay_render_calls = 0

    def count_replay_render(**_kwargs):
        nonlocal replay_render_calls
        replay_render_calls += 1
        raise AssertionError("completed pages must not be rendered again")

    monkeypatch.setattr(
        restarted_repository,
        "_render_compiled_book_block",
        count_replay_render,
    )
    replay = restarted_repository.create_job(
        "book_compile", {"book_id": book_id, "spine_id": spine_id}
    )
    restarted_client.app.state.job_worker.run_until_idle(timeout=5)
    replayed_job = restarted_repository.get_job(replay["id"])
    assert replayed_job["status"] == "completed"
    assert replayed_job["result"]["compiledPageCount"] == 0
    assert replayed_job["result"]["skippedPageCount"] == 3
    assert replay_render_calls == 0
    replayed_page = restarted_client.get(
        f"/api/v1/books/{book_id}/pages/{first_page_before['id']}"
    ).json()
    assert next(
        block
        for block in replayed_page["blocks"]
        if block["id"] == edited_block["id"]
    )["content"] == manual_content
    with restarted_repository.database.connect() as connection:
        assert [
            tuple(row)
            for row in connection.execute(
                """SELECT p.id,p.revision,p.content_hash,
                          (SELECT COUNT(*) FROM book_page_versions v WHERE v.page_id=p.id)
                   FROM book_pages p
                   WHERE p.book_id=? AND p.deleted_at IS NULL
                   ORDER BY p.chapter_id,p.position,p.id""",
                (book_id,),
            ).fetchall()
        ] == domain_before_replay


def test_block_soft_delete_trash_restore_and_stale_etags(book_client) -> None:
    client, _provider = book_client
    book, intro, _record = compile_book(client)
    block = intro["blocks"][0]
    url = f"/api/v1/books/{book['id']}/pages/{intro['id']}/blocks/{block['id']}"
    assert client.delete(url).json()["error"] == "if_match_required"
    assert client.delete(url, headers={"If-Match": '"0"'}).json()["error"] == "stale_revision"
    deleted = client.delete(url, headers={"If-Match": f'"{block["revision"]}"'})
    assert deleted.status_code == 200
    assert block["id"] not in {item["id"] for item in deleted.json()["blocks"]}
    trash = client.get(
        f"/api/v1/books/{book['id']}/pages/{intro['id']}/blocks-trash"
    ).json()
    trashed = next(item for item in trash if item["id"] == block["id"])
    assert trashed["deletedAt"] and trashed["revision"] == block["revision"] + 1
    restore_url = f"{url}/restore"
    assert client.post(
        restore_url, headers={"If-Match": f'"{block["revision"]}"'}, json={}
    ).json()["error"] == "stale_revision"
    restored = client.post(
        restore_url, headers={"If-Match": f'"{trashed["revision"]}"'}, json={}
    )
    assert restored.status_code == 200
    restored_block = next(item for item in restored.json()["blocks"] if item["id"] == block["id"])
    assert restored_block["revision"] == trashed["revision"] + 1
    assert restored_block["contentHash"] == block["contentHash"]


def test_quiz_flashcard_and_page_notes_persist_across_refresh(book_client) -> None:
    client, _provider = book_client
    book, intro, _record = compile_book(client)
    quiz = next(block for block in intro["blocks"] if block["type"] == "quiz")
    quiz_url = f"/api/v1/books/{book['id']}/pages/{intro['id']}/blocks/{quiz['id']}/quiz-attempts"
    attempt = client.post(
        quiz_url, headers={"If-Match": f'"{quiz["revision"]}"'}, json={"answerIndex": 0}
    )
    assert attempt.status_code == 201
    assert attempt.json()["correct"] is True and attempt.json()["score"] == 1
    assert client.get(quiz_url).json()[0]["id"] == attempt.json()["id"]

    flashcard = next(block for block in intro["blocks"] if block["type"] == "flashcard")
    card_id = flashcard["metadata"]["cards"][0]["id"]
    review_url = (
        f"/api/v1/books/{book['id']}/pages/{intro['id']}/blocks/"
        f"{flashcard['id']}/flashcard-progress"
    )
    first = client.post(
        review_url, headers={"If-Match": f'"{flashcard["revision"]}"'},
        json={"cardId": card_id, "familiarity": 4},
    )
    assert first.status_code == 200 and first.json()["intervalDays"] == 4
    second = client.post(
        review_url, headers={"If-Match": first.headers["etag"]},
        json={"cardId": card_id, "familiarity": 5},
    )
    assert second.json()["revision"] == 2 and second.json()["intervalDays"] > 4
    assert client.get(review_url).json()[0]["dueAt"] == second.json()["dueAt"]

    refreshed_page = client.get(f"/api/v1/books/{book['id']}/pages/{intro['id']}")
    notes_url = f"/api/v1/books/{book['id']}/pages/{intro['id']}/notes"
    note = client.post(
        notes_url, headers={"If-Match": refreshed_page.headers["etag"]},
        json={"content": "刷新后仍存在的页内笔记"},
    )
    assert note.status_code == 201 and len(note.json()["contentHash"]) == 64
    assert client.get(notes_url).json()[0]["content"] == "刷新后仍存在的页内笔记"
    updated = client.patch(
        f"/api/v1/book-page-notes/{note.json()['id']}", headers={"If-Match": note.headers["etag"]},
        json={"content": "已更新且可恢复"},
    )
    deleted = client.delete(
        f"/api/v1/book-page-notes/{note.json()['id']}", headers={"If-Match": updated.headers["etag"]},
    )
    assert deleted.status_code == 204 and client.get(notes_url).json() == []
    trashed_note = client.get(notes_url, params={"include_deleted": True}).json()[0]
    restored = client.post(
        f"/api/v1/book-page-notes/{note.json()['id']}/restore",
        headers={"If-Match": f'"{trashed_note["revision"]}"'}, json={},
    )
    assert restored.json()["content"] == "已更新且可恢复"


def test_local_regeneration_needs_no_model_and_ai_enhancement_is_explicit(book_client) -> None:
    client, provider = book_client
    book, intro, _record = compile_book(client)
    block = intro["blocks"][0]
    url = f"/api/v1/books/{book['id']}/pages/{intro['id']}/blocks/{block['id']}/regenerate"
    local = client.post(url, headers={"If-Match": f'"{block["revision"]}"'}, json={})
    assert local.status_code == 200 and local.json()["status"] == "queued"
    client.app.state.job_worker.run_until_idle(timeout=5)
    local_job = client.get(f"/api/v1/jobs/{local.json()['id']}").json()
    assert local_job["status"] == "completed"
    assert local_job["payload"]["generation_mode"] == "deterministic"
    assert local_job["result"]["trace"] == ["generation:deterministic_local"]
    assert provider.calls == []
    refreshed = client.get(f"/api/v1/books/{book['id']}/pages/{intro['id']}").json()
    regenerated = next(item for item in refreshed["blocks"] if item["id"] == block["id"])
    assert regenerated["metadata"]["generator"] == "local"

    ai = client.post(
        url, headers={"If-Match": f'"{regenerated["revision"]}"'}, json={"useAi": True}
    )
    assert ai.status_code == 503
    assert ai.json()["error"] == "provider_not_configured"


def test_book_and_progress_updates_require_current_etags(book_client) -> None:
    client, _provider = book_client
    book, intro, _record = compile_book(client)
    book_response = client.get(f"/api/v1/books/{book['id']}")
    assert client.patch(f"/api/v1/books/{book['id']}", json={"goal": "新目标"}).status_code == 409
    updated = client.patch(
        f"/api/v1/books/{book['id']}", headers={"If-Match": book_response.headers["etag"]},
        json={"goal": "新目标"},
    )
    assert updated.status_code == 200 and updated.json()["goal"] == "新目标"
    assert client.patch(
        f"/api/v1/books/{book['id']}", headers={"If-Match": book_response.headers["etag"]},
        json={"goal": "覆盖"},
    ).json()["error"] == "stale_revision"


def test_book_soft_delete_hides_children_and_restore_recovers_the_same_book(book_client) -> None:
    client, _provider = book_client
    book, intro, _record = compile_book(client)
    book_url = f"/api/v1/books/{book['id']}"
    before = client.get(book_url)

    assert client.delete(book_url).json()["error"] == "if_match_required"
    deleted = client.delete(book_url, headers={"If-Match": before.headers["etag"]})
    assert deleted.status_code == 204
    assert client.get(book_url).status_code == 404
    assert client.get(
        f"{book_url}/pages/{intro['id']}"
    ).status_code == 404
    assert book["id"] not in {item["id"] for item in client.get("/api/v1/books").json()}

    trashed = next(
        item for item in client.get("/api/v1/books", params={"include_deleted": True}).json()
        if item["id"] == book["id"]
    )
    assert trashed["deletedAt"] and trashed["revision"] == book["revision"] + 1
    assert client.post(
        f"{book_url}/restore", headers={"If-Match": before.headers["etag"]}, json={}
    ).json()["error"] == "stale_revision"

    restored = client.post(
        f"{book_url}/restore", headers={"If-Match": f'"{trashed["revision"]}"'}, json={}
    )
    assert restored.status_code == 200
    assert restored.json()["id"] == book["id"]
    assert restored.json()["contentHash"] == book["contentHash"]
    assert restored.json()["revision"] == trashed["revision"] + 1
    assert client.get(f"{book_url}/pages/{intro['id']}").status_code == 200


def test_page_chat_messages_are_hashed_revisioned_and_recoverably_deleted(book_client) -> None:
    client, provider = book_client
    book, intro, _record = compile_book(client)
    configured = client.put("/api/v1/model-profiles/book-chat", json={
        "name": "本机测试模型", "provider": "ollama",
        "base_url": "http://127.0.0.1:11434/v1", "model": "test-model",
    })
    assert configured.status_code == 200
    unrelated_question = client.post(
        "/api/v1/questions", json={"prompt": "不属于本书的外部问题"}
    ).json()
    unrelated_ref = next(
        item for item in client.get("/api/v1/assets").json()
        if item["kind"] == "question" and item["id"] == unrelated_question["id"]
    )
    rejected = client.post(
        f"/api/v1/books/{book['id']}/pages/{intro['id']}/chat",
        json={"message": "尝试越界读取", "sourceRefs": [unrelated_ref]},
    )
    assert rejected.status_code == 422
    assert rejected.json() == {
        "error": "validation_error",
        "message": "page chat source is not approved for this book",
    }
    queued = client.post(
        f"/api/v1/books/{book['id']}/pages/{intro['id']}/chat",
        json={"message": "只根据当前页回答", "sourceRefs": [book["sourceRefs"][0]]},
    )
    assert queued.status_code == 202
    user_message = queued.json()["userMessage"]
    assert user_message["revision"] == 1 and len(user_message["contentHash"]) == 64
    client.app.state.job_worker.run_until_idle(timeout=5)
    job = client.get(f"/api/v1/jobs/{queued.json()['id']}").json()
    assistant_response = client.get(f"/api/v1/page-chat-messages/{job['resultId']}")
    assistant = assistant_response.json()
    assert assistant["revision"] == 1 and len(assistant["contentHash"]) == 64
    assert provider.calls[-1]["operation"] == "page_chat"
    assert any(
        "实验温度稳定在 128 eV" in item["text"]
        for item in provider.calls[-1]["context"]
    )

    deleted = client.delete(
        f"/api/v1/page-chat-messages/{assistant['id']}",
        headers={"If-Match": assistant_response.headers["etag"]},
    )
    assert deleted.status_code == 204
    assert assistant["id"] not in {
        item["id"] for item in client.get(
            f"/api/v1/books/{book['id']}/pages/{intro['id']}/chat"
        ).json()
    }
    deleted_listing = client.get(
        f"/api/v1/books/{book['id']}/pages/{intro['id']}/chat",
        params={"include_deleted": True},
    ).json()
    deleted_message = next(item for item in deleted_listing if item["id"] == assistant["id"])
    assert deleted_message["deletedAt"] and deleted_message["revision"] == 2
    with client.app.state.repository.database.connect() as connection:
        trashed = connection.execute(
            "SELECT revision,deleted_at FROM page_chat_messages WHERE id=?", (assistant["id"],)
        ).fetchone()
    assert trashed["deleted_at"] and trashed["revision"] == 2
    restored = client.post(
        f"/api/v1/page-chat-messages/{assistant['id']}/restore",
        headers={"If-Match": '"2"'}, json={},
    )
    assert restored.status_code == 200 and restored.json()["revision"] == 3

    progress_url = f"/api/v1/books/{book['id']}/progress"
    before = client.get(progress_url)
    changed = client.patch(
        progress_url, headers={"If-Match": before.headers["etag"]},
        json={"currentPageId": intro["id"], "visitedPageIds": [intro["id"]]},
    )
    assert changed.status_code == 200 and changed.json()["revision"] == 2
    assert len(changed.json()["contentHash"]) == 64
    assert client.patch(
        progress_url, headers={"If-Match": before.headers["etag"]},
        json={"bookmarkedPageIds": [intro["id"]]},
    ).json()["error"] == "stale_revision"
