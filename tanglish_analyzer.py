"""
tanglish_analyzer.py
=====================
A lightweight Tanglish (Tamil-English code-mixed, Latin script) analysis toolkit.

What it does:
1. Token-level language ID (English vs Tanglish/Tamil-in-Latin-script vs mixed)
2. Phonetic breakdown of Tanglish tokens using known transliteration conventions
   (zh -> ழ, th -> த/ட, dh -> த், etc.)
3. Rough IPA approximation per token — useful as a preprocessing step before
   feeding text to a TTS engine, or as a feature extractor for an NLU/intent model.
4. A small common-word dictionary for higher-confidence detection.

This is a rule-based / heuristic system (not a trained model). It's meant as a
starting scaffold you can extend with a real classifier (e.g. fastText langid,
or a fine-tuned small transformer) once you have labeled data.

Usage:
    python tanglish_analyzer.py "eppadi irukka machi, all good ah?"
    or import and use analyze_text() / analyze_token()
"""

import re
import sys
from dataclasses import dataclass, field
from typing import List

# ---------------------------------------------------------------------------
# 1. Known Tanglish / Tamil-in-Latin-script vocabulary (extend this as needed)
# ---------------------------------------------------------------------------
TANGLISH_WORDS = {
    "machi", "da", "di", "dei", "seri", "vaa", "po", "poda", "podi",
    "eppadi", "irukka", "irukku", "nalla", "nalladhu", "romba", "konjam",
    "enna", "yenna", "epdi", "vera", "level", "mokka", "mass", "semma",
    "kalakku", "kalakkal", "thala", "thalaiva", "sapadu", "saapadu",
    "kaasu", "veetu", "veedu", "amma", "appa", "anna", "akka", "thambi",
    "thangachi", "nanba", "nanban", "friend", "namma", "ungalukku",
    "enakku", "unakku", "avanukku", "ivalukku", "vandhu", "poyi",
    "sonna", "sollu", "ketkurathu",
    "paakalam", "paaru", "paathukalam", "theriyuma", "theriyala",
    "puriyala", "purinjidhu", "aiyo", "aiyyo", "sathiyama", "vera level",
    "oorukku", "ooru", "kadavul", "sir", "boss", "bro",
}

# Transliteration substrings that strongly signal Tamil phonology in Latin script
TAMIL_PHONETIC_MARKERS = {
    "zh": "ழ (retroflex approximant, like 'r' in American 'butter' pulled back)",
    "ndr": "ன்ற் cluster (nasal + retroflex, common in verb endings)",
    "th": "த/ட dental or retroflex 't', softer than English 'th' in 'think'",
    "dh": "த் voiced dental, close to 'd' in 'this'",
    "ng": "ங் velar nasal, like 'ng' in 'song'",
    "ai": "ஐ diphthong, like 'ai' in 'aisle'",
    "aa": "ஆ long 'a', like 'a' in 'father'",
    "oo": "ஊ long 'u', like 'oo' in 'boot'",
}

ENGLISH_STOPWORDS = {
    "the", "is", "are", "you", "i", "a", "an", "to", "and", "of", "in",
    "on", "for", "with", "this", "that", "it", "was", "be", "have",
    "good", "all", "ok", "okay", "yes", "no", "please", "thanks",
}


@dataclass
class TokenAnalysis:
    token: str
    label: str                 # "english" | "tanglish" | "ambiguous" | "punct/number"
    confidence: float
    phonetic_notes: List[str] = field(default_factory=list)
    ipa_guess: str = ""


@dataclass
class TextAnalysis:
    tokens: List[TokenAnalysis]
    mix_ratio: float           # fraction of tokens classified as tanglish
    summary: str


# ---------------------------------------------------------------------------
# 2. Core detection logic
# ---------------------------------------------------------------------------
def _looks_like_english(word: str) -> bool:
    return word.lower() in ENGLISH_STOPWORDS or (
        word.isalpha() and word.lower() not in TANGLISH_WORDS
        and not any(marker in word.lower() for marker in TAMIL_PHONETIC_MARKERS)
    )


def _phonetic_notes_for(word: str) -> List[str]:
    notes = []
    lw = word.lower()
    for marker, note in TAMIL_PHONETIC_MARKERS.items():
        if marker in lw:
            notes.append(f"'{marker}' -> {note}")
    return notes


def _rough_ipa(word: str) -> str:
    """
    Very rough IPA-style approximation based on common transliteration
    conventions. This is heuristic, not a real grapheme-to-phoneme model.
    """
    lw = word.lower()
    repl = [
        ("zh", "ɻ"), ("ng", "ŋ"), ("th", "t̪"), ("dh", "d̪"),
        ("aa", "aː"), ("oo", "uː"), ("ee", "iː"), ("ai", "aɪ"),
        ("kh", "k"), ("ch", "tʃ"), ("sh", "ʃ"),
    ]
    out = lw
    for a, b in repl:
        out = out.replace(a, b)
    return f"/{out}/"


def analyze_token(word: str) -> TokenAnalysis:
    stripped = re.sub(r"[^\w']", "", word)
    if not stripped:
        return TokenAnalysis(token=word, label="punct/number", confidence=1.0)
    if stripped.isdigit():
        return TokenAnalysis(token=word, label="punct/number", confidence=1.0)

    lw = stripped.lower()
    if lw in TANGLISH_WORDS:
        return TokenAnalysis(
            token=word, label="tanglish", confidence=0.95,
            phonetic_notes=_phonetic_notes_for(lw), ipa_guess=_rough_ipa(lw),
        )

    has_marker = any(m in lw for m in TAMIL_PHONETIC_MARKERS)
    if has_marker and lw not in ENGLISH_STOPWORDS:
        return TokenAnalysis(
            token=word, label="tanglish", confidence=0.65,
            phonetic_notes=_phonetic_notes_for(lw), ipa_guess=_rough_ipa(lw),
        )

    if _looks_like_english(lw):
        return TokenAnalysis(token=word, label="english", confidence=0.85)

    return TokenAnalysis(token=word, label="ambiguous", confidence=0.4,
                          ipa_guess=_rough_ipa(lw))


def analyze_text(text: str) -> TextAnalysis:
    words = text.split()
    analyses = [analyze_token(w) for w in words]
    real_tokens = [a for a in analyses if a.label != "punct/number"]
    tanglish_count = sum(1 for a in real_tokens if a.label == "tanglish")
    mix_ratio = tanglish_count / len(real_tokens) if real_tokens else 0.0

    if mix_ratio == 0:
        summary = "Looks like plain English."
    elif mix_ratio > 0.6:
        summary = "Heavily Tamil-leaning Tanglish."
    elif mix_ratio > 0.2:
        summary = "Balanced Tanglish code-mixing."
    else:
        summary = "Mostly English with light Tanglish sprinkled in."

    return TextAnalysis(tokens=analyses, mix_ratio=mix_ratio, summary=summary)


# ---------------------------------------------------------------------------
# 3. CLI / demo
# ---------------------------------------------------------------------------
def _print_report(result: TextAnalysis) -> None:
    print(f"\nSummary: {result.summary}  (tanglish ratio: {result.mix_ratio:.0%})\n")
    print(f"{'token':<15}{'label':<12}{'conf':<7}{'ipa':<12}notes")
    print("-" * 70)
    for t in result.tokens:
        notes = "; ".join(t.phonetic_notes)
        print(f"{t.token:<15}{t.label:<12}{t.confidence:<7.2f}{t.ipa_guess:<12}{notes}")


if __name__ == "__main__":
    if len(sys.argv) > 1:
        input_text = " ".join(sys.argv[1:])
    else:
        input_text = "eppadi irukka machi, all good ah? naan romba busy ippo"
        print(f"(no input given, using demo sentence)\nInput: {input_text}")

    result = analyze_text(input_text)
    _print_report(result)
