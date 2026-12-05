"""Fail-closed binding of approved text to observed ASR word timestamps.

This module does not run speech recognition or invent timestamps. A caller must
provide per-word times from a separately qualified audio model. The approved
Audio Doc text is preserved only when its normalized token sequence exactly
matches the recognized sequence; mismatches require review.
"""

from __future__ import annotations

import math
import unicodedata
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence


APOSTROPHES = frozenset(("'", "’"))


class SubtitleAlignmentError(ValueError):
    """Raised when supplied timestamps cannot safely represent approved text."""


@dataclass(frozen=True)
class TimedToken:
    text: str
    start_s: float
    end_s: float


@dataclass(frozen=True)
class Cue:
    start_s: float
    end_s: float
    text: str


def _normalize_word(text: str) -> tuple[str, ...]:
    normalized = unicodedata.normalize("NFC", text)
    tokens: list[str] = []
    current: list[str] = []
    for index, char in enumerate(normalized):
        category = unicodedata.category(char)
        if category[0] in ("L", "N") or (category[0] == "M" and current):
            current.append(char)
        elif (char in APOSTROPHES and current and index + 1 < len(normalized)
              and unicodedata.category(normalized[index + 1])[0] == "L"):
            current.append(char)
        else:
            if current:
                tokens.append("".join(current).casefold())
                current.clear()
    if current:
        tokens.append("".join(current).casefold())
    return tuple(tokens)


def _approved_display_words(text: str) -> tuple[str, ...]:
    words: list[str] = []
    pending_prefix = ""
    for chunk in text.split():
        normalized = _normalize_word(chunk)
        if not normalized:
            if words:
                words[-1] += chunk
            else:
                pending_prefix += chunk
            continue
        _need(len(normalized) == 1,
              "approved Audio Doc has a whitespace token containing multiple words")
        words.append(pending_prefix + chunk)
        pending_prefix = ""
    if pending_prefix:
        _need(bool(words), "approved text contains no alignable words")
        words[-1] += pending_prefix
    return tuple(words)


def _display_width(text: str) -> int:
    # Combining marks do not consume a visible glyph cell.
    return sum(0 if unicodedata.combining(char) else 1 for char in text)


def align_approved_text(
    approved_text: str,
    recognized_words: Sequence[Mapping[str, Any]],
    *,
    audio_duration_s: float,
    max_chars: int = 42,
    max_duration_s: float = 4.0,
    max_lines: int = 2,
    max_gap_s: float = 0.9,
    timing_tolerance_s: float = 0.015,
) -> tuple[Cue, ...]:
    """Bind exact approved tokens to observed timed words and group captions.

    Each ``recognized_words`` item must have ``word``, ``start`` and ``end``.
    No token is added, dropped, reordered, transliterated, or paraphrased.
    """
    _need(isinstance(approved_text, str) and approved_text.strip(),
          "approved Audio Doc text is required")
    _need(max_chars >= 8 and max_lines in (1, 2), "caption layout bounds are invalid")
    _need(math.isfinite(max_duration_s) and max_duration_s > 0,
          "max_duration_s must be positive")
    _need(isinstance(audio_duration_s, (int, float))
          and not isinstance(audio_duration_s, bool)
          and math.isfinite(float(audio_duration_s)) and float(audio_duration_s) > 0,
          "measured prepared-audio duration must be positive")
    _need(math.isfinite(max_gap_s) and max_gap_s >= 0, "max_gap_s must be nonnegative")

    approved_words = _approved_display_words(approved_text)
    expected = tuple(_normalize_word(word)[0] for word in approved_words)
    _need(expected, "approved text contains no alignable words")
    tokens: list[TimedToken] = []
    prior_start = -math.inf
    prior_end = -math.inf
    for index, item in enumerate(recognized_words):
        _need(isinstance(item, Mapping), f"recognized word {index} must be an object")
        text = item.get("word")
        _need(isinstance(text, str) and text.strip(), f"recognized word {index} text is missing")
        normalized = _normalize_word(text)
        _need(len(normalized) == 1,
              f"recognized item {index} must contain exactly one word token")
        start = _finite(item.get("start"), f"recognized word {index}.start")
        end = _finite(item.get("end"), f"recognized word {index}.end")
        _need(start >= 0 and end > start, f"recognized word {index} has invalid bounds")
        _need(end <= float(audio_duration_s) + timing_tolerance_s,
              f"recognized word {index} ends after the prepared narration")
        _need(start + timing_tolerance_s >= prior_start,
              f"recognized word {index} start time is not monotonic")
        _need(start + timing_tolerance_s >= prior_end,
              f"recognized word {index} overlaps the preceding word")
        tokens.append(TimedToken(text.strip(), start, end))
        prior_start, prior_end = start, end

    actual = tuple(_normalize_word(item.text)[0] for item in tokens)
    if actual != expected:
        mismatch = next((i for i, pair in enumerate(zip(expected, actual)) if pair[0] != pair[1]),
                        min(len(expected), len(actual)))
        raise SubtitleAlignmentError(
            f"ASR text differs from approved Audio Doc at token {mismatch + 1}; review required"
        )

    # ASR contributes timing only; preserve exact approved spelling/punctuation.
    tokens = [TimedToken(approved_words[i], item.start_s, item.end_s)
              for i, item in enumerate(tokens)]

    groups: list[list[TimedToken]] = []
    current: list[TimedToken] = []
    for token in tokens:
        candidate = current + [token]
        text = " ".join(word.text for word in candidate)
        elapsed = token.end_s - candidate[0].start_s
        gap = token.start_s - current[-1].end_s if current else 0.0
        if current and (_display_width(text) > max_chars * max_lines
                        or elapsed > max_duration_s or gap > max_gap_s):
            groups.append(current)
            current = [token]
        else:
            current = candidate
    if current:
        groups.append(current)

    cues: list[Cue] = []
    for group in groups:
        lines = _wrap_words([token.text for token in group], max_chars, max_lines)
        cue = Cue(group[0].start_s, group[-1].end_s, "\n".join(lines))
        _need(cue.end_s > cue.start_s, "caption cue duration must be positive")
        if cues:
            _need(cue.start_s + timing_tolerance_s >= cues[-1].end_s,
                  "caption cues overlap; review source timing")
        cues.append(cue)
    return tuple(cues)


def render_srt(cues: Iterable[Cue]) -> str:
    rows: list[str] = []
    for index, cue in enumerate(cues, start=1):
        rows.extend((str(index), f"{_srt_time(cue.start_s)} --> {_srt_time(cue.end_s)}",
                     cue.text.replace("\n", "\n"), ""))
    return "\n".join(rows)


def render_ass(cues: Iterable[Cue], *, font_name: str = "Noto Sans Tamil",
               font_size: int = 56) -> str:
    """Render a minimal vertical-video ASS track with UTF-8 text preserved."""
    _need(bool(font_name.strip()), "font_name is required")
    _need(font_size >= 12, "font_size is too small")
    lines = [
        "[Script Info]", "ScriptType: v4.00+", "PlayResX: 1080", "PlayResY: 1920",
        "ScaledBorderAndShadow: yes", "WrapStyle: 2", "", "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Default,{font_name},{font_size},&H00FFFFFF,&H000000FF,&H00101010,&H80000000,0,0,1,3,1,2,56,56,150,1",
        "", "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for cue in cues:
        escaped = cue.text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")
        escaped = escaped.replace("\n", "\\N")
        lines.append(f"Dialogue: 0,{_ass_time(cue.start_s)},{_ass_time(cue.end_s)},Default,,0,0,0,,{escaped}")
    return "\n".join(lines) + "\n"


def _wrap_words(words: Sequence[str], max_chars: int, max_lines: int) -> list[str]:
    lines: list[str] = []
    current = ""
    for word in words:
        _need(_display_width(word) <= max_chars,
              "a single word exceeds the subtitle line limit")
        candidate = f"{current} {word}".strip()
        if current and _display_width(candidate) > max_chars:
            lines.append(current)
            current = word
        else:
            current = candidate
    if current:
        lines.append(current)
    _need(len(lines) <= max_lines, "approved phrase exceeds subtitle line limit")
    return lines


def _finite(value: Any, field: str) -> float:
    _need(isinstance(value, (int, float)) and not isinstance(value, bool), f"{field} must be numeric")
    result = float(value)
    _need(math.isfinite(result), f"{field} must be finite")
    return result


def _need(condition: bool, message: str) -> None:
    if not condition:
        raise SubtitleAlignmentError(message)


def _srt_time(seconds: float) -> str:
    milliseconds = round(seconds * 1000)
    hours, milliseconds = divmod(milliseconds, 3_600_000)
    minutes, milliseconds = divmod(milliseconds, 60_000)
    whole_seconds, milliseconds = divmod(milliseconds, 1000)
    return f"{hours:02d}:{minutes:02d}:{whole_seconds:02d},{milliseconds:03d}"


def _ass_time(seconds: float) -> str:
    centiseconds = round(seconds * 100)
    hours, centiseconds = divmod(centiseconds, 360_000)
    minutes, centiseconds = divmod(centiseconds, 6_000)
    whole_seconds, centiseconds = divmod(centiseconds, 100)
    return f"{hours}:{minutes:02d}:{whole_seconds:02d}.{centiseconds:02d}"
