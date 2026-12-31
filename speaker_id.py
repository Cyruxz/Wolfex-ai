"""
Wolfex Assistant - Speaker Verification (Voice-Owner Recognition)
Uses Resemblyzer (free, offline, runs on CPU) to check whether the person speaking
is YOU specifically, based on a one-time voice enrollment. Wolfex ignores commands
from other voices once this is enabled.
"""

import os
import numpy as np
from resemblyzer import VoiceEncoder

EMBEDDING_PATH = os.path.join(os.path.dirname(__file__), "owner_voice_embedding.npy")
SIMILARITY_THRESHOLD = 0.75  # 0.0-1.0, higher = stricter matching

_encoder = VoiceEncoder()


def is_enrolled() -> bool:
    return os.path.exists(EMBEDDING_PATH)


def enroll_from_samples(audio_samples: list) -> str:
    """
    Takes a list of audio_np arrays (16kHz float32, same format listen.py produces)
    and saves an averaged voice embedding representing the owner's voice.
    """
    if not audio_samples:
        return "No audio samples provided - enrollment failed."

    embeddings = [_encoder.embed_utterance(sample) for sample in audio_samples]
    averaged = np.mean(embeddings, axis=0)
    np.save(EMBEDDING_PATH, averaged)
    return f"Voice enrolled successfully using {len(audio_samples)} samples."


def verify_speaker(audio_np) -> bool:
    """
    Returns True if the given audio matches the enrolled owner's voice, False otherwise.
    If no enrollment exists yet, returns True (fails open - doesn't block usage before setup).
    """
    if not is_enrolled():
        return True

    owner_embedding = np.load(EMBEDDING_PATH)
    sample_embedding = _encoder.embed_utterance(audio_np)

    similarity = np.dot(owner_embedding, sample_embedding) / (
        np.linalg.norm(owner_embedding) * np.linalg.norm(sample_embedding)
    )
    return similarity >= SIMILARITY_THRESHOLD
