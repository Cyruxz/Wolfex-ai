"""
Wolfex Assistant - Voice Enrollment (run this ONCE to teach Wolfex your voice)
Records a few short samples of your voice and saves a voice profile, so Wolfex
can tell it's actually you talking and ignore other voices.

Run with: py -3.11 enroll_voice.py
"""

from listen import record_audio
from speaker_id import enroll_from_samples

PHRASES = [
    "Hey Wolfex, it's me here.",
    "Hey Wolfex, this is my voice.",
    "I am the owner of this assistant.",
    "Please remember how I sound.",
]


def main():
    print("=== Wolfex Voice Enrollment ===")
    print("You'll be asked to say 4 short phrases so Wolfex learns your voice.")
    print("Speak clearly, in a quiet room if possible.\n")

    samples = []
    for i, phrase in enumerate(PHRASES, start=1):
        input(f'Sample {i}/4 - press Enter, then say: "{phrase}"')
        audio = record_audio(timeout=6, phrase_time_limit=8)
        if audio is None:
            print("Didn't catch that, let's try this one again.")
            continue
        samples.append(audio)
        print("Got it.\n")

    if len(samples) < 2:
        print("Not enough samples recorded. Run this again when you can.")
        return

    result = enroll_from_samples(samples)
    print(f"\n{result}")
    print("Wolfex will now only respond to your voice.")


if __name__ == "__main__":
    main()
