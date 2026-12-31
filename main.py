"""
Wolfex Assistant - Main Loop
Ties together: (voice OR typed text) -> think -> speak.

Run this with: python main.py

You can interact TWO ways at once:
  1. Say "Hey Jarvis" then speak - hands-free voice input
  2. Type your message directly into the terminal and press Enter - text input
Both work simultaneously; whichever you use, Wolfex responds (and speaks the reply either way).
"""

import threading
import queue

from listen import listen_and_transcribe
from brain import ask_halo, reset_conversation, take_links
from speak import speak
from wake_word import wait_for_wake_word
from reminders import start_watcher
from notify import show_notification
import connectors

# Shared queue: both the voice thread and the typing thread drop user messages in here,
# and the main loop processes them one at a time, in the order they arrive.
message_queue = queue.Queue()

EXIT_PHRASES = ("stop", "goodbye wolfex", "exit")
RESET_PHRASES = ("reset", "forget this conversation")


def voice_listener_thread():
    """Runs forever in the background: waits for 'Hey Jarvis', then records and transcribes.
    Wrapped in try/except so one error doesn't silently kill voice input for the rest of the session."""
    while True:
        try:
            wait_for_wake_word()
            text = listen_and_transcribe()
            if text:
                message_queue.put(text)
        except Exception as e:
            print(f"[Voice input error, retrying]: {e}")


def typing_listener_thread():
    """Runs forever in the background: reads typed lines from the terminal."""
    while True:
        try:
            typed = input()
        except EOFError:
            continue
        if typed.strip():
            message_queue.put(typed.strip())


def handle_message(user_text: str):
    """Processes one message from either source the same way."""
    lower = user_text.strip().lower()

    if lower in EXIT_PHRASES:
        speak("Goodbye! Talk soon.")
        print("\nExiting Wolfex.")
        raise SystemExit

    if lower in RESET_PHRASES:
        reset_conversation()
        reply = "Okay, I've cleared our short-term conversation. Long-term memories are still safe."
        print(f"Wolfex: {reply}")
        speak(reply)
        return

    reply = ask_halo(user_text)
    print(f"Wolfex: {reply}")
    for link in take_links():
        print(f"  {link['title']}: {link['url']}")
    try:
        speak(reply)
    except Exception as e:
        print(f"[Speech error, continuing anyway]: {e}")
    print('\n(Ready — say "Hey Jarvis" or type your next message)\n')


def alert_reminder(text: str):
    """Called by the reminder watcher when something comes due."""
    print(f"\n*** {text}\n")
    show_notification('Wolfex reminder', text)
    speak(text)


def main():
    print("=== Wolfex Assistant ===")
    print('Say "Hey Jarvis" then speak, OR just type your message below and press Enter.')
    print("Say/type 'stop' or 'goodbye wolfex' anytime to exit.\n")

    # Start both input methods running in the background at the same time.
    threading.Thread(target=voice_listener_thread, daemon=True).start()
    threading.Thread(target=typing_listener_thread, daemon=True).start()

    connectors.load()
    start_watcher(alert_reminder)

    try:
        while True:
            user_text = message_queue.get()  # blocks until either thread adds something
            print(f"You said: {user_text}")
            handle_message(user_text)
    except SystemExit:
        pass


if __name__ == "__main__":
    main()
