from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from rapidfuzz import fuzz

from app.services.normalize import normalize_art_id, normalize_name

# Short / generic tokens that must not drive a match alone.
_STOP = frozenset(
    {
        "bio",
        "mit",
        "und",
        "oder",
        "der",
        "die",
        "das",
        "von",
        "fuer",
        "fur",
        "je",
        "pro",
        "pack",
        "stk",
        "stueck",
        "frisch",
        "lose",
        "klassik",
        "classic",
        "light",
        "mini",
        "maxi",
        "xxl",
        "set",
        "inkl",
        "cm",
        "mm",
        "kg",
        "gr",
        # colors / weak adjectives — "rote" must not link Beete ↔ Paprika
        "rote",
        "roter",
        "rotes",
        "gruen",
        "gruene",
        "gelb",
        "gelbe",
        "weiss",
        "weisse",
        "schwarz",
        "schwarze",
        "frisch",
        "frische",
        "suss",
        "suess",
        "mild",
    }
)


@dataclass
class MatchResult:
    product_art_id: str
    offer_key: str
    score: float
    band: str
    reason: str


def score_band(score: float) -> str:
    if score >= 90:
        return "high"
    if score >= 80:
        return "medium"
    if score >= 72:
        return "low"
    return "none"


def significant_tokens(text: str) -> set[str]:
    return {tok for tok in text.split() if len(tok) >= 4 and tok not in _STOP}


def offer_title_text(offer: dict[str, Any]) -> str:
    """Title+brand only — packaging/descriptions create false positives."""
    parts = [
        offer.get("brand"),
        offer.get("title"),
        offer.get("offerTitle"),
    ]
    discount = offer.get("discount")
    if isinstance(discount, dict):
        parts.append(discount.get("title"))
    return normalize_name(" ".join(str(p) for p in parts if p))


def offer_search_text(offer: dict[str, Any]) -> str:
    # Kept for prepare_offer_for_match compatibility; matching uses title text.
    return offer_title_text(offer)


def offer_product_ids(offer: dict[str, Any]) -> list[str]:
    ids: list[str] = []
    for key in ("productIds", "product_ids"):
        values = offer.get(key) or []
        if isinstance(values, list):
            ids.extend(str(v) for v in values)
    for key in ("articleNumber", "wawiId", "codeInput", "art_id"):
        value = offer.get(key)
        if value:
            ids.append(str(value))
    # Do NOT use offer["id"] — campaign UUIDs / composite ids pollute exact match.
    return [normalize_art_id(v) for v in ids if normalize_art_id(v)]


def _shared_signal(product_name: str, title: str) -> tuple[bool, str]:
    """Require a real lexical anchor before accepting fuzzy scores."""
    p_tokens = significant_tokens(product_name)
    o_tokens = significant_tokens(title)
    overlap = p_tokens & o_tokens
    if overlap:
        return True, f"tokens={','.join(sorted(overlap)[:3])}"

    # Whole product name appears as token or substring of an offer token
    # (handles "orangen" ⊂ "bio orangen", "croissant" ⊂ "nuss nougat croissant").
    for ptok in product_name.split():
        if len(ptok) < 4 or ptok in _STOP:
            continue
        if ptok in o_tokens:
            return True, f"token={ptok}"
        for otok in o_tokens:
            if ptok in otok or otok in ptok:
                # Avoid tiny accidental embeds (e.g. "ei" in anything) — already len>=4
                if min(len(ptok), len(otok)) >= 4 and (
                    min(len(ptok), len(otok)) / max(len(ptok), len(otok)) >= 0.7
                ):
                    return True, f"embed={ptok}~{otok}"

    # Single-word grocery names: must appear as contiguous substring in title.
    if " " not in product_name and len(product_name) >= 4:
        if product_name in title.split() or f" {product_name} " in f" {title} ":
            return True, f"word={product_name}"

    return False, ""


def match_product_to_offers(
    product: dict[str, Any],
    offers: list[dict[str, Any]],
    *,
    min_score: float = 72.0,
    top_n: int = 5,
) -> list[MatchResult]:
    raw_name = str(product.get("name") or "")
    # Deposit / non-products
    if "pfand" in raw_name.casefold():
        return []

    product_art = normalize_art_id(product.get("art_id"))
    product_name = product.get("normalized_name") or normalize_name(raw_name)
    if not product_name:
        return []

    results: list[MatchResult] = []

    for offer in offers:
        offer_key = str(offer.get("_key") or offer.get("external_id") or offer.get("id") or "")
        best_score = 0.0
        reason = ""

        offer_ids = offer.get("_product_ids") or offer_product_ids(offer)
        if product_art and product_art in offer_ids:
            best_score = 100.0
            reason = f"exact art_id={product_art}"
        else:
            title = offer.get("_title_text") or offer_title_text(offer)
            if not title:
                continue
            ok, signal = _shared_signal(product_name, title)
            if not ok:
                continue
            # token_set only — partial_ratio on short names is garbage.
            token = float(fuzz.token_set_ratio(product_name, title))
            if token < min_score:
                continue
            best_score = token
            reason = f"fuzzy token={token:.0f} ({signal})"

        if best_score < min_score:
            continue
        band = score_band(best_score)
        if band == "none":
            continue
        results.append(
            MatchResult(
                product_art_id=str(product.get("art_id")),
                offer_key=offer_key,
                score=best_score,
                band=band,
                reason=reason,
            )
        )

    results.sort(key=lambda m: m.score, reverse=True)
    return results[:top_n]


def prepare_offer_for_match(offer: dict[str, Any]) -> dict[str, Any]:
    prepared = dict(offer)
    prepared["_title_text"] = offer_title_text(offer)
    prepared["_search_text"] = prepared["_title_text"]
    prepared["_product_ids"] = offer_product_ids(offer)
    return prepared
