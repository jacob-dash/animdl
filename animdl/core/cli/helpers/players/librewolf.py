import json
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote, urlsplit

import click

from .base_player import BasePlayer


class LibreWolfPlayer(BasePlayer):
    wait_for_next = True
    opts_spec = {}
    optimisation_args = ()

    def play(self, stream_url, *, headers=None, audio_tracks=(), subtitles=(), title=None, **kwargs):
        url = urlsplit(stream_url)
        if url.scheme not in {"http", "https"} or not url.hostname:
            raise click.ClickException("LibreWolf needs an HTTP or HTTPS media URL.")
        if audio_tracks:
            raise click.ClickException(
                "LibreWolf cannot play this source's separate audio tracks."
            )
        payload = {"url": stream_url, "subtitles": subtitles or (), "title": title or "AnimDL",
                   "subtitle_tracks": kwargs.get("subtitle_tracks") or ()}
        # Not "librewolf.html": the Fill Browser Video add-on matches that path,
        # and its window fill fights with the page's own.
        page = Path(__file__).with_name("librewolf-player.html").resolve().as_uri()
        if headers or subtitles or kwargs.get("hls_segment_extensions") or url.path.lower().endswith(".m3u8"):
            payload["headers"] = headers or {}
            payload["hls"] = bool(kwargs.get("hls_segment_extensions") or url.path.lower().endswith(".m3u8"))
            bridge = subprocess.Popen(
                [sys.executable, str(Path(__file__).with_name("browser_bridge.py"))],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, encoding="utf-8",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            try:
                bridge.stdin.write(json.dumps(payload) + "\n")
                bridge.stdin.close()
                ready = json.loads(bridge.stdout.readline())
                page, payload = ready["page"], ready["media"]
            except (OSError, ValueError, KeyError):
                bridge.terminate()
                raise click.ClickException("Could not start the LibreWolf media relay.")
            finally:
                bridge.stdout.close()
        media = json.dumps(payload, separators=(",", ":"))
        self.spawn([self.executable, *self.args, "--new-tab", f"{page}#{quote(media, safe='')}"])
