"""
Wolfex Assistant - HTTP routes for the Connectors panel.

Tokens pass through here once, from the panel to Windows Credential Manager. They are
never logged and never sent back to the page. phone_access.py refuses these routes to a
signed-in phone; as a second check, they answer only this PC's own browser.
"""

from flask import jsonify, request

import connectors
from actions import ActionError
from local_only import LOCAL_ADDRS
from phone_access import is_forwarded


def pc_only():
    """None for this PC's own browser, else the refusal to send."""
    # Tailscale passes a phone's requests on from this PC's own address.
    if request.remote_addr in LOCAL_ADDRS and not is_forwarded(request.environ):
        return None
    return jsonify({"error": "This can only be changed on the PC running Wolfex."}), 403


def register_connector_routes(app):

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
        return jsonify(connectors.describe())

    @app.route("/connectors")
    def connectors_list():
        return pc_only() or jsonify(connectors.describe())

    @app.route("/connectors/<connector_id>/switch", methods=["POST"])
    def connectors_switch(connector_id):
        return change(lambda data: connectors.set_on(connector_id, data.get("on") is True))

    @app.route("/connectors/<connector_id>/sign-in", methods=["POST"])
    def connectors_sign_in(connector_id):
        return change(lambda data: connectors.sign_in(connector_id, data.get("secret")))

    @app.route("/connectors/<connector_id>/sign-out", methods=["POST"])
    def connectors_sign_out(connector_id):
        return change(lambda data: connectors.sign_out(connector_id))
