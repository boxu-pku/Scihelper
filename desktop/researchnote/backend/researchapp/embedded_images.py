"""Conservative embedded raster inspection and rewriting for legacy imports.

Preview and import must make the same decision for every Data URL.  The
scanner therefore treats the complete URL-shaped token as one occurrence,
validates it before invoking any storage callback, and replaces an invalid
occurrence atomically with a neutral URL during import.
"""

from __future__ import annotations

import base64
import binascii
from collections import Counter
from dataclasses import dataclass
import hashlib
import re
from typing import Any, Callable


MAX_EMBEDDED_RASTER_BYTES = 50 * 1024 * 1024
MAX_EMBEDDED_IMAGE_OCCURRENCES = 512
MAX_TOTAL_DECODED_IMAGE_BYTES = 256 * 1024 * 1024
NEUTRAL_IMAGE_PLACEHOLDER = "about:blank#researchapp-unsupported-embedded-image"

RASTER_MEDIA_TYPES = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "gif": "image/gif",
    "webp": "image/webp",
    "avif": "image/avif",
}

# Quotes, whitespace and HTML tag boundaries terminate a URL in every legacy
# content surface we support.  Crucially, punctuation such as ``!`` is not a
# terminator: a malformed suffix stays part of the candidate and can never be
# left behind after a valid-looking prefix is extracted.  Start at
# ``data:image`` rather than requiring the slash so malformed image Data URLs
# are neutralized too; otherwise a value such as ``data:image;base64,...``
# would survive in a migrated entity even though it is unsafe to render.
DATA_IMAGE_CANDIDATE_PATTERN = re.compile(
    r"data:image[^\s\"'<>)}\]]*",
    re.IGNORECASE,
)
DATA_IMAGE_HEADER_PATTERN = re.compile(
    r"data:image/(?P<subtype>[^;,]+)(?P<parameters>(?:;[^,]*)?),(?P<payload>.*)",
    re.IGNORECASE | re.DOTALL,
)


@dataclass(frozen=True)
class EmbeddedRaster:
    data: bytes
    digest: str
    media_type: str

    @property
    def size(self) -> int:
        return len(self.data)


@dataclass(frozen=True)
class EmbeddedImageStats:
    occurrences: int
    extractable_occurrences: int
    unique_blobs: int
    decoded_bytes: int
    issues: dict[str, int]

    @property
    def unsupported_occurrences(self) -> int:
        return self.occurrences - self.extractable_occurrences


@dataclass(frozen=True)
class EmbeddedImageTransform:
    value: Any
    stats: EmbeddedImageStats


ExtractCallback = Callable[[EmbeddedRaster], str]


def _matches_magic(media_type: str, payload: bytes) -> bool:
    if media_type == "image/png":
        return payload.startswith(b"\x89PNG\r\n\x1a\n")
    if media_type == "image/jpeg":
        return payload.startswith(b"\xff\xd8\xff")
    if media_type == "image/gif":
        return payload.startswith((b"GIF87a", b"GIF89a"))
    if media_type == "image/webp":
        return len(payload) >= 12 and payload[:4] == b"RIFF" and payload[8:12] == b"WEBP"
    if media_type == "image/avif":
        if len(payload) < 16 or payload[4:8] != b"ftyp":
            return False
        box_size = int.from_bytes(payload[:4], "big")
        if box_size < 16 or box_size > len(payload):
            return False
        brands = payload[8:12] + payload[16:box_size]
        return any(brands[index:index + 4] in {b"avif", b"avis"} for index in range(0, len(brands), 4))
    return False


def _decoded_size_hint(encoded: str) -> int | None:
    """Return the exact decoded length implied by padded base64, if possible."""

    if not encoded or len(encoded) % 4:
        return None
    padding = 2 if encoded.endswith("==") else 1 if encoded.endswith("=") else 0
    return (len(encoded) // 4) * 3 - padding


def _parse_candidate(
    candidate: str,
    *,
    max_image_bytes: int,
    remaining_total_bytes: int,
) -> tuple[EmbeddedRaster | None, str | None]:
    match = DATA_IMAGE_HEADER_PATTERN.fullmatch(candidate)
    if match is None:
        return None, "invalid_data_url"
    subtype = match.group("subtype").lower()
    if subtype.startswith("svg"):
        return None, "svg"
    media_type = RASTER_MEDIA_TYPES.get(subtype)
    if media_type is None:
        return None, "unsupported_media_type"
    if match.group("parameters").lower() != ";base64":
        return None, "non_base64"
    encoded = match.group("payload")
    if not encoded:
        return None, "empty_payload"

    # Reject oversized candidates without asking the decoder to allocate their
    # payload.  The encoded-length bound is intentionally checked first.
    max_encoded_length = ((max_image_bytes + 2) // 3) * 4
    if len(encoded) > max_encoded_length:
        return None, "too_large"
    decoded_size = _decoded_size_hint(encoded)
    if decoded_size is None:
        return None, "invalid_base64"
    if decoded_size > max_image_bytes:
        return None, "too_large"
    if decoded_size > remaining_total_bytes:
        return None, "total_decoded_limit"
    try:
        payload = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        return None, "invalid_base64"
    if not payload:
        return None, "empty_payload"
    if len(payload) != decoded_size:
        return None, "invalid_base64"
    if not _matches_magic(media_type, payload):
        return None, "mime_mismatch"
    return EmbeddedRaster(
        data=payload,
        digest=hashlib.sha256(payload).hexdigest(),
        media_type=media_type,
    ), None


def transform_embedded_images(
    value: Any,
    *,
    on_extract: ExtractCallback | None = None,
    neutralize_invalid: bool = False,
    max_image_bytes: int = MAX_EMBEDDED_RASTER_BYTES,
    max_occurrences: int = MAX_EMBEDDED_IMAGE_OCCURRENCES,
    max_total_decoded_bytes: int = MAX_TOTAL_DECODED_IMAGE_BYTES,
) -> EmbeddedImageTransform:
    """Inspect or rewrite all image Data URLs in an arbitrary JSON value.

    ``on_extract`` is called only after strict validation succeeds.  Invalid
    candidates are retained during preview and replaced as one complete token
    during import.  The input value is never mutated.
    """

    issues: Counter[str] = Counter()
    occurrence_count = 0
    extractable_count = 0
    decoded_bytes = 0
    unique_digests: set[str] = set()

    def rewrite_text(text: str) -> str:
        nonlocal occurrence_count, extractable_count, decoded_bytes
        parts: list[str] = []
        cursor = 0
        for match in DATA_IMAGE_CANDIDATE_PATTERN.finditer(text):
            parts.append(text[cursor:match.start()])
            candidate = match.group(0)
            occurrence_count += 1
            if occurrence_count > max_occurrences:
                raster = None
                issue = "too_many_images"
            else:
                raster, issue = _parse_candidate(
                    candidate,
                    max_image_bytes=max_image_bytes,
                    remaining_total_bytes=max_total_decoded_bytes - decoded_bytes,
                )
            if raster is None:
                issues[issue or "invalid_data_url"] += 1
                parts.append(NEUTRAL_IMAGE_PLACEHOLDER if neutralize_invalid else candidate)
            else:
                extractable_count += 1
                decoded_bytes += raster.size
                unique_digests.add(raster.digest)
                parts.append(on_extract(raster) if on_extract is not None else candidate)
            cursor = match.end()
        parts.append(text[cursor:])
        return "".join(parts)

    def rewrite(node: Any) -> Any:
        if isinstance(node, str):
            return rewrite_text(node)
        if isinstance(node, list):
            return [rewrite(item) for item in node]
        if isinstance(node, dict):
            return {key: rewrite(item) for key, item in node.items()}
        return node

    rewritten = rewrite(value)
    return EmbeddedImageTransform(
        value=rewritten,
        stats=EmbeddedImageStats(
            occurrences=occurrence_count,
            extractable_occurrences=extractable_count,
            unique_blobs=len(unique_digests),
            decoded_bytes=decoded_bytes,
            issues=dict(sorted(issues.items())),
        ),
    )
