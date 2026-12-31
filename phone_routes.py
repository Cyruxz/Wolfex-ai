"""
Wolfex Assistant - Pages, buttons and chat extras for the phone.

phone_access.py decides who gets in, before anything here runs.
"""

import threading
import time
from collections import deque

from flask import abort, jsonify, make_response, render_template, request, send_from_directory
from flask_socketio import disconnect

import phone_access
import phone_push
import security_watch
from home_wifi import HomeWifi

VOICE_RATE = 16000
VOICE_MAX_BYTES = VOICE_RATE * 2 * 60    # one minute of speech


class Phones:
    def __init__(self, app, socketio, transcribe, port):
        self._socketio = socketio
        self._port = port
        self._wifi = HomeWifi(app)
        self._sockets = {}              # chat connection -> phone id
        self._looking = set()           # connections whose app is open on the phone's screen
        self._recent = deque(maxlen=120)  # so the phone can catch up after iOS paused the app
        self._lock = threading.Lock()
        self._add_chat_events()
        self._add_phone_routes(app, transcribe)
        self._add_pc_routes(app)

    # ------------------------------------------------------------ used by app.py

    def start(self):
        """Opens home Wi-Fi access again if it was left on."""
        self._wifi.start_watching()

    @staticmethod
    def is_phone():
        """True while handling a request or chat message from a signed-in phone."""
        return "wolfex.phone" in request.environ

    def remember(self, event, data):
        with self._lock:
            self._recent.append({"event": event, "data": data, "at": time.time() * 1000})

    def catch_up(self):
        """Marks this phone as open and sends it the recent chat."""
        with self._lock:
            if request.sid in self._sockets:
                self._looking.add(request.sid)
            recent = list(self._recent)
        self._socketio.emit("history", {"items": recent}, to=request.sid)

    def answer_ready(self, sid, speech, needs_approval):
        """After a reply to a phone: read it aloud there, or notify if the app isn't open."""
        with self._lock:
            looking, phone_id = sid in self._looking, self._sockets.get(sid)
        if looking:
            if speech:
                self._socketio.emit("phone_speech", {"text": speech}, to=sid)
            return
        text = "I need your OK before I do this." if needs_approval else "Your answer is ready."
        phone_push.send("Wolfex", text, only=phone_id)

    @staticmethod
    def notify(title, text):
        phone_push.send(title, text)

    # ------------------------------------------------------------ chat channel

    def _add_chat_events(self):
        socketio = self._socketio

        @socketio.on("connect")
        def connect(*_):
            phone_id = request.environ.get("wolfex.phone")
            if phone_id is None:
                return None
            # Added before the check, so signing a phone out at this moment can't miss it.
            with self._lock:
                self._sockets[request.sid] = phone_id
            if not phone_access.is_active(phone_id):
                self.forget_connection(request.sid)
                return False
            return None

        @socketio.on("phone_open")
        def phone_open(is_open):
            with self._lock:
                if is_open is True and request.sid in self._sockets:
                    self._looking.add(request.sid)
                else:
                    self._looking.discard(request.sid)

    def forget_connection(self, sid):
        with self._lock:
            self._sockets.pop(sid, None)
            self._looking.discard(sid)

    def _drop_signed_out(self):
        """An open chat connection is only checked when it starts, so close it now."""
        with self._lock:
            gone = [sid for sid, phone_id in self._sockets.items() if not phone_access.is_active(phone_id)]
        for sid in gone:
            self.forget_connection(sid)
            disconnect(sid=sid, namespace="/")

    # ------------------------------------------------------------ on the phone

    def _add_phone_routes(self, app, transcribe):
        @app.route("/phone/welcome")
        def phone_welcome():
            return render_template("phone_sign_in.html")

        @app.route("/phone/app.webmanifest")
        def phone_manifest():
            return send_from_directory(app.static_folder, "phone/app.webmanifest",
                                       mimetype="application/manifest+json")

        @app.route("/sw.js")
        def phone_worker():
            response = send_from_directory(app.static_folder, "phone/sw.js", mimetype="text/javascript")
            response.headers["Cache-Control"] = "no-cache"
            return response

        @app.route("/phone/sign-in", methods=["POST"])
        def phone_sign_in():
            on_wifi = "wolfex.home_wifi" in request.environ
            if not on_wifi and not phone_access.is_forwarded(request.environ):
                abort(404)    # signing in makes no sense on the PC itself
            agent = request.headers.get("User-Agent", "")
            name = next((n for n in ("iPhone", "iPad", "Android") if n in agent), "Phone")
            data = request.get_json(silent=True)
            key = phone_access.sign_in(data.get("code", "") if isinstance(data, dict) else "", name,
                                       phone_access.WIFI if on_wifi else phone_access.TAILSCALE)
            if key is None:
                security_watch.wrong_phone_code()
                return jsonify({"error": "That code didn't work. Check it, or make a new one on your PC."}), 403
            security_watch.phone_signed_in(name)
            return self.keep_signed_in(jsonify({"ok": True}), key)

        @app.route("/phone/voice", methods=["POST"])
        def phone_voice():
            size = request.content_length
            if not size or size % 2:
                return jsonify({"error": "I didn't get any sound."}), 400
            if size > VOICE_MAX_BYTES:
                return jsonify({"error": "That was too long. Keep it under a minute."}), 413
            import numpy as np
            sound = np.frombuffer(request.get_data(), dtype="<i2").astype(np.float32) / 32768.0
            return jsonify({"text": transcribe(sound)})

        @app.route("/phone/notifications", methods=["GET", "POST", "DELETE"])
        def phone_notifications():
            phone_id = request.environ.get("wolfex.phone")
            if phone_id is None:
                abort(404)
            if request.method == "DELETE":
                phone_access.set_push(phone_id, None)
                return jsonify({"ok": True})
            if not phone_push.available():
                return jsonify({"error": "Notifications need one more install on the PC: pywebpush"}), 501
            if request.method == "GET":
                return jsonify({"key": phone_push.public_key()})
            subscription = phone_push.clean_subscription(request.get_json(silent=True))
            if subscription is None:
                return jsonify({"error": "This phone's notification service isn't supported."}), 400
            phone_access.set_push(phone_id, subscription)
            phone_push.send("Wolfex", "Notifications are on.", only=phone_id)
            return jsonify({"ok": True})

    @staticmethod
    def keep_signed_in(response, key=None):
        """Sets the phone's key, or renews it when the app opens."""
        response = make_response(response)
        key = key or request.cookies.get(phone_access.COOKIE)
        response.set_cookie(phone_access.COOKIE, key, max_age=phone_access.KEY_DAYS * 86400,
                            secure=True, httponly=True, samesite="Lax", path="/")
        response.headers["Cache-Control"] = "no-store"
        return response

    # ------------------------------------------------------------ on the PC (PC_ONLY_FOLDERS)

    def _add_pc_routes(self, app):
        def panel(note="", **extra):
            return jsonify({**phone_access.status(), "wifi": self._wifi.status(), "note": note, **extra})

        def failed(error):
            return jsonify({"error": str(error), "link": error.link}), 409

        def wanted_way():
            data = request.get_json(silent=True)
            wifi = isinstance(data, dict) and data.get("way") == phone_access.WIFI
            return phone_access.WIFI if wifi else phone_access.TAILSCALE

        @app.route("/phone/admin/status")
        def phone_status():
            return panel()

        @app.route("/phone/admin/on", methods=["POST"])
        def phone_on():
            try:
                if wanted_way() == phone_access.WIFI:
                    return panel(self._wifi.turn_on())
                return panel(phone_access.turn_on(self._port))
            except phone_access.PhoneAccessError as e:
                return failed(e)

        @app.route("/phone/admin/check", methods=["POST"])
        def phone_check():
            return panel(checks=phone_access.check_connection(self._port))

        @app.route("/phone/admin/certificate", methods=["POST"])
        def phone_certificate():
            data = request.get_json(silent=True)
            try:
                if isinstance(data, dict) and data.get("fresh") is True:
                    self._wifi.new_certificate()
                url = self._wifi.hand_out_certificate()
            except phone_access.PhoneAccessError as e:
                return failed(e)
            return panel(certificate_url=url, certificate_qr=qr_code(url))

        @app.route("/phone/admin/off", methods=["POST"])
        def phone_off():
            if wanted_way() == phone_access.WIFI:
                note = ""
                self._wifi.turn_off()
            else:
                note = phone_access.turn_off()
            self._drop_signed_out()
            return panel(note)

        @app.route("/phone/admin/code", methods=["POST"])
        def phone_code():
            way = wanted_way()
            wifi = self._wifi.status()
            try:
                if way == phone_access.WIFI and not wifi["running"]:
                    raise phone_access.PhoneAccessError(wifi["problem"] or "Turn on home Wi-Fi first.")
                code = phone_access.new_code(way)
            except phone_access.PhoneAccessError as e:
                return failed(e)
            address = wifi["address"] if way == phone_access.WIFI else phone_access.status()["address"]
            return panel(code=code, code_seconds=phone_access.CODE_SECONDS, code_way=way,
                         code_address=address + "/phone/welcome", qr=qr_code(address + "/phone/welcome"))

        @app.route("/phone/admin/remove", methods=["POST"])
        def phone_remove():
            data = request.get_json(silent=True)
            phone_access.remove_device(data.get("id") if isinstance(data, dict) else None)
            self._drop_signed_out()
            return panel()


def qr_code(address):
    """A picture of the address for the iPhone camera. It holds no code or key."""
    try:
        import segno
    except ImportError:
        return None
    return segno.make(address, error="m").svg_data_uri(scale=5, border=3, dark="#05070C", light="#FFFFFF")
