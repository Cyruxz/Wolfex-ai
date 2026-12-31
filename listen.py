"""
Wolfex Assistant - Listening (Speech to Text)
Records audio from your microphone and transcribes it using OpenAI's Whisper.
Runs on GPU if available. Configured for Tanglish (mixed Tamil + English).
Split into record_audio() + transcribe_audio() so speaker_id.py can verify the SAME
recording that gets transcribed, instead of recording twice.
"""

import os
import time

import speech_recognition as sr
import whisper
import numpy as np
import torch

# Both settings can be changed without editing code (set before starting Wolfex):
#   PowerShell:  $env:WOLFEX_WHISPER_MODEL="medium"; py -3.11 desktop_app.py
#
# WHISPER_LANGUAGE: "en" forces English mode. In testing, auto-detect misfired on
# short Tanglish clips (garbled Tamil script, even Arabic characters), while forcing "en"
# made Whisper write Tamil words in readable Latin letters. Use "auto" to go back to guessing.
# "ta" was tested and is NOT recommended - it turned English commands into gibberish.
WHISPER_MODEL = os.environ.get("WOLFEX_WHISPER_MODEL", "small")
WHISPER_LANGUAGE = os.environ.get("WOLFEX_WHISPER_LANGUAGE", "en").lower()
_LANG = None if WHISPER_LANGUAGE == "auto" else WHISPER_LANGUAGE

DEVICE = "cuda" if torch.cuda.is_available() else "cpu"
print(f"Loading Whisper '{WHISPER_MODEL}' on {DEVICE}, language={WHISPER_LANGUAGE}... "
      f"(first run will download it, be patient)")
try:
    model = whisper.load_model(WHISPER_MODEL, device=DEVICE)
except Exception as e:
    if WHISPER_MODEL == "small":
        raise
    # e.g. not enough VRAM for a bigger model - fall back instead of failing to start
    print(f"[Couldn't load '{WHISPER_MODEL}' ({type(e).__name__}); falling back to 'small']")
    WHISPER_MODEL = "small"
    model = whisper.load_model("small", device=DEVICE)

TANGLISH_HINT = "Wolfex, enna machi, saptan da, epdi irukka, seri, sari, vaa poi vaanga"

# One shared Recognizer for the whole session. Before, a new one was created (and the
# mic recalibrated for 1 second) after EVERY wake word - that added dead time and could
# swallow the first words you spoke. Now we calibrate once at startup, and the recognizer
# keeps adapting to noise on its own (dynamic_energy_threshold) between turns.
_recognizer = sr.Recognizer()
_recognizer.energy_threshold = 300          # fallback if calibration fails
_recognizer.dynamic_energy_threshold = True


def calibrate_microphone(duration=1.5):
    """Measures background noise ONCE. Call again only if you move to a much noisier/quieter place."""
    try:
        with sr.Microphone() as source:
            print(f"Calibrating microphone for {duration}s... (stay quiet)")
            _recognizer.adjust_for_ambient_noise(source, duration=duration)
            print(f"Microphone ready (noise threshold: {_recognizer.energy_threshold:.0f})")
    except Exception as e:
        print(f"[Mic calibration skipped: {e}] Using default sensitivity.")


calibrate_microphone()


def record_audio(timeout=6, phrase_time_limit=15):
    """
    Records from the default microphone until silence.
    Returns a 16kHz float32 numpy array (or None if nothing was heard).
    """
    with sr.Microphone() as source:
        print("Listening... speak now.")
        try:
            audio = _recognizer.listen(source, timeout=timeout, phrase_time_limit=phrase_time_limit)
        except sr.WaitTimeoutError:
            print("No speech detected.")
            return None

    raw_data = audio.get_raw_data(convert_rate=16000, convert_width=2)
    audio_np = np.frombuffer(raw_data, dtype=np.int16).astype(np.float32) / 32768.0
    return audio_np


def transcribe_audio(audio_np) -> str:
    """Transcribes an already-recorded audio_np array (from record_audio())."""
    if audio_np is None:
        return ""
    print("Transcribing...")
    t0 = time.perf_counter()
    result = model.transcribe(audio_np, fp16=(DEVICE == "cuda"),
                              initial_prompt=TANGLISH_HINT, language=_LANG)
    text = result["text"].strip()
    print(f"You said: {text}   [{WHISPER_MODEL}, {time.perf_counter() - t0:.1f}s]")
    return text


def listen_and_transcribe(timeout=6, phrase_time_limit=15) -> str:
    """Convenience wrapper: records and transcribes in one call (used when speaker
    verification isn't needed)."""
    audio_np = record_audio(timeout, phrase_time_limit)
    return transcribe_audio(audio_np)
