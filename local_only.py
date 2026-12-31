"""
Wolfex Assistant - Local-only access guard.

Wolfex can lock or shut down this PC, so the web server must obey only this PC and
only Wolfex's own page. This wraps the whole server, including the Socket.IO chat
channel, which Flask's own request hooks never see. New routes are covered too.

A request is refused when:
  * it comes from another device;
  * it uses an address other than 127.0.0.1/localhost (stops "DNS rebinding", where
    a website points its own name at your PC);
  * the browser says another website or app page sent it.

The one exception is a phone you signed in yourself, which is off by default and has its
own, stricter rules in phone_access.py.
"""

import phone_access
import security_watch

HOST = "127.0.0.1"   # Only this PC can connect. Never change this to 0.0.0.0.
PORT = 5000
URL = f"http://{HOST}:{PORT}"

LOCAL_ADDRS = {"127.0.0.1", "::1", "::ffff:127.0.0.1"}
ALLOWED_HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
ALLOWED_ORIGINS = [f"http://{host}" for host in sorted(ALLOWED_HOSTS)]


NEED_CODE_PAGE = (b'<!DOCTYPE html><html lang="en"><meta name="viewport" content="width=device-width, initial-scale=1">'
                  b'<title>Sign-in code needed</title><body style="font:18px/1.5 system-ui;padding:24px">'
                  b"<p>On your PC, press <b>PHONE</b>, then <b>Get a sign-in code</b>. "
                  b'Then <a href="/phone/welcome">try again</a>.</p></body></html>')


def origin_allowed(origin, environ=None):
    """For the chat channel, which checks this on top of LocalOnly."""
    return origin in ALLOWED_ORIGINS or (origin is not None and origin in phone_access.allowed_origins())


def refusal_reason(environ):
    """Returns why a request must be refused, or None if it is allowed."""
    if environ.get("wolfex.home_wifi"):    # set by home_wifi.py's own address, never by a header
        return phone_access.check(environ)
    if environ.get("REMOTE_ADDR") not in LOCAL_ADDRS:
        return "another device"
    if phone_access.is_forwarded(environ):
        return phone_access.check(environ)
    host = environ.get("HTTP_HOST", "").lower()
    if host not in ALLOWED_HOSTS:
        return "unexpected address"
    origin = environ.get("HTTP_ORIGIN")
    if origin is not None and origin.lower() != f"http://{host}":
        return "another website"
    # Browsers leave Origin out of some requests (images, scripts, links) but add this.
    if environ.get("HTTP_SEC_FETCH_SITE", "none") not in ("none", "same-origin"):
        # Following a link to the Wolfex page itself is harmless, so that still works.
        opens_home_page = (
            environ.get("REQUEST_METHOD") == "GET"
            and environ.get("PATH_INFO") == "/"
            and environ.get("HTTP_SEC_FETCH_MODE") == "navigate"
            and environ.get("HTTP_SEC_FETCH_DEST") == "document"
        )
        if not opens_home_page:
            return "another website"
    return None


class LocalOnly:
    """WSGI wrapper that answers 403 before any Wolfex code sees a refused request."""

    def __init__(self, wsgi_app):
        self.wsgi_app = wsgi_app

    def __call__(self, environ, start_response):
        reason = refusal_reason(environ)
        if reason is None:
            return self.wsgi_app(environ, start_response)
        if reason == phone_access.SIGN_IN and environ.get("PATH_INFO") == "/":
            start_response("302 Found", [("Location", "/phone/welcome"), ("Content-Length", "0"),
                                         ("Cache-Control", "no-store")])
            return [b""]
        print(f"[Blocked request: {reason}]")
        security_watch.request_refused(reason)
        kind = "text/plain; charset=utf-8"
        body = b"Wolfex only accepts requests from its own page on this PC, or a phone you signed in."
        if reason == phone_access.NEED_CODE:
            kind, body = "text/html; charset=utf-8", NEED_CODE_PAGE
        start_response("403 Forbidden", [
            ("Content-Type", kind),
            ("Content-Length", str(len(body))),
            ("Connection", "close"),
        ])
        return [body]
