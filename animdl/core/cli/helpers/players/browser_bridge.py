"""Private, short-lived HTTP relay for the LibreWolf HLS player.

Only URLs registered by AnimDL or discovered in its playlists can be requested.
Run as a separate process so playback outlives the CLI/browser launcher.
"""
import json
import re
import secrets
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

import httpx


def serve(media):
    token = secrets.token_urlsafe(24)
    urls = {}
    reverse = {}
    lock = threading.Lock()
    touched = [time.monotonic()]
    client = httpx.Client(follow_redirects=True, timeout=30)
    subtitle_urls = set(media.get("subtitles", ()))

    def register(url):
        if urlsplit(url).scheme not in ("http", "https"):
            raise ValueError("Unsupported playlist URL")
        with lock:
            if url not in reverse:
                key = str(len(urls))
                urls[key] = url
                reverse[url] = key
            return f"/{token}/media/{reverse[url]}"

    def playlist(body, base):
        lines = []
        for line in body.splitlines():
            if line.startswith("#"):
                line = re.sub(r'URI="([^"]+)"', lambda m: 'URI="' + register(urljoin(base, m[1])) + '"', line)
            elif line.strip():
                line = register(urljoin(base, line.strip()))
            lines.append(line)
        return "\n".join(lines).encode()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            # A random path capability and loopback binding keep other clients out.
            prefix = f"/{token}/"
            if not self.path.startswith(prefix):
                self.send_error(404)
                return
            touched[0] = time.monotonic()
            route = self.path[len(prefix):]
            status = 200
            extra = {}
            try:
                if route == "alive":
                    data, content_type = b"ok", "text/plain"
                elif route in ("player.html", "hls.min.js"):
                    name = "librewolf-player.html" if route == "player.html" else route
                    data = Path(__file__).with_name(name).read_bytes()
                    content_type = "text/html; charset=utf-8" if route.endswith("html") else "text/javascript"
                elif route in {"ass/subtitles-octopus.js", "ass/subtitles-octopus-worker.js", "ass/subtitles-octopus-worker.wasm", "ass/default.woff2"}:
                    data = (Path(__file__).parent / route).read_bytes()
                    content_type = "application/wasm" if route.endswith("wasm") else "text/javascript"
                    if route.endswith("woff2"):
                        content_type = "font/woff2"
                elif route.startswith("media/") and route[6:] in urls:
                    headers = dict(media.get("headers") or {})
                    if self.headers.get("Range"):
                        headers["Range"] = self.headers["Range"]
                    response = client.get(urls[route[6:]], headers=headers)
                    response.raise_for_status()
                    data = response.content
                    status = response.status_code
                    content_type = response.headers.get("content-type", "application/octet-stream")
                    if urls[route[6:]] in subtitle_urls:
                        content_type = "text/plain; charset=utf-8"
                    elif data.lstrip().startswith(b"#EXTM3U"):
                        data = playlist(response.text, str(response.url))
                        content_type = "application/vnd.apple.mpegurl"
                    else:
                        for key in ("Content-Range", "Accept-Ranges"):
                            if key in response.headers:
                                extra[key] = response.headers[key]
                else:
                    self.send_error(404)
                    return
            except (httpx.HTTPError, ValueError, OSError):
                self.send_error(502, "Media source unavailable")
                return
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            for key, value in extra.items():
                self.send_header(key, value)
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    server.timeout = 1
    base = f"http://127.0.0.1:{server.server_port}"
    result = dict(media)
    result.pop("headers", None)
    result["url"] = base + register(media["url"])
    result["subtitles"] = [base + register(url) for url in media.get("subtitles", ())]
    # Retain names before replacing upstream URLs with opaque local media IDs.
    metadata = {entry["url"]: entry for entry in media.get("subtitle_tracks", ())}
    result["subtitle_tracks"] = [
        dict(metadata.get(url) or {
            "label": unquote(urlsplit(url).path.rsplit("/", 1)[-1]),
        }, url=base + register(url))
        for url in media.get("subtitles", ())
    ]
    result["heartbeat"] = base + f"/{token}/alive"
    print(json.dumps({"page": base + f"/{token}/player.html", "media": result}), flush=True)
    try:
        while time.monotonic() - touched[0] < 120:
            server.handle_request()
    finally:
        server.server_close()
        client.close()


if __name__ == "__main__":
    serve(json.loads(sys.stdin.readline()))
