"""Expressive prosody parser, audio crossfade stitcher, and smart clause chunker."""

from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np

_STRETCH_RE = re.compile(r"([a-zA-Z])\1{2,}")
_STRESS_SPLIT_RE = re.compile(r"(\*[^*\n]+\*)")
_URL_RE = re.compile(r"https?://(?:www\.)?([a-zA-Z0-9.-]+)(?:/[^\s]*)?", flags=re.IGNORECASE)


def sanitize_urls_for_speech(text: str) -> str:
    """Replace raw http(s):// URLs with their clean domain name before TTS."""
    return _URL_RE.sub(lambda m: m.group(1), text)

_STRETCH_OVERRIDES: dict[str, str] = {
    "see": "see",
    "yo": "yo",
    "no": "no",
    "so": "so",
    "um": "umm",
    "uh": "uh",
    "hm": "hmm",
    "bruh": "bruh",
    "way": "way",
}

_STANDALONE_FILLERS: set[str] = {
    "uh", "uhh", "um", "umm", "ugh", "wait", "hm", "hmm", "yo", "yoo", "yooo", "bruh", "oh", "ah",
}


@dataclass
class ProsodySegment:
    text: str
    speed: float
    gain_db: float = 0.0
    pre_pause_ms: int = 0
    is_stretched: bool = False
    is_stressed: bool = False
    is_exclamation: bool = False


def normalize_stretched_word(word: str) -> tuple[str, bool, int]:
    """Normalize 3+ repeated letters so Kokoro/espeak pronounces naturally."""
    matches = list(_STRETCH_RE.finditer(word))
    if not matches:
        return word, False, 0

    max_len = max(len(m.group(0)) for m in matches)

    def _repl(m: re.Match[str]) -> str:
        ch = m.group(1)
        low = ch.lower()
        # Keep double-e / double-m for natural pronunciation where appropriate
        if low in ("e", "m") and not any(c.isalpha() for c in word[m.end():]):
            return ch * 2
        return ch

    norm = _STRETCH_RE.sub(_repl, word)
    # Check known overrides on alpha core
    alpha = re.sub(r"[^a-zA-Z]", "", norm).lower()
    if alpha in _STRETCH_OVERRIDES:
        target = _STRETCH_OVERRIDES[alpha]
        # Preserve leading/trailing punctuation
        prefix = re.match(r"^[^a-zA-Z]*", word).group(0)  # type: ignore[union-attr]
        suffix = re.search(r"[^a-zA-Z]*$", word).group(0)  # type: ignore[union-attr]
        if word[len(prefix):len(prefix) + 1].isupper():
            target = target.capitalize()
        norm = f"{prefix}{target}{suffix}"
    return norm, True, max_len


def parse_prosody_segments(clause: str, base_speed: float = 1.05) -> list[ProsodySegment]:
    """Parse a spoken clause into prosody-annotated sub-segments."""
    from brain.router import extract_and_strip_actions
    from audio.text_normalizer import normalize_for_speech

    cleaned, _ = extract_and_strip_actions(clause)
    cleaned = sanitize_urls_for_speech(cleaned)
    cleaned = normalize_for_speech(cleaned).strip()
    if not cleaned:
        return []

    has_excl = "!" in cleaned
    has_stress = bool(_STRESS_SPLIT_RE.search(cleaned))
    has_stretch = bool(_STRETCH_RE.search(cleaned))

    # Fast single-segment path: avoid multi-chunk Kokoro calls when no stress/stretch is present
    if not has_stress and not has_stretch:
        return [
            ProsodySegment(
                text=cleaned,
                speed=round(base_speed * (1.07 if has_excl else 1.0), 3),
                gain_db=1.5 if has_excl else 0.0,
                is_exclamation=has_excl,
            )
        ]

    parts = [p for p in _STRESS_SPLIT_RE.split(cleaned) if p and p.strip()]
    segments: list[ProsodySegment] = []

    for part in parts:
        if part.startswith("*") and part.endswith("*") and len(part) > 2:
            inner = part[1:-1].strip()
            norm_words = []
            for w in inner.split():
                nw, _, _ = normalize_stretched_word(w)
                norm_words.append(nw)
            segments.append(
                ProsodySegment(
                    text=" ".join(norm_words),
                    speed=round(base_speed * 0.90, 3),
                    gain_db=2.5 + (0.5 if has_excl else 0.0),
                    pre_pause_ms=45,
                    is_stressed=True,
                    is_exclamation=has_excl,
                )
            )
            continue

        # Normal span: isolate stretched words into their own slowed micro-segments
        tokens = part.split()
        normal_buf: list[str] = []

        def _flush_normal() -> None:
            if not normal_buf:
                return
            sp = round(base_speed * (1.07 if has_excl else 1.0), 3)
            gain = 1.5 if has_excl else 0.0
            segments.append(
                ProsodySegment(
                    text=" ".join(normal_buf),
                    speed=sp,
                    gain_db=gain,
                    is_exclamation=has_excl,
                )
            )
            normal_buf.clear()

        for tok in tokens:
            norm_tok, is_stretch, rep_len = normalize_stretched_word(tok)
            if is_stretch:
                _flush_normal()
                factor = max(0.68, min(0.80, 0.84 - 0.02 * max(0, rep_len - 3)))
                segments.append(
                    ProsodySegment(
                        text=norm_tok,
                        speed=round(base_speed * factor, 3),
                        gain_db=1.0 if has_excl else 0.0,
                        is_stretched=True,
                        is_exclamation=has_excl,
                    )
                )
            else:
                normal_buf.append(norm_tok)

        _flush_normal()

    return segments


def pause_ms_for_punctuation(clause: str) -> int:
    """Return calibrated trailing silence duration in ms for a clause."""
    s = clause.strip()
    if s.endswith("..."):
        return 280
    if s.endswith("."):
        return 220
    if s.endswith("!") or s.endswith("?"):
        return 200
    if s.endswith(";") or s.endswith("—") or s.endswith("--"):
        return 150
    if s.endswith(","):
        return 110
    return 90


def stitch_audio_segments(
    segments: list[tuple[np.ndarray, int]],
    sample_rate: int = 24000,
    crossfade_ms: float = 12.0,
) -> np.ndarray:
    """Join float32 audio segments with micro-pauses, smooth crossfades, and safe peak norm."""
    if not segments:
        return np.array([], dtype=np.float32)

    xfade_samples = max(0, int(sample_rate * crossfade_ms / 1000.0))
    out: np.ndarray | None = None

    for audio, pre_pause_ms in segments:
        if len(audio) == 0:
            continue
        arr = np.nan_to_num(audio.astype(np.float32, copy=False), nan=0.0, posinf=0.0, neginf=0.0)
        if pre_pause_ms > 0 and out is not None:
            pause = np.zeros(int(sample_rate * pre_pause_ms / 1000.0), dtype=np.float32)
            out = np.concatenate([out, pause])

        if out is None:
            out = arr.copy()
        elif pre_pause_ms > 0 or xfade_samples == 0 or len(out) < xfade_samples or len(arr) < xfade_samples:
            out = np.concatenate([out, arr])
        else:
            fade_out = np.linspace(1.0, 0.0, xfade_samples, dtype=np.float32)
            fade_in = np.linspace(0.0, 1.0, xfade_samples, dtype=np.float32)
            overlap = out[-xfade_samples:] * fade_out + arr[:xfade_samples] * fade_in
            out = np.concatenate([out[:-xfade_samples], overlap, arr[xfade_samples:]])

    if out is None or len(out) == 0:
        return np.array([], dtype=np.float32)

    peak = float(np.max(np.abs(out)))
    if peak > 0.95:
        out = out * (0.95 / peak)
    return np.clip(out, -0.98, 0.98).astype(np.float32)


def trim_edge_silence(
    audio: np.ndarray,
    sample_rate: int = 24000,
    threshold: float = 0.004,
    pad_ms: int = 12,
) -> np.ndarray:
    """Trim leading and trailing near-silence from a Kokoro waveform down to pad_ms."""
    if len(audio) == 0:
        return audio
    abs_audio = np.abs(audio)
    above = np.where(abs_audio >= threshold)[0]
    if len(above) == 0:
        return np.array([], dtype=np.float32)
    pad_samples = max(0, int(sample_rate * pad_ms / 1000.0))
    start = max(0, int(above[0]) - pad_samples)
    end = min(len(audio), int(above[-1]) + 1 + pad_samples)
    return audio[start:end].astype(np.float32, copy=False)


class SmartClauseChunker:
    """Incrementally split streamed tokens on genuine sentence ends or long pauses."""

    def __init__(self, max_words: int = 60, min_soft_words: int = 12) -> None:
        self._buf = ""
        self._max_words = max_words
        self._min_soft_words = min_soft_words

    @staticmethod
    def _is_standalone_filler(text: str) -> bool:
        core = re.sub(r"[^a-zA-Z]", "", text).lower()
        if core in _STANDALONE_FILLERS:
            return True
        norm, is_s, _ = normalize_stretched_word(core)
        return is_s and norm.lower() in _STANDALONE_FILLERS

    def feed(self, token: str) -> list[str]:
        self._buf += token
        flushed: list[str] = []

        while self._buf:
            # 1. Hard breaks: ..., ., !, ?, \n
            m_hard = re.search(r"(\.\.\.|[.!?\n])(?=\s|$)", self._buf)
            # 2. Soft breaks: long comma clauses (>=12 words) or standalone interjections
            m_soft = re.search(r"([,;—:])(?=\s|$)", self._buf)

            if m_hard and (not m_soft or m_hard.start() <= m_soft.start()):
                idx = m_hard.end()
                clause = self._buf[:idx].strip()
                self._buf = self._buf[idx:].lstrip()
                if clause:
                    flushed.append(clause)
                continue

            if m_soft:
                idx = m_soft.end()
                candidate = self._buf[:idx].strip()
                word_count = len(candidate.split())
                if word_count >= self._min_soft_words or self._is_standalone_filler(candidate):
                    self._buf = self._buf[idx:].lstrip()
                    if candidate:
                        flushed.append(candidate)
                    continue

            # 3. High safety cap only for huge unpunctuated walls (>60 words)
            words = self._buf.split()
            if len(words) > self._max_words:
                chunk = " ".join(words[: self._max_words])
                self._buf = " ".join(words[self._max_words :])
                flushed.append(chunk)
                continue

            break

        return flushed

    def flush(self) -> list[str]:
        rem = self._buf.strip()
        self._buf = ""
        return [rem] if rem else []
