"""
Wolfex Assistant - Web App (Chat-like interface, ChatGPT/Claude style)
Run this instead of main.py for a proper visual interface with a presence indicator,
instead of a terminal window. Opens automatically in your browser.

Run with: py -3.11 app.py
"""

import webbrowser
import threading
import os
import secrets

from flask import Flask, render_template, request, send_from_directory
from flask_socketio import SocketIO

from listen import record_audio, transcribe_audio
from brain import (ask_halo, reset_conversation, get_last_created_file, take_links,
                   answer_approval, answer_approval_button, model_changed)
from action_agent import waiting_approval
from actions import asked_from_phone
from speak import speak
from wake_word import wait_for_wake_word
from memory import memory_count
from speaker_id import verify_speaker, is_enrolled
from file_tools import OUTPUT_DIR
import attachments
import movie_booking
import travel_request
import reminders
from notify import show_notification
from attachments_routes import register_attachment_routes
from connectors_routes import register_connector_routes
from ai_model_routes import register_ai_model_routes
from local_only import HOST, PORT, URL, LocalOnly, origin_allowed
from phone_routes import Phones
from telegram_link import TelegramLink
from telegram_routes import register_telegram_routes
import ai_model
import connectors
import security_watch

app = Flask(
    __name__,
    template_folder="web/templates",
    static_folder="web/static",
)
app.config['SECRET_KEY'] = os.environ.get('WOLFEX_SECRET_KEY') or secrets.token_hex(32)
socketio = SocketIO(app, async_mode="threading", cors_allowed_origins=origin_allowed)
# Must stay after SocketIO(...) so the guard covers the chat channel as well as the routes.
app.wsgi_app = LocalOnly(app.wsgi_app)


@app.route("/")
def index():
    if phones.is_phone():
        return phones.keep_signed_in(render_template("index.html", phone=True))
    return render_template("index.html")


@app.route("/files/<path:filename>")
def download_file(filename):
    """Serves files Wolfex has created, so the browser can download/open them."""
    return send_from_directory(OUTPUT_DIR, filename, as_attachment=True)


def push_attachments():
    socketio.emit('attachments_updated', {'attachments': attachments.list_active()})


register_attachment_routes(app, notify=push_attachments)
register_connector_routes(app)


def ai_model_changed():
    model_changed()
    push_approval()
    socketio.emit('system_info', {'brain_mode': ai_model.label()})


register_ai_model_routes(app, ai_model_changed)

_transcribe_lock = threading.Lock()


def transcribe(audio) -> str:
    """The PC microphone and the phone share one speech model, so they take turns."""
    with _transcribe_lock:
        return transcribe_audio(audio)


phones = Phones(app, socketio, transcribe, PORT)


def to_chat(event, data, **kwargs):
    """Shows something in every open chat, and keeps it for a phone that was asleep."""
    phones.remember(event, data)
    socketio.emit(event, data, **kwargs)


def _speakable(text: str) -> str:
    """Don't read code aloud - say it's on screen instead."""
    import re
    return re.sub(r"```.*?```", " (code is on screen) ", text, flags=re.S).strip()


# Reminders that came due with no window open wait here until one connects.
_open_windows = set()
_waiting_alerts = []
_alerts_lock = threading.Lock()


def alert_reminder(text: str):
    """Called by the reminder watcher: shows the alert in the chat and as a
    Windows notification, and says it out loud."""
    show_alert('reminder_alert', 'Wolfex reminder', text)
    telegram.notify('⏰ ' + text)
    speak(text)


def alert_security(text: str):
    """Called by security_watch.py."""
    show_alert('security_alert', 'Wolfex security', text)
    telegram.notify('🛡️ ' + text)


def show_alert(event, title, text):
    with _alerts_lock:
        to_chat(event, {'text': text})
        if not _open_windows:
            _waiting_alerts.append((event, text))
    phones.notify(title, text)
    show_notification(title, text)


@socketio.on('disconnect')
def handle_disconnect(*_):
    phones.forget_connection(request.sid)
    with _alerts_lock:
        _open_windows.discard(request.sid)


@socketio.on('window_ready')
def handle_window_ready():
    """Sent by the page once connected. Anything sent during 'connect' itself gets lost."""
    if phones.is_phone():
        phones.catch_up()    # includes any reminders it missed
    else:
        with _alerts_lock:
            _open_windows.add(request.sid)
            for event, text in _waiting_alerts:
                socketio.emit(event, {'text': text}, to=request.sid)
            _waiting_alerts.clear()
    socketio.emit('system_info', {
        'brain_mode': ai_model.label(),
        'memory_count': memory_count(),
    })
    push_approval()


def push_approval():
    """Shows the waiting approval on screen, or clears the card if nothing is waiting."""
    socketio.emit('approval_state', {'approval': waiting_approval()})


@socketio.on('approval_answer')
def handle_approval_answer(data):
    """The Approve or Cancel button."""
    approved = data.get('approved') is True
    process_and_reply('', lambda: answer_approval_button(data.get('id'), approved), **_sent_by(data))


def _sent_by(data):
    """Replies to the phone are not read aloud on the PC; the phone reads them if you spoke to it."""
    return {'phone_sid': request.sid, 'read_aloud': data.get('voice') is True} if phones.is_phone() else {}


@socketio.on('user_message')
def handle_typed_message(data):
    """Handles a message typed in the browser."""
    user_text = data.get('text', '').strip()
    if not user_text:
        return
    to_chat('user_transcribed', {'text': user_text}, skip_sid=request.sid)
    process_and_reply(user_text, **_sent_by(data))


def process_and_reply(user_text: str, answer=None, phone_sid=None, read_aloud=True, telegram_asker=None):
    """Shared path for typed and spoken messages: a waiting approval first, then attachments,
    else the normal brain. answer is given when a button was pressed instead.
    phone_sid is the phone that asked, if one did. telegram_asker gets the answer if it came from there."""
    asked_from_phone.set(phone_sid is not None or telegram_asker is not None)
    socketio.emit('status_update', {'state': 'thinking', 'label': 'thinking...'})
    try:
        speech = None
        cards = []
        reply = answer() if answer else answer_approval(user_text)
        # "remind me to send the file at 5 pm" is a reminder even while files are attached.
        handled = ({} if reply is not None or reminders.is_request(user_text)
                   else attachments.handle_message(user_text))
        if handled.get("handled"):
            reply = handled["reply"]
            speech = handled.get("speech")
            cards = handled.get("files", [])
            if handled.get("changed"):
                push_attachments()
        else:
            if reply is None:
                reply = ask_halo(user_text)
            while created := get_last_created_file():
                name = os.path.basename(created)
                cards.append({"name": name, "url": f"/media/outputs/{name}",
                              "ext": os.path.splitext(name)[1].lower(), "size": os.path.getsize(created)})

        to_chat('wolfex_reply', {'text': reply})
        for card in cards:
            to_chat('file_ready', card)
        links = take_links()
        for link in links:
            to_chat('link_card', link)
        push_approval()
        socketio.emit('system_info', {'memory_count': memory_count()})
        if telegram_asker:
            telegram_asker.answer(reply, cards, links, waiting_approval())
            return
        if phone_sid:
            phones.answer_ready(phone_sid, (speech or _speakable(reply)) if read_aloud else None,
                                waiting_approval() is not None)
            return
        socketio.emit('status_update', {'state': 'speaking', 'label': 'speaking...'})
        try:
            speak(speech or _speakable(reply))
        except Exception as e:
            print(f"[speak error]: {e}")
    except Exception as e:
        print(f"[process error]: {e}")
        to_chat('wolfex_reply', {'text': f"Something went wrong: {e}"})
        if telegram_asker:
            telegram_asker.answer("Something went wrong with that. The details are in the Wolfex window on your PC.")
    finally:
        socketio.emit('status_update', {'state': '', 'label': 'idle — waiting for "hey jarvis"'})


def ask_from_telegram(text, asker):
    to_chat('user_transcribed', {'text': text})
    process_and_reply(text, telegram_asker=asker)


def press_from_telegram(approval_id, approved, asker):
    process_and_reply('', lambda: answer_approval_button(approval_id, approved), telegram_asker=asker)


telegram = TelegramLink(ask=ask_from_telegram, press=press_from_telegram, transcribe=transcribe,
                        files_changed=push_attachments, stranger=security_watch.telegram_stranger,
                        other_reader=security_watch.telegram_other_reader, test_alert=security_watch.test_alert)
register_telegram_routes(app, telegram)


def voice_loop():
    """Background task: waits for wake word, verifies it's YOUR voice, transcribes,
    and replies - pushing updates to the web page instead of printing to a terminal."""
    while True:
        try:
            status_label = 'idle — waiting for "hey jarvis"'
            if is_enrolled():
                status_label += ' (voice-locked to you)'
            socketio.emit('status_update', {'state': '', 'label': status_label})
            wait_for_wake_word()

            socketio.emit('status_update', {'state': 'listening', 'label': 'listening...'})
            audio_np = record_audio()

            if audio_np is None:
                print("[Voice loop] No audio captured, back to waiting for wake word.")
                continue

            if not verify_speaker(audio_np):
                print("[Voice loop] Speaker check failed - voice not recognized, ignoring.")
                socketio.emit('status_update', {'state': '', 'label': "voice not recognized, ignoring"})
                continue

            user_text = transcribe(audio_np)
            if not user_text:
                print("[Voice loop] Transcription came back empty, back to waiting for wake word.")
                continue

            # Guard against garbled/noise transcriptions (background noise picked up as
            # 1-2 nonsense words) - these were causing the AI to hallucinate random
            # openers since it had almost nothing real to respond to.
            word_count = len(user_text.split())
            filler_only = user_text.strip().lower() in ("um", "uh", "hmm", "huh", "ah", "oh")
            if (word_count < 2 and not waiting_approval() and not movie_booking.is_asking()
                    and not travel_request.is_asking()) or filler_only:
                print(f"[Voice loop] Transcription too short/garbled ('{user_text}'), ignoring.")
                continue

            to_chat('user_transcribed', {'text': user_text})
            process_and_reply(user_text)

        except Exception as e:
            print(f"[Voice loop error, retrying]: {e}")


def start_server(open_browser_tab: bool = True):
    """Starts the background voice loop and the Flask-SocketIO server.
    open_browser_tab=False is used by desktop_app.py, which shows its own native window instead."""
    connectors.load()
    socketio.start_background_task(voice_loop)
    reminders.start_watcher(alert_reminder)
    phones.start()
    security_watch.start(alert_security)
    telegram.start()

    if open_browser_tab:
        def open_browser():
            import time
            time.sleep(1.5)
            webbrowser.open(URL)
        threading.Thread(target=open_browser, daemon=True).start()

    print("=== Wolfex Web App ===")
    print("Say 'Hey Jarvis' or type in the window to talk to Wolfex.")

    # Only this PC can connect here. A signed-in phone comes in through Tailscale on this PC, or
    # through home_wifi.py's own address. See local_only.py and phone_access.py before changing this.
    socketio.run(app, host=HOST, port=PORT, debug=False)


if __name__ == "__main__":
    start_server(open_browser_tab=True)
