"""
Wolfex Assistant - Speaking (Free, offline Text-to-Speech via pyttsx3)
Uses your Windows computer's built-in voices - no API key, no cost, works offline.
Respells Tanglish words for closer pronunciation before speaking (tanglish_pronunciation.py) -
this only affects what's SPOKEN, the displayed/logged text is never changed.
"""

import threading

import pyttsx3
from tanglish_pronunciation import prepare_for_speech

# A reminder can come due while Wolfex is already talking; wait instead of losing one of them.
_speak_lock = threading.Lock()


def _prepare_thread():
    """Windows voices need this once in every thread that speaks (reminders use their own)."""
    try:
        import pythoncom  # installed with pyttsx3 on Windows
        pythoncom.CoInitialize()
    except Exception:
        pass


def speak(text: str):
    """
    Speaks the given text out loud using Windows' built-in voice.
    Creates and destroys the engine each call to avoid a known Windows hang bug.
    """
    if not text:
        return

    print(f"(Wolfex speaking): {text}")

    speech_text = prepare_for_speech(text)

    try:
        with _speak_lock:
            _prepare_thread()
            engine = pyttsx3.init()
            engine.setProperty('rate', 180)
            engine.say(speech_text)
            engine.runAndWait()
            engine.stop()
            del engine
    except Exception as e:
        print(f"[Speech playback error]: {e}")
