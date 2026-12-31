"""
Wolfex Assistant - HTTP routes for the TELEGRAM panel.

The bot token passes through here once, from the panel to Windows Credential Manager. It is never
logged and never sent back to the page. Only this PC can use these routes, not a phone.
"""

from flask import jsonify, request

import security_watch
from actions import ActionError
from connectors_routes import pc_only
from phone_routes import qr_code


def register_telegram_routes(app, link):

    def panel():
        state = link.status()
        return jsonify({**state, "qr": qr_code(state["link"]) if state["link"] else None,
                        "security": security_watch.status()})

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
        return panel()

    @app.route("/telegram")
    def telegram_show():
        return pc_only() or panel()

    @app.route("/telegram/connect", methods=["POST"])
    def telegram_connect():
        return change(lambda data: link.connect(data.get("token")))

    @app.route("/telegram/link", methods=["POST"])
    def telegram_new_link():
        return change(lambda data: link.new_link())

    @app.route("/telegram/switch", methods=["POST"])
    def telegram_switch():
        return change(lambda data: link.set_on(data.get("on") is True))

    @app.route("/telegram/forget", methods=["POST"])
    def telegram_forget():
        return change(lambda data: link.forget())

    @app.route("/telegram/test", methods=["POST"])
    def telegram_test():
        return change(lambda data: security_watch.test_alert())
