"""
Wolfex Assistant - Wake Word Detection (openWakeWord - free, no account needed)
Uses openWakeWord's pre-trained "Hey Jarvis" model.
FIXED: the model and audio stream now load ONCE and stay open, instead of being
recreated every single time (which was slow and caused silent crashes after first use).
"""

import pyaudio
import numpy as np
from openwakeword.model import Model
from openwakeword.utils import download_models
from config import WAKE_WORD_MODEL_NAME, WAKE_WORD_THRESHOLD

CHUNK = 1280  # openWakeWord expects 80ms frames at 16kHz
FORMAT = pyaudio.paInt16
CHANNELS = 1
RATE = 16000

# --- Load everything ONCE at import time, not on every call ---
print("Loading wake word model...")
download_models()
_oww_model = Model(wakeword_models=[WAKE_WORD_MODEL_NAME], inference_framework="onnx")
_pa = pyaudio.PyAudio()
_stream = _pa.open(
    format=FORMAT,
    channels=CHANNELS,
    rate=RATE,
    input=True,
    frames_per_buffer=CHUNK,
)
print('Wake word ready - say "Hey Jarvis" anytime.')


def wait_for_wake_word():
    """
    Blocks until the wake word ("Hey Jarvis") is detected, then returns.
    Reuses the already-loaded model and stream - fast, and won't crash on repeat use.
    """
    while True:
        audio_chunk = np.frombuffer(_stream.read(CHUNK, exception_on_overflow=False), dtype=np.int16)
        predictions = _oww_model.predict(audio_chunk)

        for model_name, score in predictions.items():
            if score > WAKE_WORD_THRESHOLD:
                print(f"Wake word detected! (confidence: {score:.2f})")
                return
