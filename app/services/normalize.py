from __future__ import annotations

import re
import unicodedata

_UNIT_RE = re.compile(
    r"\b\d+([.,]\d+)?\s*(kg|g|mg|l|ml|cl|stk|stück|st\.?|pack|x)\b",
    re.IGNORECASE,
)
_NON_ALNUM_RE = re.compile(r"[^a-z0-9äöüß\s]+")
_SPACE_RE = re.compile(r"\s+")


def strip_accents(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value)
    return "".join(ch for ch in normalized if not unicodedata.combining(ch))


def normalize_name(value: str) -> str:
    text = value.casefold().replace("æ", "ae").replace("œ", "oe")
    text = text.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
    text = strip_accents(text)
    text = _UNIT_RE.sub(" ", text)
    text = _NON_ALNUM_RE.sub(" ", text)
    text = _SPACE_RE.sub(" ", text).strip()
    return text


def normalize_art_id(value: str | None) -> str:
    if not value:
        return ""
    digits = re.sub(r"\D", "", str(value))
    return digits.lstrip("0") or digits