from __future__ import annotations

from datetime import datetime, timezone

import pytest

from backend.researchapp.learning import grade_answer, normalize_utc_iso, schedule_review


def test_local_grader_is_explicit_and_reproducible() -> None:
    exact = grade_answer("  普朗克谱拟合  ", "普朗克谱拟合")
    assert exact.outcome == "correct"
    assert exact.score == 1
    assert "完全一致" in exact.explanation

    mismatch = grade_answer("速度", "先标定响应函数，再拟合普朗克谱")
    assert mismatch.outcome == "incorrect"
    assert mismatch.score is not None and mismatch.score < 0.72
    assert "只比较规范化文字，不判断语义" in mismatch.explanation
    assert mismatch.reference_tokens > mismatch.matched_tokens

    no_reference = grade_answer("任意答案", "")
    assert no_reference.outcome == "ungraded"
    assert no_reference.score is None
    assert no_reference.method == "local_no_reference"


def test_spaced_review_uses_one_three_seven_then_doubling_and_resets() -> None:
    now = datetime(2026, 7, 22, tzinfo=timezone.utc)
    first = schedule_review(previous_interval_days=0, previous_correct_streak=0, correct=True, now=now)
    second = schedule_review(
        previous_interval_days=first.interval_days,
        previous_correct_streak=first.correct_streak,
        correct=True,
        now=now,
    )
    third = schedule_review(
        previous_interval_days=second.interval_days,
        previous_correct_streak=second.correct_streak,
        correct=True,
        now=now,
    )
    fourth = schedule_review(
        previous_interval_days=third.interval_days,
        previous_correct_streak=third.correct_streak,
        correct=True,
        now=now,
    )
    assert [first.interval_days, second.interval_days, third.interval_days, fourth.interval_days] == [1, 3, 7, 14]
    assert fourth.correct_streak == 4
    reset = schedule_review(previous_interval_days=14, previous_correct_streak=4, correct=False, now=now)
    assert (reset.interval_days, reset.correct_streak) == (1, 0)


def test_review_dates_require_timezone_and_normalize_to_utc() -> None:
    assert normalize_utc_iso("2026-07-22T08:00:00+08:00") == "2026-07-22T00:00:00.000Z"
    with pytest.raises(ValueError, match="timezone"):
        normalize_utc_iso("2026-07-22T08:00:00")
