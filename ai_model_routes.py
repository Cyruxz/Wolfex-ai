"""
Wolfex Assistant - HTTP routes for the AI MODEL panel.

Keys pass through here once, from the panel to Windows Credential Manager. They are never
logged and never sent back to the page. Only this PC can use these routes, not a phone.
"""

from flask import jsonify, request

import ai_model
from actions import ActionError
from connectors_routes import pc_only


def register_ai_model_routes(app, changed):
    """changed() runs after every successful change."""

    def change(work):
        refused = pc_only()
        if refused:
            return refused
        data = request.get_json(silent=True)
        try:
            work(data if isinstance(data, dict) else {})
        except ActionError as error:
            return jsonify({"error": str(error)}), 400
        except OSError as error:
            return jsonify({"error": f"I couldn't save that setting ({type(error).__name__})."}), 500
        changed()
        return jsonify(ai_model.describe())

    @app.route("/brain")
    def ai_model_show():
        return pc_only() or jsonify(ai_model.describe())

    @app.route("/brain/choose", methods=["POST"])
    def ai_model_choose():
        return change(lambda data: ai_model.choose(data.get("provider"), data.get("model"), data.get("key")))

    @app.route("/brain/forget-key", methods=["POST"])
    def ai_model_forget_key():
        return change(lambda data: ai_model.forget_key(data.get("provider")))
