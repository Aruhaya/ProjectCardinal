"""
Smart TTS Speech Normalizer: converts currencies, slashes, rates, markdown
bullets, hyphens, ranges, URLs, and symbols into crisp spoken English while
preserving single-word *vocal stress* markers for the prosody engine.
"""

from __future__ import annotations

import re

_URL_RE = re.compile(r"https?://(?:www\.)?([a-zA-Z0-9.-]+)(?:/[^\s)]*)?", flags=re.IGNORECASE)

_RATE_SUFFIXES: dict[str, str] = {
    "mo": "per month",
    "month": "per month",
    "yr": "per year",
    "year": "per year",
    "wk": "per week",
    "week": "per week",
    "day": "per day",
    "hr": "per hour",
    "h": "per hour",
    "sec": "per second",
    "s": "per second",
}

_CURRENCY_SYMBOLS: dict[str, tuple[str, str, str]] = {
    "$": ("dollar", "dollars", "cents"),
    "₹": ("rupee", "rupees", "paise"),
    "€": ("euro", "euros", "cents"),
    "£": ("pound", "pounds", "pence"),
}


def _expand_currency_match(m: re.Match[str]) -> str:
    sym = m.group(1)
    amount = m.group(2).replace(",", "")
    rate = (m.group(3) or "").lower()
    singular, plural, sub_unit = _CURRENCY_SYMBOLS[sym]

    if "." in amount:
        whole_str, frac_str = amount.split(".", 1)
        whole = int(whole_str or "0")
        frac = int((frac_str + "00")[:2])
        unit = singular if whole == 1 else plural
        spoken = f"{whole} {unit} and {frac} {sub_unit}" if frac > 0 else f"{whole} {unit}"
    else:
        whole = int(amount or "0")
        unit = singular if whole == 1 else plural
        spoken = f"{whole} {unit}"

    if rate and rate in _RATE_SUFFIXES:
        spoken = f"{spoken} {_RATE_SUFFIXES[rate]}"
    return spoken


def normalize_for_speech(text: str) -> str:
    """Transform Markdown/symbols/rates into clean spoken English for Kokoro TTS."""
    if not text:
        return ""

    s = text.replace("\r\n", "\n")

    # 1. Replace raw URLs with clean domain names
    s = _URL_RE.sub(lambda m: m.group(1), s)

    # 2. Strip markdown code fences, inline code, headings, and bold (**text**)
    s = re.sub(r"```[\s\S]*?```", " code snippet ", s)
    s = re.sub(r"`([^`]+)`", r"\1", s)
    s = re.sub(r"(?m)^\s{0,3}#{1,6}\s+", "", s)
    s = re.sub(r"\*\*([^*\n]+)\*\*", r"\1", s)
    s = re.sub(r"__([^_\n]+)__", r"\1", s)

    # 3. Convert bullet list prefixes (- , * , • , 1. ) cleanly without speaking hyphen/asterisk
    lines: list[str] = []
    for line in s.split("\n"):
        stripped = line.strip()
        if not stripped:
            continue
        cleaned_line = re.sub(r"^(?:[-*•]+|\d+[.)])\s+", "", stripped)
        lines.append(cleaned_line)
    # Join multi-line bullets with sentence pause if line doesn't end in punctuation
    joined_lines: list[str] = []
    for idx, ln in enumerate(lines):
        if idx < len(lines) - 1 and ln and ln[-1] not in ".!?,;:":
            joined_lines.append(ln + ".")
        else:
            joined_lines.append(ln)
    s = " ".join(joined_lines)

    # 4. Expand currency + optional rate ($200/mo, $19.99/yr, ₹500, €40, £20)
    s = re.sub(
        r"([$₹€£])\s*(\d[\d,]*(?:\.\d{1,2})?)(?:\s*/\s*(mo|month|yr|year|wk|week|day|hr|sec|s)\b)?",
        _expand_currency_match,
        s,
        flags=re.IGNORECASE,
    )

    # 5. Expand common speed/rate units before generic slash rules
    s = re.sub(r"\bkm\s*/\s*h\b", "kilometers per hour", s, flags=re.IGNORECASE)
    s = re.sub(r"\btok\s*/\s*s\b", "tokens per second", s, flags=re.IGNORECASE)
    s = re.sub(
        r"(?<=\w)\s*/\s*(mo|month|yr|year|wk|week|day|hr|sec|s)\b",
        lambda m: f" {_RATE_SUFFIXES[m.group(1).lower()]}",
        s,
        flags=re.IGNORECASE,
    )

    # 6. Expand non-unit slashes cleanly (never read "slash")
    s = re.sub(r"\band\s*/\s*or\b", "and or", s, flags=re.IGNORECASE)
    s = re.sub(r"\byes\s*/\s*no\b", "yes or no", s, flags=re.IGNORECASE)
    s = re.sub(r"(\d+)\s*/\s*(\d+)", r"\1 \2", s)
    s = re.sub(r"([a-zA-Z]+)\s*/\s*([a-zA-Z]+)", r"\1 or \2", s)
    s = s.replace("/", ", ")

    # 7. Temperatures, percentages, and symbols
    s = re.sub(r"°\s*C\b", " degrees Celsius", s, flags=re.IGNORECASE)
    s = re.sub(r"°\s*F\b", " degrees Fahrenheit", s, flags=re.IGNORECASE)
    s = s.replace("°", " degrees")
    s = re.sub(r"(\d)\s*%", r"\1 percent", s)
    s = s.replace("%", " percent")
    s = re.sub(r"\s*->\s*|\s*→\s*", " to ", s)
    s = re.sub(r"\s*&\s*", " and ", s)
    s = re.sub(r"~\s*(\d)", r"about \1", s)
    s = re.sub(r"(?<!\w)@(?!\s)", "at ", s)

    # 8. Smart hyphens & dashes (never speak literal "hyphen")
    # Time/number ranges: 3:45-4:45, 10-20
    s = re.sub(r"(\d+(?::\d{2})?)\s*[-–]\s*(\d+(?::\d{2})?)", r"\1 to \2", s)
    # Spaced dashes: " - ", " — ", " -- " -> comma pause
    s = re.sub(r"\s+(?:--|—|–|-)\s+", ", ", s)
    # Negative numbers before digits: -5, -10
    s = re.sub(r"(?<![a-zA-Z0-9])-(\d)", r"minus \1", s)
    # Compound words: well-known -> well known
    s = re.sub(r"([a-zA-Z0-9])-([a-zA-Z0-9])", r"\1 \2", s)

    # 9. Clean stray symbols while preserving single-word *stress* italics
    s = s.replace("|", ", ").replace("_", " ")
    # Protect single-word *stress* spans, strip any stray asterisks, then restore
    s = re.sub(r"\*([^\s*]+)\*", "\x00S\\1\x01", s)
    s = s.replace("*", "")
    s = re.sub(r"\x00S([^\x01]+)\x01", r"*\1*", s)

    # Collapse whitespace & tidy punctuation spacing
    s = re.sub(r"\s+([,.!?;:])", r"\1", s)
    s = re.sub(r" {2,}", " ", s).strip()
    return s
