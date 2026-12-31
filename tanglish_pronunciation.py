"""
Wolfex Assistant - Tanglish Pronunciation Helper
Uses tanglish_analyzer.py's per-token language detection to respell ONLY the
Tanglish/Tamil-in-Latin-script words before they're spoken aloud - so Windows'
English text-to-speech voice pronounces them closer to correct, without touching
English words (so "think" doesn't get mangled just because it contains "th").

IMPORTANT: this only affects what gets SPOKEN, never what's displayed in the chat -
the original text stays exactly as typed/generated for the UI and logs.
"""

from tanglish_analyzer import analyze_text

# Substitutions applied only to tokens confidently identified as Tanglish.
# These nudge English TTS engines (which don't know Tamil phonology) toward
# closer-sounding pronunciations. Imperfect by nature - English voices can't
# truly produce Tamil retroflex sounds - but noticeably better than nothing.
RESPELL_RULES = [
    ("zh", "l"),    # retroflex approximant -> closest common English sound
    ("dh", "d"),    # voiced dental -> plain d (English "dh" digraph reads oddly)
    ("th", "t"),    # dental/retroflex t -> plain t (avoids English fricative "th" as in "think")
]

MIN_CONFIDENCE = 0.6  # only respell tokens the analyzer is reasonably sure are Tanglish


def _respell_word(word: str) -> str:
    out = word
    for pattern, replacement in RESPELL_RULES:
        out = out.replace(pattern, replacement)
    return out


def prepare_for_speech(text: str) -> str:
    """
    Takes Wolfex's reply text and returns a version with Tanglish words respelled
    for better TTS pronunciation. English words and punctuation pass through untouched.
    """
    if not text:
        return text

    analysis = analyze_text(text)
    original_words = text.split()

    if len(analysis.tokens) != len(original_words):
        # Safety fallback: if tokenization mismatches for any reason, just speak the original.
        return text

    respoken_words = []
    for original_word, token_analysis in zip(original_words, analysis.tokens):
        if token_analysis.label == "tanglish" and token_analysis.confidence >= MIN_CONFIDENCE:
            respoken_words.append(_respell_word(original_word))
        else:
            respoken_words.append(original_word)

    return " ".join(respoken_words)
