"""Pure text normalization and sentence chunking for low-latency TTS."""

from __future__ import annotations

import re

_WHITESPACE_RE = re.compile(r"\s+")
_ASTERISK_RE = re.compile(r"\*+")
_CLAUSE_SPLIT_RE = re.compile(r"(?:(?<=[,;:\u2014])|(?<=\s-))\s+")
_CLOSING_PUNCT = "\"'”’)]"
_ABBREVIATIONS = frozenset({
    "mr", "mrs", "ms", "dr", "prof", "sr", "jr", "st", "vs",
    "etc", "e.g", "i.e", "fig", "no", "vol", "inc", "ltd", "co",
})


def has_speakable_content(text: str) -> bool:
    """Return True if the text contains at least one alphanumeric character."""
    return any(ch.isalnum() for ch in text)


def _should_keep_period_with_next(word: str, is_first_word_in_sentence: bool) -> bool:
    """Return True when a trailing period is an abbreviation, initial, or list number."""
    core = word.rstrip(_CLOSING_PUNCT)
    if not core.endswith("."):
        return False
    token = core.rstrip(".").lstrip("\"'“‘([")
    if not token:
        return False
    if token.lower() in _ABBREVIATIONS:
        return True
    if len(token) == 1 and token.isupper():
        return True
    if is_first_word_in_sentence and token.isdigit():
        return True
    return False


def _split_sentences(cleaned: str) -> list[str]:
    """Split normalized text into sentences without breaking abbreviations or list numbers."""
    sentences: list[str] = []
    for line in cleaned.splitlines():
        line = line.strip()
        if not line:
            continue
        current_words: list[str] = []
        for word in line.split(" "):
            if not word:
                continue
            current_words.append(word)
            core = word.rstrip(_CLOSING_PUNCT)
            if not core:
                continue
            last_char = core[-1]
            if last_char in ("!", "?"):
                sentences.append(" ".join(current_words))
                current_words = []
            elif last_char == ".":
                if not _should_keep_period_with_next(word, len(current_words) == 1):
                    sentences.append(" ".join(current_words))
                    current_words = []
        if current_words:
            sentences.append(" ".join(current_words))
    return sentences


def normalize_clipboard_text(raw_text: str) -> str:
    """Strip asterisks, collapse excessive whitespace, and strip surrounding blanks."""
    if not raw_text:
        return ""
    # Preserve paragraph breaks as single newlines before sentence splitting
    lines = [
        _WHITESPACE_RE.sub(" ", _ASTERISK_RE.sub("", line)).strip()
        for line in raw_text.splitlines()
    ]
    return "\n".join(line for line in lines if line)


def _split_long_segment(segment: str, max_chars: int) -> list[str]:
    """Split a long sentence on clause boundaries, then word boundaries."""
    if len(segment) <= max_chars:
        return [segment]

    parts: list[str] = []
    clauses = _CLAUSE_SPLIT_RE.split(segment)
    current = ""

    for clause in clauses:
        candidate = f"{current} {clause}".strip() if current else clause
        if len(candidate) <= max_chars:
            current = candidate
            continue

        if current:
            parts.append(current)
            current = ""

        if len(clause) <= max_chars:
            current = clause
            continue

        # Fallback: split by words
        words = clause.split(" ")
        word_buf = ""
        for word in words:
            word_cand = f"{word_buf} {word}".strip() if word_buf else word
            if len(word_cand) <= max_chars:
                word_buf = word_cand
            else:
                if word_buf:
                    parts.append(word_buf)
                word_buf = word
        if word_buf:
            current = word_buf

    if current:
        parts.append(current)

    return parts


def chunk_text_for_tts(
    raw_text: str,
    first_chunk_max_chars: int = 120,
    max_chunk_chars: int = 320,
) -> list[str]:
    """Split text into TTS chunks with a small first chunk for fast TTFA."""
    cleaned = normalize_clipboard_text(raw_text)
    if not cleaned:
        return []

    raw_sentences = [
        s for s in _split_sentences(cleaned) if has_speakable_content(s)
    ]
    if not raw_sentences:
        return []

    chunks: list[str] = []
    for sentence in raw_sentences:
        limit = first_chunk_max_chars if not chunks else max_chunk_chars
        split_parts = [
            part for part in _split_long_segment(sentence, limit)
            if has_speakable_content(part)
        ]
        for part in split_parts:
            if (
                chunks
                and len(chunks) > 1
                and len(chunks[-1]) + 1 + len(part) <= max_chunk_chars
            ):
                chunks[-1] = f"{chunks[-1]} {part}"
            else:
                chunks.append(part)

    return chunks

