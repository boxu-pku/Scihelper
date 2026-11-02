from __future__ import annotations

import pytest

from backend.researchapp.book_repository import (
    BOOK_BLOCK_TYPES,
    block_content_hash,
    normalize_typed_block,
)
from backend.researchapp.errors import ValidationFailure


VALID_BLOCKS = {
    "text": ("可追溯正文", {}),
    "heading": ("研究结论", {"level": 2}),
    "callout": ("固定版本提示", {"variant": "info", "title": "提示"}),
    "formula": (r"E=mc^2", {"displayMode": True}),
    "code": ("print('ok')", {"language": "python", "caption": "示例"}),
    "image": ("/brand/researchapp-mark.svg", {"alt": "来源图", "caption": "固定来源"}),
    "mermaid": ('flowchart LR\n A["来源"] --> B["结论"]', {"diagramKind": "flowchart"}),
    "quiz": ("正确来源是？", {
        "options": ["固定来源", "临时草稿"], "correctIndex": 0, "explanation": "见来源锚点",
    }),
    "flashcard": ("复习卡", {
        "cards": [{"id": "card-1", "front": "问题", "back": "答案"}],
    }),
    "timeline": ("版本时间线", {
        "events": [{"date": "v1", "title": "确认来源", "description": "固定版本"}],
    }),
    "deep_reading": ("深入阅读正文", {"recommendedReason": "核对证据"}),
    "user_note": ("我的理解", {}),
}


def test_all_twelve_launch_block_types_have_a_strict_valid_schema() -> None:
    assert tuple(VALID_BLOCKS) == BOOK_BLOCK_TYPES
    for block_type, (content, metadata) in VALID_BLOCKS.items():
        normalized_type, normalized_content, normalized_metadata = normalize_typed_block(
            block_type, content, metadata
        )
        assert normalized_type == block_type
        assert normalized_content == content
        assert isinstance(normalized_metadata, dict)
        assert len(block_content_hash(
            normalized_type, normalized_content, normalized_metadata, []
        )) == 64


@pytest.mark.parametrize(
    ("block_type", "content", "metadata"),
    [
        ("heading", "标题", {"level": 7}),
        ("callout", "提示", {"variant": "arbitrary"}),
        ("formula", r"\href{javascript:x}{x}", {}),
        ("code", "x", {"language": "python<script>"}),
        ("image", "javascript:alert(1)", {"alt": "危险图片"}),
        ("image", "https://tracking.example/private.png", {"alt": "隐式外联"}),
        ("mermaid", 'flowchart LR\n click A href "javascript:alert(1)"', {}),
        ("quiz", "问题", {"options": ["A"], "correctIndex": 0}),
        ("flashcard", "卡片", {"cards": [{"front": "只有正面"}]}),
        ("timeline", "时间线", {"events": []}),
        ("text", "正文", {"unexpected": True}),
    ],
)
def test_typed_blocks_reject_invalid_or_executable_payloads(
    block_type: str, content: str, metadata: dict,
) -> None:
    with pytest.raises(ValidationFailure):
        normalize_typed_block(block_type, content, metadata)


def test_historical_type_names_are_canonicalized_without_remaining_public_aliases() -> None:
    assert normalize_typed_block("section", "标题", {"level": 2})[0] == "heading"
    assert normalize_typed_block(
        "flash_cards", "卡片", {"cards": [{"id": "1", "front": "问", "back": "答"}]}
    )[0] == "flashcard"
    assert normalize_typed_block("deep_dive", "正文", {})[0] == "deep_reading"
