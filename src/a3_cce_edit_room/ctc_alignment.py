"""Exact-transcript CTC forced alignment over caller-supplied model logits.

This module does not perform ASR or load model weights. A separately qualified
model adapter supplies frame-level log probabilities and tokenizer output. The
alignment path uses the CTC blank/repeat rules and preserves the supplied word
strings; it never estimates equal-duration timestamps.
"""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

import numpy as np


class CTCAlignmentError(ValueError):
    """The model logits or exact approved transcript cannot be aligned safely."""


def align_ctc_words(
    log_probabilities: Sequence[Sequence[float]] | np.ndarray,
    token_ids: Sequence[int],
    token_word_indices: Sequence[int],
    approved_words: Sequence[str],
    *,
    blank_id: int,
    frame_step_seconds: float,
    audio_duration_seconds: float,
    minimum_token_score: float,
) -> tuple[Mapping[str, Any], ...]:
    """Viterbi-align exact tokenizer IDs and return one timing per approved word.

    ``token_word_indices`` maps each tokenizer ID to its whitespace-word index.
    Tamil and Latin English IDs may come from different script-specific tokenizers;
    callers must pass the matching emission matrix and exact tokenization for each
    segment. A model adapter must preserve original approved spelling when it
    combines aligned words from multiple language segments. ``alignment_score``
    is the mean forced-path posterior for a token, not calibrated evidence that
    the supplied transcript is correct. Its threshold needs model/fixture
    calibration before production use.
    """
    try:
        emissions = np.asarray(log_probabilities, dtype=np.float64)
    except (TypeError, ValueError):
        raise CTCAlignmentError("CTC log probabilities are malformed") from None
    if (emissions.ndim != 2 or emissions.shape[0] < 1 or emissions.shape[1] < 2
            or not np.isfinite(emissions).all() or (emissions > 1e-6).any()):
        raise CTCAlignmentError("CTC emissions must be a finite frames-by-vocabulary log matrix")
    row_maxima = emissions.max(axis=1)
    log_normalizers = row_maxima + np.log(
        np.exp(emissions - row_maxima[:, None]).sum(axis=1)
    )
    if np.any(np.abs(log_normalizers) > 0.05):
        raise CTCAlignmentError("each CTC frame must contain normalized log probabilities")
    if (not isinstance(token_ids, Sequence) or isinstance(token_ids, (str, bytes))
            or not token_ids or any(type(value) is not int for value in token_ids)):
        raise CTCAlignmentError("transcript tokenizer IDs are missing or invalid")
    if type(blank_id) is not int or not 0 <= blank_id < emissions.shape[1]:
        raise CTCAlignmentError("CTC blank ID is outside the model vocabulary")
    if any(value < 0 or value >= emissions.shape[1] or value == blank_id for value in token_ids):
        raise CTCAlignmentError("transcript token ID is outside the vocabulary or equals blank")
    if (not isinstance(approved_words, Sequence) or isinstance(approved_words, (str, bytes))
            or not approved_words
            or any(not isinstance(word, str) or not word.strip() for word in approved_words)):
        raise CTCAlignmentError("exact approved words are required")
    if (not isinstance(token_word_indices, Sequence)
            or len(token_word_indices) != len(token_ids)
            or any(type(index) is not int for index in token_word_indices)):
        raise CTCAlignmentError("token-to-word mapping is malformed")
    if (token_word_indices[0] != 0
            or token_word_indices[-1] != len(approved_words) - 1
            or any(index < 0 or index >= len(approved_words) for index in token_word_indices)
            or any(right < left or right > left + 1
                   for left, right in zip(token_word_indices, token_word_indices[1:]))
            or any(index not in token_word_indices for index in range(len(approved_words)))):
        raise CTCAlignmentError("token-to-word mapping must cover each approved word in order")
    if type(frame_step_seconds) not in (int, float) or not math.isfinite(frame_step_seconds) or frame_step_seconds <= 0:
        raise CTCAlignmentError("frame step must be finite and positive")
    if (type(audio_duration_seconds) not in (int, float)
            or not math.isfinite(audio_duration_seconds) or audio_duration_seconds <= 0):
        raise CTCAlignmentError("measured prepared-audio duration must be finite and positive")
    if (type(minimum_token_score) not in (int, float)
            or not math.isfinite(minimum_token_score)
            or not 0 < minimum_token_score <= 1):
        raise CTCAlignmentError("an explicit token-score threshold from 0 to 1 is required")
    if emissions.shape[0] * frame_step_seconds > audio_duration_seconds + frame_step_seconds:
        raise CTCAlignmentError("CTC frame timeline exceeds the prepared-audio duration")

    extended = [blank_id]
    for token in token_ids:
        extended.extend((token, blank_id))
    states = len(extended)
    frame_count = emissions.shape[0]
    scores = np.full((frame_count, states), -np.inf, dtype=np.float64)
    back = np.full((frame_count, states), -1, dtype=np.int32)
    scores[0, 0] = emissions[0, blank_id]
    scores[0, 1] = emissions[0, token_ids[0]]

    for frame in range(1, frame_count):
        for state, label in enumerate(extended):
            best_previous = state
            best_score = scores[frame - 1, state]
            if state > 0 and scores[frame - 1, state - 1] > best_score:
                best_previous = state - 1
                best_score = scores[frame - 1, state - 1]
            if (state > 1 and label != blank_id and label != extended[state - 2]
                    and scores[frame - 1, state - 2] > best_score):
                best_previous = state - 2
                best_score = scores[frame - 1, state - 2]
            if math.isfinite(best_score):
                scores[frame, state] = best_score + emissions[frame, label]
                back[frame, state] = best_previous

    end_state = states - 1
    if scores[-1, end_state - 1] > scores[-1, end_state]:
        end_state -= 1
    if not math.isfinite(scores[-1, end_state]):
        raise CTCAlignmentError("CTC emissions cannot represent the exact transcript")

    path = [end_state]
    for frame in range(frame_count - 1, 0, -1):
        previous = int(back[frame, path[-1]])
        if previous < 0:
            raise CTCAlignmentError("CTC best path is incomplete")
        path.append(previous)
    path.reverse()

    token_frames: list[list[int]] = [[] for _ in token_ids]
    for frame, state in enumerate(path):
        if state % 2 == 1:
            token_frames[(state - 1) // 2].append(frame)
    token_results: list[tuple[float, float, float]] = []
    for index, frames in enumerate(token_frames):
        if not frames:
            raise CTCAlignmentError(f"transcript token {index + 1} has no aligned frames")
        probability = float(np.exp(emissions[frames, token_ids[index]]).mean())
        if probability < minimum_token_score:
            raise CTCAlignmentError(f"transcript token {index + 1} is below the alignment-score threshold")
        start = frames[0] * float(frame_step_seconds)
        end = min((frames[-1] + 1) * float(frame_step_seconds), float(audio_duration_seconds))
        if end <= start:
            raise CTCAlignmentError(f"transcript token {index + 1} has invalid aligned bounds")
        token_results.append((start, end, probability))

    words: list[Mapping[str, Any]] = []
    for word_index, word in enumerate(approved_words):
        group = [result for result, mapped in zip(token_results, token_word_indices)
                 if mapped == word_index]
        if not group:
            raise CTCAlignmentError(f"approved word {word_index + 1} has no aligned tokens")
        start = min(item[0] for item in group)
        end = max(item[1] for item in group)
        if end <= start:
            raise CTCAlignmentError(f"approved word {word_index + 1} has invalid aligned bounds")
        words.append({
            "word": word,
            "start": start,
            "end": end,
            "alignment_score": min(item[2] for item in group),
        })
    return tuple(words)
