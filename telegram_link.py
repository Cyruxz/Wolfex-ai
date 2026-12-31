"""
Wolfex Assistant - Telegram
Chat with Wolfex from the Telegram app on your phone, anywhere, while it runs on this PC.

This PC asks Telegram for new messages, so nothing on the PC is opened to the internet and no
router or certificate setup is needed. Who may use it:
  * Only the one Telegram account you linked with the one-time link from the TELEGRAM panel.
  * Anyone else who finds the bot gets no answer, and their messages never reach the AI.
  * Risky actions wait for your approval, exactly as in the Wolfex window.

The bot token is the bot's password. It is kept in Windows Credential Manager and is part of every
Telegram address, so no error from here may include an address.

Telegram can read bot chats: they are not end-to-end encrypted.
"""

import hmac
import json
import os
import queue
import re
import secrets
import subprocess
import threading
import time
from email.utils import parsedate_to_datetime

import requests

import attachments
from actions import ActionError
from connectors import vault

API = "https://api.telegram.org"    # fixed, so the token is never sent anywhere else
SETTINGS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "telegram.json")
VAULT_NAME = "telegram"

POLL_SECONDS = 50            # how long Telegram holds one request open while nothing is new
PAIR_SECONDS = 10 * 60
OLD_AFTER_SECONDS = 5 * 60   # sent while the PC was off: never acted on late
PIECE = 4000                 # Telegram's limit is 4096 per message
MAX_DOWNLOAD = 20 * 1024 * 1024
MAX_UPLOAD = 50 * 1024 * 1024
VOICE_SECONDS = 60
NOTIFY_RETRIES = (0, 5, 15, 60, 300, 900)

HELP = ("Type or say what you need, as in the Wolfex window. You can also send a photo or file and "
        "tell me what to do with it.\n\n/clear removes the files you sent\n/test sends a test alert\n\n"
        "I only answer while your PC is on, awake and running Wolfex. Telegram can read bot chats, "
        "so don't send passwords here.")


class TelegramError(ActionError):
    """Safe to show: never holds the token."""
    def __init__(self, message, code=0, wait=0):
        super().__init__(message)
        self.code, self.wait = code, wait


# ---------------------------------------------------------------- talking to Telegram

def _call(token, method, files=None, wait=20, with_time=False, **data):
    """One Bot API request. wait is how long to give Telegram; everything in data goes to it."""
    options = {"data": data, "files": files} if files else {"json": data}
    try:
        response = requests.post(f"{API}/bot{token}/{method}", timeout=wait, allow_redirects=False, **options)
        answer = response.json()
    except (requests.RequestException, ValueError) as error:
        # The error's own text holds the address, and so the token.
        raise TelegramError(f"I couldn't reach Telegram ({type(error).__name__}).") from None
    if not isinstance(answer, dict) or answer.get("ok") is not True:
        answer = answer if isinstance(answer, dict) else {}
        code = answer.get("error_code") or response.status_code
        retry = (answer.get("parameters") or {}).get("retry_after", 0)
        if code in (401, 404):
            raise TelegramError("Telegram didn't accept the bot token. Copy it again from @BotFather.", 401)
        said = str(answer.get("description", ""))[:200].replace(token, "...")
        raise TelegramError(f"Telegram refused that ({code}): {said}", code, retry)
    if with_time:
        try:
            now = parsedate_to_datetime(response.headers["Date"]).timestamp()
        except (KeyError, TypeError, ValueError):
            now = time.time()
        return answer["result"], now    # Telegram's clock, in case this PC's is wrong
    return answer["result"]


def _get_updates(token, offset):
    data = {"timeout": POLL_SECONDS, "allowed_updates": ["message", "callback_query"]}
    if offset is not None:
        data["offset"] = offset
    return _call(token, "getUpdates", wait=POLL_SECONDS + 15, with_time=True, **data)


def _download(token, file_id):
    path = str(_call(token, "getFile", file_id=file_id).get("file_path", ""))
    if not re.fullmatch(r"[\w./-]+", path) or ".." in path:
        raise TelegramError("Telegram didn't give me that file.")
    try:
        with requests.get(f"{API}/file/bot{token}/{path}", timeout=60, stream=True, allow_redirects=False) as response:
            if response.status_code != 200:
                raise TelegramError("Telegram didn't give me that file.")
            data = bytearray()
            for part in response.iter_content(65536):
                data += part
                if len(data) > MAX_DOWNLOAD:
                    raise TelegramError("That file is over 20 MB, which is Telegram's limit for bots.")
            return bytes(data)
    except requests.RequestException as error:
        raise TelegramError(f"I couldn't download that ({type(error).__name__}).") from None


def split_text(text):
    """Telegram counts emoji as two characters, and so does this. Breaks at a line end if it can."""
    def size(part):
        return len(part.encode("utf-16-le", "surrogatepass")) // 2
    pieces, text = [], text.strip()
    while size(text) > PIECE:
        end = PIECE
        while size(text[:end]) > PIECE:
            end -= 1 + (size(text[:end]) - PIECE) // 2
        cut = max(text.rfind("\n", end // 2, end), text.rfind(" ", end // 2, end))
        end = cut if cut > 0 else end
        pieces.append(text[:end].rstrip())
        text = text[end:].lstrip()
    return pieces + ([text] if text else [])


def _sound(data):
    """A Telegram voice message as 16 kHz samples, for the same speech model as the microphone."""
    import numpy as np
    try:
        result = subprocess.run(
            ["ffmpeg", "-nostdin", "-loglevel", "error", "-protocol_whitelist", "pipe", "-i", "pipe:0",
             "-t", str(VOICE_SECONDS), "-f", "s16le", "-ac", "1", "-ar", "16000", "pipe:1"],
            input=data, capture_output=True, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except FileNotFoundError:
        raise ActionError("Voice messages need ffmpeg on the PC. Please type it instead.") from None
    except subprocess.TimeoutExpired:
        raise ActionError("That voice message took too long to read.") from None
    if result.returncode != 0 or not result.stdout:
        raise ActionError("I couldn't read that voice message.")
    return np.frombuffer(result.stdout, dtype="<i2").astype(np.float32) / 32768.0


# ---------------------------------------------------------------- saved settings

def _read():
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(data):
    temp_file = SETTINGS_FILE + ".tmp"
    with open(temp_file, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(temp_file, SETTINGS_FILE)


# ---------------------------------------------------------------- the link

class Asker:
    """Where one Telegram request gets its answer. app.py calls answer() once."""
    def __init__(self, link, token, chat):
        self._link, self._token, self._chat = link, token, chat

    def answer(self, text, cards=(), links=(), approval=None):
        rows = [[{"text": f"Open: {link['title']}"[:60], "url": link["url"]}] for link in list(links)[:10]]
        if approval:
            rows.append([{"text": "Approve", "callback_data": "yes:" + approval["id"]},
                         {"text": "Cancel", "callback_data": "no:" + approval["id"]}])
        try:
            self._link.send(self._token, self._chat, text or "Done.", rows)
            for card in cards:
                self._send_file(card["name"])
        except ActionError as error:
            print(f"[Telegram answer failed: {error}]")

    def _send_file(self, name):
        path = attachments.resolve_media("outputs", name)
        if not path or os.path.getsize(path) > MAX_UPLOAD:
            self._link.send(self._token, self._chat, f"{name} is on your PC. I couldn't send it here.")
            return
        with open(path, "rb") as f:
            _call(self._token, "sendDocument", files={"document": (os.path.basename(path), f)},
                  wait=180, chat_id=self._chat)


class TelegramLink:
    """app.py supplies the hooks:
    ask(text, asker), press(approval_id, approved, asker), transcribe(samples) -> text,
    files_changed(), stranger(), other_reader(), test_alert()."""

    def __init__(self, **hooks):
        self._hooks = hooks
        self._lock = threading.RLock()
        self._run = None          # replaced to stop the running threads
        self._pair = None         # {"code", "expires"}
        self._problem = ""
        self._outbox = queue.Queue(maxsize=200)
        self._sender = None

    # ------------------------------------------------------------ used by app.py

    def start(self):
        """Connects if it was left on. Also restarts it with a new token."""
        with self._lock:
            self._run = None
            settings = _read()
            if settings.get("on") is not True or not settings.get("bot"):
                return
            try:
                token = vault.load(VAULT_NAME)
            except ActionError as error:
                self._problem = str(error)
                return
            if not token:
                self._problem = "The bot token is missing. Paste it again."
                return
            self._problem = ""
            run = self._run = object()
            jobs = queue.Queue()
            threading.Thread(target=self._receive, args=(run, token, jobs), name="wolfex-telegram", daemon=True).start()
            threading.Thread(target=self._work, args=(run, token, jobs), name="wolfex-telegram-work", daemon=True).start()

    def notify(self, text):
        """Sends a reminder or alert to your phone. Returns at once, and retries if the internet is down."""
        settings = _read()
        if settings.get("on") is not True or not settings.get("owner"):
            return False
        with self._lock:
            if self._sender is None:
                self._sender = threading.Thread(target=self._send_waiting, name="wolfex-telegram-alerts", daemon=True)
                self._sender.start()
        try:
            self._outbox.put_nowait(text)
        except queue.Full:
            return False
        return True

    # ------------------------------------------------------------ the panel on the PC

    def status(self):
        with self._lock:
            settings = _read()
            owner = settings.get("owner") or {}
            waiting = self._pair is not None and time.monotonic() < self._pair["expires"]
            link = f"https://t.me/{settings['bot']['username']}?start={self._pair['code']}" if waiting and settings.get("bot") else ""
            return {"bot": (settings.get("bot") or {}).get("username", ""), "on": settings.get("on") is True,
                    "linked_to": owner.get("name", ""), "linked": bool(owner), "problem": self._problem,
                    "link": link, "seconds": int(self._pair["expires"] - time.monotonic()) if waiting else 0}

    def connect(self, token):
        """Checks the token with Telegram, keeps it safely and starts listening."""
        token = token.strip() if isinstance(token, str) else ""
        if not re.fullmatch(r"\d{5,}:[A-Za-z0-9_-]{30,}", token):
            raise ActionError("That doesn't look like a bot token. @BotFather's message has it, like 123456789:ABC...")
        me = _call(token, "getMe")
        if _call(token, "getWebhookInfo").get("url"):
            raise ActionError("That bot is already used by another service. Make a new one for Wolfex in @BotFather.")
        with self._lock:
            old = _read()
            same_bot = (old.get("bot") or {}).get("id") == me["id"]
            vault.save(VAULT_NAME, token)
            _write({"on": True, "bot": {"id": me["id"], "username": me["username"]},
                    "owner": old.get("owner") if same_bot else None})
            self.start()
            if not (same_bot and old.get("owner")):
                self.new_link()

    def new_link(self):
        """A one-time link. The account that opens it becomes the only one Wolfex answers."""
        with self._lock:
            if not _read().get("bot"):
                raise ActionError("Paste the bot token first.")
            self._pair = {"code": secrets.token_urlsafe(24), "expires": time.monotonic() + PAIR_SECONDS}

    def set_on(self, on):
        with self._lock:
            settings = _read()
            if not settings.get("bot"):
                raise ActionError("Paste the bot token first.")
            _write({**settings, "on": on})
            self._pair, self._problem = None, ""
            self.start()

    def forget(self):
        with self._lock:
            vault.delete(VAULT_NAME)    # first, so a failure here is never reported as removed
            self._run = self._pair = None
            self._problem = ""
            _write({})

    # ------------------------------------------------------------ receiving

    def _receive(self, run, token, jobs):
        offset, wait = None, 0
        while self._run is run:
            try:
                # Asking for the next message is what tells Telegram that the last one arrived, so it
                # happens before any work on it. A crash can lose a message, but never repeat one.
                updates, now = _get_updates(token, offset)
                wait = 0
                if self._run is run:
                    self._problem = ""
            except TelegramError as error:
                if self._run is not run:
                    return
                self._problem = str(error)
                if error.code == 401:
                    return    # the token was replaced or the bot deleted: trying again can't help
                if error.code == 409:
                    self._problem = ("Another program is using this bot. If you don't have a second Wolfex open, "
                                     "get a new token from @BotFather and paste it here.")
                    self._hook("other_reader")
                wait = max(error.wait, min(60, (wait or 2) * 2))
                self._pause(run, wait)
                continue
            except Exception as error:
                print(f"[Telegram error, retrying: {type(error).__name__}]")
                self._pause(run, 30)
                continue
            old = 0
            for update in updates:
                offset = update["update_id"] + 1
                if self._run is not run:
                    return
                try:
                    old += self._sort(update, now, token, jobs)
                except Exception as error:
                    print(f"[Telegram message skipped: {type(error).__name__}]")
            if old:
                jobs.put(("late", old))

    def _pause(self, run, seconds):
        until = time.monotonic() + seconds
        while self._run is run and time.monotonic() < until:
            time.sleep(min(0.5, seconds))

    def _sort(self, update, now, token, jobs):
        """Decides who sent this and queues it if it was you. Returns 1 if it is too old to act on."""
        press = update.get("callback_query")
        message = press.get("message") if press else update.get("message")
        sender = (press or message or {}).get("from") or {}
        chat = (message or {}).get("chat") or {}
        if not message or chat.get("type") != "private" or chat.get("id") != sender.get("id"):
            return 0
        text = message.get("text", "")
        if not press and text.startswith("/start ") and self._link_account(text[7:].strip(), sender):
            jobs.put(("linked", None))
            return 0
        owner = _read().get("owner") or {}
        if not owner or sender.get("id") != owner.get("id"):
            if owner:
                self._hook("stranger")
            return 0
        if press:
            jobs.put(("press", press))
        elif now - message.get("date", 0) > OLD_AFTER_SECONDS:
            return 1
        else:
            jobs.put(("message", message))
        return 0

    def _link_account(self, code, sender):
        with self._lock:
            pair = self._pair
            if (pair is None or time.monotonic() > pair["expires"] or sender.get("is_bot")
                    or not hmac.compare_digest(pair["code"].encode(), code.encode("utf-8", "replace"))):
                return False
            self._pair = None
            _write({**_read(), "owner": {"id": sender["id"], "name": str(sender.get("first_name", ""))[:60] or "you"}})
            return True

    # ------------------------------------------------------------ answering

    def _work(self, run, token, jobs):
        while self._run is run:
            try:
                kind, data = jobs.get(timeout=1)
            except queue.Empty:
                continue
            owner = _read().get("owner")
            if self._run is not run or not owner:
                continue
            chat = owner["id"]
            done = threading.Event()
            if kind in ("message", "press"):
                threading.Thread(target=self._show_typing, args=(token, chat, done), daemon=True).start()
            try:
                self._handle(token, chat, kind, data)
            except ActionError as error:
                self._try_send(token, chat, str(error))
            except Exception as error:
                print(f"[Telegram message failed: {type(error).__name__}]")
                self._try_send(token, chat, "Something went wrong with that message. Please try again.")
            finally:
                done.set()

    def _handle(self, token, chat, kind, data):
        asker = Asker(self, token, chat)
        if kind == "linked":
            self.send(token, chat, "You're linked. I only answer this Telegram account.\n\n" + HELP)
        elif kind == "late":
            what = "a message" if data == 1 else f"{data} messages"
            self.send(token, chat, f"You sent {what} while your PC or Wolfex was off. I didn't act on "
                                   f"{'it' if data == 1 else 'them'}. Send it again if you still want it.")
        elif kind == "press":
            self._pressed(token, chat, data, asker)
        else:
            self._message(token, chat, data, asker)

    def _pressed(self, token, chat, press, asker):
        for method, extra in (("answerCallbackQuery", {"callback_query_id": press["id"]}),
                              ("editMessageReplyMarkup", {"chat_id": chat, "message_id": press["message"]["message_id"]})):
            try:
                _call(token, method, **extra)    # stops the button's spinner, then removes the buttons
            except TelegramError:
                pass
        answer, _, approval_id = str(press.get("data", "")).partition(":")
        if answer in ("yes", "no") and approval_id:
            self._hooks["press"](approval_id, answer == "yes", asker)

    def _message(self, token, chat, message, asker):
        if message.get("forward_origin"):
            raise ActionError("I don't act on forwarded messages, because someone else wrote them. "
                              "Copy the part you want and tell me what to do with it.")
        text = (message.get("text") or message.get("caption") or "").strip()
        command = text.split("@")[0].lower()
        if command in ("/start", "/help") or text.startswith("/start "):
            return self.send(token, chat, HELP)
        if command == "/clear":
            count = attachments.clear()
            self._hooks["files_changed"]()
            return self.send(token, chat, f"Removed {count} file{'' if count == 1 else 's'}." if count else "No files were attached.")
        if command == "/test":
            return self._hooks["test_alert"]()

        voice = message.get("voice")
        if voice:
            if voice.get("duration", 0) > VOICE_SECONDS:
                raise ActionError("That was too long. Keep voice messages under a minute.")
            text = self._hooks["transcribe"](_sound(_download(token, voice["file_id"])))
            if not text:
                raise ActionError("I couldn't hear any words in that.")
            self.send(token, chat, f"I heard: {text}")
        elif message.get("photo") or message.get("document"):
            document = message.get("document") or message["photo"][-1]    # the last size is the largest
            if document.get("file_size", 0) > MAX_DOWNLOAD:
                raise ActionError("That file is over 20 MB, which is Telegram's limit for bots.")
            saved = attachments.save_uploads([(document.get("file_name") or "photo.jpg",
                                               _download(token, document["file_id"]))])
            self._hooks["files_changed"]()
            if saved["skipped"]:
                raise ActionError(f"I couldn't use that file: {saved['skipped'][0]['why']}.")
            if not text:
                return self.send(token, chat, f"I have {saved['added'][0]['name']}. What should I do with it?")
        if not text:
            raise ActionError("I can read text, voice messages, photos and files here.")
        self._hooks["ask"](text, asker)

    # ------------------------------------------------------------ sending

    def send(self, token, chat, text, rows=()):
        """Plain text, so nothing in a reply is read as formatting. Buttons go under the last piece."""
        pieces = split_text(text)
        for i, piece in enumerate(pieces):
            extra = {"reply_markup": {"inline_keyboard": rows}} if rows and i == len(pieces) - 1 else {}
            for attempt in (1, 2, 3):
                try:
                    _call(token, "sendMessage", chat_id=chat, text=piece,
                          link_preview_options={"is_disabled": True}, **extra)
                    break
                except TelegramError as error:
                    if error.code != 429 or attempt == 3 or error.wait > 60:
                        raise
                    time.sleep(error.wait or 1)

    def _try_send(self, token, chat, text):
        try:
            self.send(token, chat, text)
        except ActionError as error:
            print(f"[Telegram message failed: {error}]")

    @staticmethod
    def _show_typing(token, chat, done):
        while not done.is_set():
            try:
                _call(token, "sendChatAction", chat_id=chat, action="typing")
            except TelegramError:
                pass
            done.wait(4)

    def _send_waiting(self):
        while True:
            text = self._outbox.get()
            for delay in NOTIFY_RETRIES:
                time.sleep(delay)
                settings = _read()    # read again: it may have been turned off or linked anew
                if settings.get("on") is not True or not settings.get("owner"):
                    break
                try:
                    self.send(vault.load(VAULT_NAME) or "", settings["owner"]["id"], text)
                    break
                except ActionError as error:
                    print(f"[Telegram alert failed: {error}]")
                    if getattr(error, "code", 0) in (400, 401, 403):
                        break    # trying again can't help
                except Exception as error:
                    print(f"[Telegram alert failed: {type(error).__name__}]")

    def _hook(self, name):
        try:
            self._hooks[name]()
        except Exception as error:
            print(f"[Telegram {name} failed: {type(error).__name__}]")
