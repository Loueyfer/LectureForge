"""Language detection (lingua) and mapping to PostgreSQL full-text-search configurations."""

from __future__ import annotations

import logging
import re
from collections import Counter
from functools import lru_cache

log = logging.getLogger(__name__)

# ISO 639-1 -> built-in PostgreSQL text search configuration
PG_FTS_CONFIGS: dict[str, str] = {
    "ar": "arabic", "hy": "armenian", "eu": "basque", "ca": "catalan", "da": "danish", "nl": "dutch",
    "en": "english", "fi": "finnish", "fr": "french", "de": "german", "el": "greek", "hi": "hindi",
    "hu": "hungarian", "id": "indonesian", "ga": "irish", "it": "italian", "lt": "lithuanian",
    "ne": "nepali", "no": "norwegian", "nb": "norwegian", "pt": "portuguese", "ro": "romanian",
    "ru": "russian", "sr": "serbian", "es": "spanish", "sv": "swedish", "ta": "tamil", "tr": "turkish",
    "yi": "yiddish",
}

LANGUAGE_NAMES: dict[str, str] = {
    "en": "English", "de": "German", "fr": "French", "es": "Spanish", "it": "Italian", "pt": "Portuguese",
    "nl": "Dutch", "pl": "Polish", "cs": "Czech", "sv": "Swedish", "da": "Danish", "fi": "Finnish",
    "no": "Norwegian", "ru": "Russian", "uk": "Ukrainian", "tr": "Turkish", "ar": "Arabic", "fa": "Persian",
    "zh": "Chinese", "ja": "Japanese", "ko": "Korean", "el": "Greek", "hu": "Hungarian", "ro": "Romanian",
    "hi": "Hindi", "id": "Indonesian", "vi": "Vietnamese", "he": "Hebrew", "ca": "Catalan",
}

_SUPPORTED = list(LANGUAGE_NAMES)


def fts_config_for(lang: str | None) -> str:
    return PG_FTS_CONFIGS.get((lang or "").lower(), "simple")


def language_name(code: str | None) -> str:
    return LANGUAGE_NAMES.get((code or "").lower(), code or "English")


@lru_cache(maxsize=1)
def _detector():
    try:
        from lingua import IsoCode639_1, LanguageDetectorBuilder

        codes = []
        for c in _SUPPORTED:
            iso = getattr(IsoCode639_1, c.upper(), None)
            if iso is not None:
                codes.append(iso)
        return LanguageDetectorBuilder.from_iso_codes_639_1(*codes).with_preloaded_language_models().build()
    except Exception as e:  # noqa: BLE001
        log.warning("lingua unavailable (%s); using heuristic language detection", e)
        return None


_STOP = {
    "en": {"the", "and", "of", "to", "is", "in", "that", "for", "with", "are", "this", "be", "as", "on"},
    "de": {"der", "die", "das", "und", "ist", "nicht", "mit", "von", "den", "ein", "eine", "zu", "für", "auf", "wird", "sich"},
    "fr": {"le", "la", "les", "et", "est", "des", "une", "un", "pour", "dans", "que", "du", "sur"},
    "es": {"el", "la", "los", "las", "y", "es", "de", "que", "en", "una", "un", "para", "por", "con"},
    "it": {"il", "la", "che", "di", "e", "è", "per", "una", "un", "con", "sono", "della", "del"},
}


def _heuristic(text: str) -> tuple[str, float]:
    words = re.findall(r"\w+", text.lower())
    if not words:
        return "en", 0.0
    scores = {lang: sum(1 for w in words if w in stops) for lang, stops in _STOP.items()}
    best = max(scores, key=lambda k: scores[k])
    total = sum(scores.values()) or 1
    return best, scores[best] / total


def detect_language(text: str) -> tuple[str, float]:
    """Return (iso639-1 code, confidence 0..1)."""
    sample = text[:20000].strip()
    if len(sample) < 20:
        return "en", 0.0
    det = _detector()
    if det is None:
        return _heuristic(sample)
    values = det.compute_language_confidence_values(sample)
    if not values:
        return _heuristic(sample)
    top = values[0]
    return top.language.iso_code_639_1.name.lower(), float(top.value)


def detect_document_language(page_texts: list[str]) -> tuple[str, float]:
    """Majority language over pages, weighted by text length (robust to English quotes in German slides)."""
    weights: Counter[str] = Counter()
    confs: dict[str, list[float]] = {}
    for t in page_texts:
        if len(t.strip()) < 40:
            continue
        lang, conf = detect_language(t)
        weights[lang] += len(t)
        confs.setdefault(lang, []).append(conf)
    if not weights:
        return detect_language(" ".join(page_texts))
    lang, w = weights.most_common(1)[0]
    share = w / sum(weights.values())
    avg_conf = sum(confs[lang]) / len(confs[lang])
    return lang, round(min(1.0, share * avg_conf), 3)
