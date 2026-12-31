"""
Wolfex Assistant - Native Desktop App Window
Wraps the same web interface in a real app window (no browser address bar/tabs),
using pywebview. This is what gives Wolfex a "real app" feel instead of a browser tab.

Run with: py -3.11 desktop_app.py
Requires: pywebview (pip install pywebview) and Edge WebView2 Runtime
(pre-installed on Windows 11; Windows 10 may need a one-time install from Microsoft).
"""

import threading
import webview

from app import app, socketio, start_server


def run_flask_server():
    start_server(open_browser_tab=False)


if __name__ == "__main__":
    print("=== Wolfex Desktop ===")
    print("Starting server and opening the app window...")

    threading.Thread(target=run_flask_server, daemon=True).start()

    webview.create_window(
        title="Wolfex",
        url="http://127.0.0.1:5000",
        width=430,
        height=720,
        resizable=True,
        background_color="#0B0E14",
    )
    # Without this, the Download button on file cards does nothing inside the native window.
    webview.settings['ALLOW_DOWNLOADS'] = True
    webview.start()
