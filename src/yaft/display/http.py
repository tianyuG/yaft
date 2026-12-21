"""Serve frames over HTTP for a network e-paper screen such as the Inkplate 10.

The screen polls `/frame.json` (a few bytes) and, when `id` changes, downloads
`/frame.bin` and draws it, with a fast partial update or a full refresh as
`full` says.

  GET  /frame.json   {"id", "full", "format", "width", "height", "bytes"}
  GET  /frame.bin    raw pixels in the panel's native orientation:
                       format "bw1":  1 bit per pixel, rows padded to whole bytes,
                                      most significant bit first, 1 = black
                       format "grey3": 4 bits per pixel (high nibble first),
                                      values 0 (black) to 7 (white)
  GET  /frame.png    the same frame as a PNG, for checking in a browser
                     "quiet" is true while yaft sleeps through quiet hours; the screen
                     then polls less often (a touch pad still wakes yaft at once)
  GET  /log          the most recent log lines as plain text, newest last, for reading
                     in a browser on the home network. ?lines=N (default 300, at most
                     1000) and ?q=text (only lines containing text, e.g. q=aircraft)
  POST /command      body "next", "previous" (change aerodrome), "refresh" (redraw now) or
                     "wake" (end the quiet-hours sleep). During that sleep any command wakes
                     yaft and does nothing else.

There is no authentication: bind it to your local network only.
"""

from __future__ import annotations

import io
import json
import logging
import queue
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from PIL import Image

from .. import logs
from ..render.palette import Palette
from .base import Display

log = logging.getLogger(__name__)

COMMANDS = {"next", "previous", "refresh", "wake"}


def encode(image: Image.Image, pal: Palette) -> tuple[str, bytes]:
    """Pack a quantized RGB frame into the raw format the screen draws directly."""
    grey = image.convert("L")
    if pal.levels == 2:
        # PIL mode "1" packs MSB first with 1 = white; the screen wants 1 = black
        bw = grey.point(lambda v: 255 if v < 128 else 0).convert("1", dither=Image.Dither.NONE)
        return "bw1", bw.tobytes()
    if pal.levels == 8:
        levels = grey.point(lambda v: round(v * 7 / 255)).tobytes()
        if len(levels) % 2:
            levels += b"\x00"
        packed = bytes((levels[i] << 4) | levels[i + 1] for i in range(0, len(levels), 2))
        return "grey3", packed
    raise ValueError(f"the HTTP display doesn't support the {pal.name} palette")


def log_text(query: dict[str, list[str]]) -> str:
    """Body of GET /log: recent log lines, optionally filtered by `q`."""
    try:
        n = max(1, min(logs.RECENT_LINES, int(query.get("lines", ["300"])[0])))
    except ValueError:
        n = 300
    lines = logs.recent.tail()
    q = query.get("q", [""])[0].lower()
    if q:
        lines = [ln for ln in lines if q in ln.lower()]
    lines = lines[-n:]
    if not lines:
        return "(no log lines yet" + (f" containing {q!r}" if q else "") + ")\n"
    return "\n".join(lines) + "\n"


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def server_bind(self):
        # HTTPServer.server_bind() looks up the host's fully-qualified name, which
        # can stall for ~30 s without reverse DNS; nothing here needs it.
        self.socket.bind(self.server_address)
        self.server_address = self.socket.getsockname()
        self.server_name, self.server_port = "yaft", self.server_address[1]


class HttpDisplay(Display):
    name = "http"
    native = True
    supports_partial = True  # the screen decides; Inkplate does partial updates in black-and-white mode

    def __init__(self, pal: Palette, bind: str, port: int, commands: queue.Queue | None = None):
        self.pal = pal
        self.commands = commands
        self._lock = threading.Lock()
        self._meta = {"id": 0, "full": True, "format": "", "width": 0, "height": 0, "bytes": 0, "quiet": False}
        self._bin = b""
        self._png = b""
        display = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):  # keep the journal quiet; polls are frequent
                log.debug("%s %s", self.address_string(), fmt % args)

            def _send(self, body: bytes, ctype: str, code: int = 200):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                with display._lock:
                    meta, binary, png = dict(display._meta), display._bin, display._png
                parts = urlsplit(self.path)
                path = parts.path
                if path == "/log":
                    self._send(log_text(parse_qs(parts.query)).encode(), "text/plain; charset=utf-8")
                elif path == "/frame.json":
                    self._send(json.dumps(meta).encode(), "application/json")
                elif path == "/frame.bin" and binary:
                    self._send(binary, "application/octet-stream")
                elif path == "/frame.png" and png:
                    self._send(png, "image/png")
                else:
                    self._send(b"not found\n", "text/plain", 404)

            def do_POST(self):
                if self.path.split("?")[0] != "/command":
                    return self._send(b"not found\n", "text/plain", 404)
                length = min(int(self.headers.get("Content-Length") or 0), 64)
                cmd = self.rfile.read(length).decode(errors="replace").strip().lower()
                if cmd not in COMMANDS or display.commands is None:
                    return self._send(f"unknown command; use one of {sorted(COMMANDS)}\n".encode(), "text/plain", 400)
                display.commands.put(cmd)
                self._send(b"ok\n", "text/plain")

        self.server = _Server((bind, port), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, name="yaft-http", daemon=True)
        self.thread.start()
        log.info("serving frames on http://%s:%d/frame.png", bind or "0.0.0.0", self.server.server_address[1])

    @property
    def port(self) -> int:
        return self.server.server_address[1]

    def show(self, image: Image.Image, full: bool = True) -> None:
        fmt, binary = encode(image, self.pal)
        buf = io.BytesIO()
        image.save(buf, "PNG")
        with self._lock:
            self._meta = {"id": self._meta["id"] + 1, "full": full, "format": fmt, "width": image.width,
                          "height": image.height, "bytes": len(binary), "quiet": self._meta["quiet"]}
            self._bin, self._png = binary, buf.getvalue()

    def set_quiet(self, quiet: bool) -> None:
        with self._lock:
            self._meta = {**self._meta, "quiet": quiet}

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
