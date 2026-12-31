"""
Wolfex Assistant - Home Wi-Fi connection for the phone (off until you turn it on).

The second way to use Wolfex on the phone, for when Tailscale doesn't work. It opens one extra
secure (HTTPS) address on your home network. phone_access.py checks every request there: only a
phone that signed in with a one-time code gets through, and nothing is shown to other devices.

It listens only while this PC is behind the same router as when you turned it on, so taking a
laptop to a cafe closes it.

The iPhone must trust a certificate made here. The key that could make more certificates is thrown
away at once, so the certificate can only ever stand for this PC.
"""

import datetime
import ipaddress
import os
import re
import secrets
import socket
import ssl
import struct
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import phone_access
from phone_access import PhoneAccessError

PORT = 5443              # the secure address
CERTIFICATE_PORT = 5080  # hands the certificate to the iPhone, for a few minutes only
CERTIFICATE_DAYS = 800   # iOS refuses certificates that last longer than 825 days
CERTIFICATE_MINUTES = 10
CHECK_SECONDS = 20
FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "phone_wifi")
SERVER_FILE = os.path.join(FOLDER, "server.pem")    # private: this PC's key. Never share it.
PHONE_FILE = os.path.join(FOLDER, "wolfex.cer")     # public: what the iPhone installs


# ---------------------------------------------------------------- the network this PC is on

def pc_name():
    """The name iPhones can find this PC by on the same network."""
    name = re.sub(r"[^a-z0-9-]", "-", socket.gethostname().split(".")[0].lower()).strip("-")
    return f"{name or 'wolfex'}.local"


def pc_address():
    """This PC's address on the home network, or None."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))    # sends nothing; only asks which connection would be used
            address = ipaddress.ip_address(s.getsockname()[0])
        except OSError:
            return None
    return str(address) if address.is_private and not address.is_loopback and not address.is_link_local else None


def _powershell(command):
    try:
        done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
                              capture_output=True, timeout=15, stdin=subprocess.DEVNULL,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return done.stdout.decode("utf-8", "replace").strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _router_from_windows():
    import ctypes
    helper = ctypes.WinDLL("iphlpapi")
    route = (ctypes.c_uint32 * 14)()    # MIB_IPFORWARDROW; number 3 is the router's address
    anywhere = struct.unpack("<I", socket.inet_aton("192.0.2.1"))[0]
    if helper.GetBestRoute(ctypes.c_uint32(anywhere), ctypes.c_uint32(0), ctypes.byref(route)) != 0 or not route[3]:
        return None
    hardware, size = (ctypes.c_ubyte * 8)(), ctypes.c_ulong(6)
    if helper.SendARP(ctypes.c_uint32(route[3]), ctypes.c_uint32(0), ctypes.byref(hardware), ctypes.byref(size)) != 0:
        return None
    return bytes(hardware[:size.value]).hex() or None


def router_id():
    """The router's hardware address, which tells one network from another. None if unknown."""
    if not sys.platform.startswith("win"):
        return None
    try:
        found = _router_from_windows()
    except (OSError, AttributeError):
        found = None
    if not found:
        found = _powershell("$r = Get-NetRoute -DestinationPrefix 0.0.0.0/0 | Sort-Object { $_.RouteMetric + $_.InterfaceMetric }"
                            " | Select-Object -First 1; (Get-NetNeighbor -IPAddress $r.NextHop"
                            " -InterfaceIndex $r.InterfaceIndex).LinkLayerAddress")
        found = re.sub(r"[^0-9a-f]", "", found.lower())
    return found if found and set(found) != {"0"} else None


def _windows_calls_it_public(address):
    if not sys.platform.startswith("win"):
        return False
    return _powershell(f"(Get-NetConnectionProfile -InterfaceIndex (Get-NetIPAddress -IPAddress {address})"
                       ".InterfaceIndex).NetworkCategory") == "Public"


# ---------------------------------------------------------------- the certificate

def make_certificate(name, address):
    """Makes a certificate for the iPhone to trust and this PC's own, signed by it."""
    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    except ImportError:
        raise PhoneAccessError("This needs one more install on the PC. In PowerShell, run: "
                               "py -3.11 -m pip install cryptography   Then start Wolfex again.") from None

    title = f"Wolfex PC {secrets.randbelow(9000) + 1000}"
    start = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0) - datetime.timedelta(days=1)
    end = start + datetime.timedelta(days=CERTIFICATE_DAYS)

    def named(text):
        return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, text)])

    def build(subject, public_key):
        return (x509.CertificateBuilder().subject_name(named(subject)).issuer_name(named(title))
                .public_key(public_key).serial_number(x509.random_serial_number())
                .not_valid_before(start).not_valid_after(end)
                .add_extension(x509.SubjectKeyIdentifier.from_public_key(public_key), critical=False))

    def usage(**on):
        every = ("digital_signature", "content_commitment", "key_encipherment", "data_encipherment",
                 "key_agreement", "key_cert_sign", "crl_sign", "encipher_only", "decipher_only")
        return x509.KeyUsage(**{use: use in on for use in every})

    signer, own = (rsa.generate_private_key(public_exponent=65537, key_size=2048) for _ in range(2))
    trusted = (build(title, signer.public_key())
               .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
               .add_extension(usage(key_cert_sign=True, crl_sign=True), critical=True)
               .sign(signer, hashes.SHA256()))
    server = (build(name, own.public_key())
              .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
              .add_extension(usage(digital_signature=True, key_encipherment=True), critical=True)
              .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
              .add_extension(x509.SubjectAlternativeName(
                  [x509.DNSName(name), x509.IPAddress(ipaddress.ip_address(address))]), critical=False)
              .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(signer.public_key()), critical=False)
              .sign(signer, hashes.SHA256()))
    # `signer` is not saved anywhere, so nobody can use it to imitate another website.

    os.makedirs(FOLDER, exist_ok=True)
    pem = serialization.Encoding.PEM
    for path, data in (
            (SERVER_FILE, own.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
             + server.public_bytes(pem)),
            (PHONE_FILE, trusted.public_bytes(serialization.Encoding.DER))):
        with open(path + ".tmp", "wb") as f:
            f.write(data)
        os.replace(path + ".tmp", path)
    return {"title": title, "name": name, "address": address, "until": end.timestamp()}


def _certificate_fits(certificate):
    return bool(certificate) and certificate.get("name") == pc_name() and certificate["until"] > time.time() \
        and os.path.isfile(SERVER_FILE) and os.path.isfile(PHONE_FILE)


# ---------------------------------------------------------------- the secure address

def _make_server(address, app, tls):
    from werkzeug.serving import ThreadedWSGIServer

    class Server(ThreadedWSGIServer):
        """Agrees on encryption in each connection's own thread, so one stuck phone can't block the rest."""

        def finish_request(self, request, client_address):
            request.settimeout(75)    # the open chat is never quiet for longer than about 25 seconds
            try:
                secure = tls.wrap_socket(request, server_side=True)
            except OSError:           # includes a phone that doesn't trust the certificate yet
                return
            try:
                super().finish_request(secure, client_address)
            finally:
                self.shutdown_request(secure)

        def handle_error(self, request, client_address):
            if not isinstance(sys.exc_info()[1], OSError):    # phones drop connections all the time
                super().handle_error(request, client_address)

    server = Server(address, PORT, app)
    server.ssl_context = tls    # tells the app that these requests are https
    return server


class HomeWifi:
    def __init__(self, app):
        self._app = app
        self._lock = threading.RLock()
        self._server = None
        self._address = None       # where the server listens now
        self._problem = ""
        self._unknown = 0          # times in a row that the router could not be recognised
        self._handout = None       # {"server", "url", "until", "taken"}
        self._watching = False

    def _run_app(self, environ, start_response):
        environ["wolfex.home_wifi"] = True    # headers can't set this, so nobody can fake or hide it
        return self._app.wsgi_app(environ, start_response)

    # ---- used by the panel on the PC

    def turn_on(self):
        """Returns a note for the user, or ''."""
        address, router = pc_address(), router_id()
        if not address:
            raise PhoneAccessError("This PC isn't on a home network right now. Connect it to your Wi-Fi, turn off "
                                   "any VPN, and try again.")
        if not router:
            raise PhoneAccessError("I couldn't recognise your router, so I left this off. Reconnect the PC to your "
                                   "Wi-Fi and try again.")
        with self._lock:
            certificate = phone_access.wifi().get("certificate")
            if not _certificate_fits(certificate):
                certificate = make_certificate(pc_name(), address)
            phone_access.set_wifi(enabled=True, router=router, certificate=certificate)
            self._stop()
            self._unknown = 0
            self.check()
            if self._server is None:
                phone_access.set_wifi(enabled=False)
                raise PhoneAccessError(self._problem or "I couldn't open the home Wi-Fi address.")
        self.start_watching()
        if _windows_calls_it_public(address):
            return ("Windows treats this Wi-Fi as Public, which usually blocks your phone. On the PC, open Settings, "
                    "Network & internet, your Wi-Fi's properties, and choose Private network.")
        return ""

    def turn_off(self):
        phone_access.set_wifi(enabled=False)
        with self._lock:
            self._stop()
            self._problem = ""

    def new_certificate(self):
        """For when the iPhone lost the old one or this PC's address changed."""
        address = pc_address()
        if not address:
            raise PhoneAccessError("This PC isn't on a home network right now.")
        with self._lock:
            phone_access.set_wifi(certificate=make_certificate(pc_name(), address))
            self._stop()
            self.check()

    def hand_out_certificate(self):
        """Offers the certificate at a random address for a few minutes. Returns that address."""
        with self._lock:
            if self._address is None:
                raise PhoneAccessError(self._problem or "Turn on home Wi-Fi first.")
            self._stop_handout()
            with open(PHONE_FILE, "rb") as f:
                data = f.read()
            path = f"/{secrets.token_urlsafe(6)}/wolfex.cer"
            handout = {"until": time.monotonic() + CERTIFICATE_MINUTES * 60, "taken": False}

            class Handler(BaseHTTPRequestHandler):
                timeout = 15

                def do_GET(self):
                    if self.path != path:
                        self.send_error(404)
                        return
                    self.send_response(200)
                    self.send_header("Content-Type", "application/x-x509-ca-cert")
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(data)
                    handout["taken"] = True

                def log_message(self, *_):
                    pass

            try:
                server = ThreadingHTTPServer((self._address, CERTIFICATE_PORT), Handler)
            except OSError as e:
                raise PhoneAccessError(f"Another program is using port {CERTIFICATE_PORT}: {e}") from None
            server.daemon_threads = True
            handout.update(server=server, url=f"http://{self._address}:{CERTIFICATE_PORT}{path}")
            self._handout = handout
            threading.Thread(target=server.serve_forever, daemon=True).start()
            timer = threading.Timer(CERTIFICATE_MINUTES * 60, self._stop_handout, args=(handout,))
            timer.daemon = True
            timer.start()
            return handout["url"]

    def status(self):
        saved = phone_access.wifi()
        certificate = saved.get("certificate") or {}
        with self._lock:
            # The number address works only if the certificate names it.
            backup = self._address if self._address and self._address == certificate.get("address") else None
            return {"enabled": bool(saved.get("enabled")), "running": self._server is not None,
                    "problem": self._problem if saved.get("enabled") else "",
                    "address": f"https://{pc_name()}:{PORT}",
                    "backup_address": f"https://{backup}:{PORT}" if backup else "",
                    "certificate": certificate.get("title", ""),
                    "certificate_taken": bool(self._handout and self._handout["taken"])}

    # ---- keeping it open at home, and only there

    def start_watching(self):
        with self._lock:
            if self._watching:
                return
            self._watching = True
        threading.Thread(target=self._watch, daemon=True).start()

    def _watch(self):
        while True:
            try:
                if phone_access.wifi().get("enabled"):
                    self.check()
            except Exception as e:
                print(f"[Home Wi-Fi check failed, retrying]: {e}")
            time.sleep(CHECK_SECONDS)

    def check(self):
        """Opens, moves or closes the address to match the network the PC is on now."""
        saved = phone_access.wifi()
        address, router = pc_address(), router_id()
        with self._lock:
            if not saved.get("enabled") or not phone_access.wifi().get("enabled"):
                self._stop()
                return
            self._unknown = 0 if router else self._unknown + 1
            if router is None and address and address == self._address and self._unknown < 2:
                return    # one missed answer from the router; look again before closing
            if not address:
                self._close("This PC isn't connected to your home network.")
            elif router != saved.get("router"):
                self._close("This PC is on a different network, so I closed the home Wi-Fi address. If this is your "
                            "home with a new router, turn home Wi-Fi off and on again.")
            elif not _certificate_fits(saved.get("certificate")):
                self._close("The certificate no longer fits this PC. Turn home Wi-Fi off and on again, then install "
                            "the new one on the iPhone.")
            elif address != self._address:
                self._stop()
                self._open(address)

    def _open(self, address):
        try:
            tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            tls.minimum_version = ssl.TLSVersion.TLSv1_2
            tls.load_cert_chain(SERVER_FILE)
            self._server = _make_server(address, self._run_app, tls)
        except (OSError, SystemExit) as e:    # werkzeug exits when the port is taken
            self._problem = f"I couldn't open port {PORT}. Another program may be using it. ({e})"
            return
        self._address, self._problem = address, ""
        phone_access.set_wifi_hosts({f"{pc_name()}:{PORT}", f"{address}:{PORT}"})
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def _close(self, why):
        self._stop()
        self._problem = why

    def _stop(self):
        phone_access.set_wifi_hosts(set())    # refuses everything, even on connections still open
        server, self._server, self._address = self._server, None, None
        if server:
            server.shutdown()
            server.server_close()
        self._stop_handout()

    def _stop_handout(self, only=None):
        with self._lock:
            handout = self._handout
            if handout is None or (only is not None and only is not handout):
                return
            self._handout = None
        handout["server"].shutdown()
        handout["server"].server_close()
