"""The web page, the status API and the audio stream."""

import json
import logging
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources

from radjyes.hub import Hub

log = logging.getLogger(__name__)

SEND_TIMEOUT_SECONDS = 30


class WebServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(
        self,
        address: tuple[str, int],
        hub: Hub,
        status: Callable[[], dict],
        max_listeners: int = 50,
    ):
        self.hub = hub
        self.max_listeners = max_listeners
        self.status = status
        self.page = resources.files("radjyes").joinpath("static/index.html").read_bytes()
        super().__init__(address, _Handler)


class _Handler(BaseHTTPRequestHandler):
    server: WebServer
    timeout = SEND_TIMEOUT_SECONDS

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        try:
            if path == "/":
                self._send(self.server.page, "text/html; charset=utf-8")
            elif path == "/api/status":
                body = json.dumps(self.server.status()).encode()
                self._send(body, "application/json")
            elif path == "/stream.mp3":
                self._stream()
            else:
                self.send_error(404)
        except (ConnectionError, TimeoutError):
            pass  # The listener went away.

    do_HEAD = do_GET

    def _send(self, body: bytes, content_type: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _stream(self) -> None:
        if self.server.hub.listener_count >= self.server.max_listeners:
            self.send_error(503, "Too many listeners")
            return
        self.send_response(200)
        self.send_header("Content-Type", "audio/mpeg")
        self.send_header("Cache-Control", "no-store")
        self.send_header("icy-name", "radjyes")
        self.end_headers()
        if self.command == "HEAD":
            return
        log.info("listener joined")
        chunks = self.server.hub.listen()
        try:
            for chunk in chunks:
                self.wfile.write(chunk)
        finally:
            chunks.close()
            log.info("listener left")

    def log_message(self, format: str, *args) -> None:
        log.debug(format, *args)
