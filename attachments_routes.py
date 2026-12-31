"""
Wolfex Assistant - HTTP routes for attachments.

Security: these endpoints let a client put files on your PC and open them, so they
only answer to the machine Wolfex runs on (localhost) and to a phone you signed in.
local_only.py also guards the whole server and refuses other websites; this is a second check.
"""

import os
import json

from flask import jsonify, request, send_file, abort

import attachments
from local_only import LOCAL_ADDRS


def _blocked():
    # phone_access.py sets "wolfex.phone" after checking the phone's key. On home Wi-Fi the phone
    # has its own address, so the address alone would refuse it.
    if request.remote_addr in LOCAL_ADDRS or "wolfex.phone" in request.environ:
        return None
    return jsonify({"error": "Attachments only work on the PC running Wolfex, or a phone you signed in."}), 403


def register_attachment_routes(app, notify=None):
    app.config["MAX_CONTENT_LENGTH"] = 250 * 1024 * 1024

    def _changed():
        if notify:
            try:
                notify()
            except Exception:
                pass

    @app.route("/attachments")
    def att_list():
        b = _blocked()
        if b:
            return b
        return jsonify({"attachments": attachments.list_active()})

    @app.route("/attachments/upload", methods=["POST"])
    def att_upload():
        b = _blocked()
        if b:
            return b
        files = request.files.getlist("files")
        try:
            paths = json.loads(request.form.get("paths", "[]"))
        except ValueError:
            paths = []
        items = []
        for i, f in enumerate(files):
            name = paths[i] if i < len(paths) and paths[i] else f.filename
            items.append((name, f.read()))
        if not items:
            return jsonify({"error": "No files received"}), 400
        result = attachments.save_uploads(items)
        _changed()
        return jsonify(result)

    @app.route("/attachments/remove", methods=["POST"])
    def att_remove():
        b = _blocked()
        if b:
            return b
        data = request.get_json(silent=True) or {}
        ok = attachments.remove(data.get("id"))
        _changed()
        return jsonify({"ok": ok})

    @app.route("/attachments/clear", methods=["POST"])
    def att_clear():
        b = _blocked()
        if b:
            return b
        n = attachments.clear()
        _changed()
        return jsonify({"cleared": n})

    @app.route("/media/<area>/<path:rel>")
    def media(area, rel):
        b = _blocked()
        if b:
            return b
        p = attachments.resolve_media(area, rel)
        if not p:
            abort(404)
        return send_file(p, as_attachment=request.args.get("download") == "1")

    def _file_from_request():
        data = request.get_json(silent=True) or {}
        p = attachments.resolve_media(data.get("area", "outputs"), str(data.get("name", "")))
        return p

    @app.route("/files/reveal", methods=["POST"])
    def reveal():
        b = _blocked()
        if b:
            return b
        p = _file_from_request()
        if not p or not attachments.reveal_in_folder(p):
            return jsonify({"error": "Could not show that file"}), 404
        return jsonify({"ok": True})

    @app.route("/files/open", methods=["POST"])
    def open_file():
        b = _blocked()
        if b:
            return b
        p = _file_from_request()
        if not p:
            return jsonify({"error": "File not found"}), 404
        if os.path.splitext(p)[1].lower() not in attachments.SAFE_OPEN_EXTS:
            return jsonify({"error": "For safety I only open documents, images and text files."}), 400
        if not attachments.open_output(p):
            return jsonify({"error": "Could not open that file"}), 404
        return jsonify({"ok": True})
