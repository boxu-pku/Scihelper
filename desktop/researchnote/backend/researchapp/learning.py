"""Deterministic, offline-first learning helpers.

The local grader intentionally measures textual overlap only.  It is not a
semantic model and never presents itself as AI.  Keeping the algorithm pure
and returning its evidence makes question reviews reproducible even when no
model provider is configured.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import re
import unicodedata


LOCAL_GRADING_METHOD = "local_token_overlap_v1"
LOCAL_GRADING_THRESHOLD = 0.72
MAX_REVIEW_INTERVAL_DAYS = 180


@dataclass(frozen=True)
class LocalGrade:
    outcome: str
    score: float | None
    method: str
    explanation: str
    matched_tokens: int
    reference_tokens: int


@dataclass(frozen=True)
class ReviewSchedule:
    interval_days: int
    correct_streak: int
    review_at: str


def _normalized_text(value: str) -> str:
    return unicodedata.normalize("NFKC", value).casefold().strip()


def _grading_tokens(value: str) -> list[str]:
    """Return inspectable latin terms and CJK uni/bi-grams.

    CJK text often has no whitespace.  Including both characters and adjacent
    pairs gives the user-visible overlap score useful resolution without a
    hidden tokenizer or downloadable model.
    """

    normalized = _normalized_text(value)
    latin = [f"w:{token}" for token in re.findall(r"[a-z0-9]+", normalized)]
    cjk_tokens: list[str] = []
    for run in re.findall(r"[\u3400-\u9fff]+", normalized):
        cjk_tokens.extend(f"c:{character}" for character in run)
        cjk_tokens.extend(f"b:{run[index:index + 2]}" for index in range(len(run) - 1))
    return [*latin, *cjk_tokens]


def grade_answer(answer: str, reference_answer: str) -> LocalGrade:
    """Grade by deterministic token overlap and explain every decision.

    An absent reference answer is ``ungraded`` rather than an implicit failure.
    Exact normalized text is always correct.  Otherwise the score is the
    multiset Dice coefficient and the documented threshold is applied.
    """

    normalized_answer = _normalized_text(answer)
    normalized_reference = _normalized_text(reference_answer)
    if not normalized_reference:
        return LocalGrade(
            outcome="ungraded",
            score=None,
            method="local_no_reference",
            explanation="未设置参考答案；本地规则无法自动判题，未改变复习进度。",
            matched_tokens=0,
            reference_tokens=0,
        )
    if not normalized_answer:
        reference_count = len(_grading_tokens(reference_answer))
        return LocalGrade(
            outcome="incorrect",
            score=0.0,
            method=LOCAL_GRADING_METHOD,
            explanation=(
                f"答案为空；本地文本重合分数 0.000，低于阈值 {LOCAL_GRADING_THRESHOLD:.2f}。"
                "该结果只比较文字，不判断语义。"
            ),
            matched_tokens=0,
            reference_tokens=reference_count,
        )
    if normalized_answer == normalized_reference:
        reference_count = len(_grading_tokens(reference_answer))
        return LocalGrade(
            outcome="correct",
            score=1.0,
            method=LOCAL_GRADING_METHOD,
            explanation="规范化后的答案与参考答案完全一致；本地文本重合分数 1.000。",
            matched_tokens=reference_count,
            reference_tokens=reference_count,
        )

    answer_counter = Counter(_grading_tokens(answer))
    reference_counter = Counter(_grading_tokens(reference_answer))
    overlap = sum((answer_counter & reference_counter).values())
    denominator = sum(answer_counter.values()) + sum(reference_counter.values())
    score = 0.0 if denominator == 0 else (2 * overlap) / denominator
    rounded_score = round(score, 6)
    outcome = "correct" if score >= LOCAL_GRADING_THRESHOLD else "incorrect"
    explanation = (
        f"本地规则匹配 {overlap}/{sum(reference_counter.values())} 个参考文本标记；"
        f"Dice 重合分数 {score:.3f}，{'达到' if outcome == 'correct' else '低于'}"
        f"阈值 {LOCAL_GRADING_THRESHOLD:.2f}。该规则只比较规范化文字，不判断语义。"
    )
    return LocalGrade(
        outcome=outcome,
        score=rounded_score,
        method=LOCAL_GRADING_METHOD,
        explanation=explanation,
        matched_tokens=overlap,
        reference_tokens=sum(reference_counter.values()),
    )


def normalize_utc_iso(value: str) -> str:
    """Validate an aware ISO timestamp and return canonical millisecond UTC."""

    raw = value.strip()
    if not raw:
        raise ValueError("timestamp is required")
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError("timestamp must be ISO 8601") from error
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("timestamp must include a timezone")
    return parsed.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def schedule_review(
    *,
    previous_interval_days: int,
    previous_correct_streak: int,
    correct: bool,
    now: datetime | None = None,
) -> ReviewSchedule:
    """Apply the documented local 1/3/7/doubling spaced-review schedule."""

    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None or current.utcoffset() is None:
        raise ValueError("review scheduling requires a timezone-aware datetime")
    current = current.astimezone(timezone.utc)
    if correct:
        streak = max(0, previous_correct_streak) + 1
        if streak == 1:
            interval = 1
        elif streak == 2:
            interval = 3
        elif streak == 3:
            interval = 7
        else:
            interval = min(MAX_REVIEW_INTERVAL_DAYS, max(7, previous_interval_days) * 2)
    else:
        streak = 0
        interval = 1
    review_at = (current + timedelta(days=interval)).isoformat(timespec="milliseconds").replace(
        "+00:00", "Z"
    )
    return ReviewSchedule(interval_days=interval, correct_streak=streak, review_at=review_at)
