"""
Wolfex Assistant - Notifications on the phone.

Sent through Apple's push service, which every iPhone app uses. The text is encrypted for the
phone first, so Apple can't read it. Works only while Wolfex is running on this PC.
"""

import base64
import json
import threading
from urllib.parse import urlsplit

import phone_access

MAX_TEXT = 300


def _b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _make_key():
    from cryptography.hazmat.primitives.asymmetric import ec
    number = ec.generate_private_key(ec.SECP256R1()).private_numbers().private_value
    return _b64(number.to_bytes(32, "big"))


def available():
    try:
        import pywebpush  # noqa: F401
    except ImportError:
        return False
    return True


def public_key():
    """The page needs this to ask the iPhone for permission to notify."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    private = phone_access.push_key(_make_key)
    number = int.from_bytes(base64.urlsafe_b64decode(private + "=="), "big")
    point = ec.derive_private_key(number, ec.SECP256R1()).public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return _b64(point)


def clean_subscription(raw):
    """Returns the parts we need, or None. Only Apple's push servers are accepted."""
    try:
        endpoint, keys = raw["endpoint"], raw["keys"]
        parts = urlsplit(endpoint)
        if (parts.scheme != "https" or parts.port not in (None, 443)
                or not (parts.hostname or "").endswith(".push.apple.com")):
            return None
        if len(base64.urlsafe_b64decode(keys["p256dh"] + "==")) != 65:
            return None
        if len(base64.urlsafe_b64decode(keys["auth"] + "==")) != 16:
            return None
        return {"endpoint": endpoint, "keys": {"p256dh": keys["p256dh"], "auth": keys["auth"]}}
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def send(title, text, only=None):
    """Notifies every signed-in phone that allowed it, or just the one with id `only`."""
    targets = [(i, sub) for i, sub in phone_access.push_targets() if only in (None, i)]
    if targets and available():
        threading.Thread(target=_send_all, args=(targets, title, text), daemon=True).start()


def _send_all(targets, title, text):
    from pywebpush import WebPushException, webpush
    if len(text) > MAX_TEXT:
        text = text[:MAX_TEXT - 1] + "…"
    for device_id, subscription in targets:
        try:
            webpush(subscription, json.dumps({"title": title, "body": text}),
                    vapid_private_key=phone_access.push_key(_make_key),
                    vapid_claims={"sub": phone_access.push_contact()}, ttl=3600, timeout=15)
        except WebPushException as e:
            code = getattr(e.response, "status_code", None)
            if code in (404, 410):    # the app was removed from the phone, or notifications were turned off
                phone_access.set_push(device_id, None)
            else:
                print(f"[Phone notification failed: {code or type(e).__name__}]")
        except Exception as e:
            print(f"[Phone notification failed: {type(e).__name__}]")
