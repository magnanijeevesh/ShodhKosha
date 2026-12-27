"""A checkpoint between Hermes Agent and Ollama.

Hermes can run programs, edit files and browse the web. Its private setup here
has all of that switched off, but settings can change with an update, so
ShodhKosha does not rely on them: Hermes reaches the model only through this
local gate, which refuses any request that offers the model a tool other than
the read-only library tools. A tool the model never hears of cannot be used.
"""

from __future__ import annotations

import http.client
import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Collection, Optional
from urllib.parse import urlsplit

_ALLOWED_PATHS = frozenset(
    ["/v1/chat/completions", "/v1/models", "/api/show", "/api/tags", "/api/version"]
)
_MODEL_PATHS = frozenset(["/v1/chat/completions", "/api/show"])
_MAXIMUM_REQUEST_BYTES = 32 * 1024 * 1024


def refusal_reason(
    path: str, body: Optional[dict], model_name: str, allowed_tools: Collection[str]
) -> str:
    """Why a request must not reach the model, or "" if it may."""
    if path not in _ALLOWED_PATHS:
        return f"requests to {path} are not allowed"
    if path not in _MODEL_PATHS:
        return ""
    if not isinstance(body, dict):
        return "the request could not be read"
    asked_model = body.get("model") or body.get("name")
    if asked_model != model_name:
        return f"the model {asked_model} was not chosen by the user"
    if body.get("functions"):
        return "it offered tools in an old format"
    for tool in body.get("tools") or []:
        function = tool.get("function") if isinstance(tool, dict) else None
        name = function.get("name") if isinstance(function, dict) else None
        if name not in allowed_tools:
            return f"it offered the tool {name}"
    return ""


class ModelGate:
    """Listens on this computer only. ``violation`` holds the first refusal."""

    def __init__(self, ollama_url: str, allowed_tools: Collection[str]) -> None:
        parts = urlsplit(ollama_url)
        self._upstream = (parts.hostname or "127.0.0.1", parts.port or 11434)
        self._allowed_tools = frozenset(allowed_tools)
        self.model_name = ""  # nothing passes until a question sets this
        self.violation = ""
        self._lock = threading.Lock()
        self._connections: set[http.client.HTTPConnection] = set()

        gate = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                gate._handle(self)

            def do_POST(self) -> None:  # noqa: N802
                gate._handle(self)

            def log_message(self, *_: object) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def open_for(self, model_name: str) -> None:
        with self._lock:
            self.model_name = model_name
            self.violation = ""

    def shut(self) -> None:
        """Refuse everything from now on and break off answers in progress."""
        with self._lock:
            self.model_name = ""
            connections = list(self._connections)
        for connection in connections:
            if connection.sock is not None:
                try:
                    connection.sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    def close(self) -> None:
        self.shut()
        self._server.shutdown()
        self._server.server_close()

    def _handle(self, handler: BaseHTTPRequestHandler) -> None:
        try:
            length = int(handler.headers.get("Content-Length") or 0)
        except ValueError:
            length = _MAXIMUM_REQUEST_BYTES + 1
        path = urlsplit(handler.path).path.rstrip("/")
        raw_body, body = b"", None
        # Without a stated length (chunked) the body stays None and is refused below.
        if 0 < length <= _MAXIMUM_REQUEST_BYTES:
            raw_body = handler.rfile.read(length)
            try:
                body = json.loads(raw_body)
            except ValueError:
                body = None

        with self._lock:
            model_name = self.model_name
            if not model_name:
                reason = "the question was stopped"
            else:
                reason = refusal_reason(path, body, model_name, self._allowed_tools)
                if reason and path in _MODEL_PATHS and not self.violation:
                    self.violation = reason
            connection = http.client.HTTPConnection(*self._upstream, timeout=600)
            if not reason:
                self._connections.add(connection)
        if reason:
            self._reply(handler, 403, json.dumps({"error": {"message": f"Refused: {reason}"}}))
            return
        started = False
        try:
            # What was checked is what is sent, not the original bytes.
            checked_body = json.dumps(body) if body is not None else None
            connection.request(
                handler.command, path, checked_body, {"Content-Type": "application/json"}
            )
            response = connection.getresponse()
            handler.send_response(response.status)
            handler.send_header(
                "Content-Type", response.getheader("Content-Type", "application/json")
            )
            handler.end_headers()
            started = True
            while piece := response.read1(65536):
                handler.wfile.write(piece)
                handler.wfile.flush()
        except (OSError, http.client.HTTPException):
            if not started:
                try:
                    self._reply(handler, 502, '{"error": {"message": "Ollama did not answer"}}')
                except OSError:
                    pass
        finally:
            with self._lock:
                self._connections.discard(connection)
            connection.close()

    @staticmethod
    def _reply(handler: BaseHTTPRequestHandler, status: int, text: str) -> None:
        handler.send_response(status)
        handler.send_header("Content-Type", "application/json")
        handler.end_headers()
        handler.wfile.write(text.encode("utf-8"))
