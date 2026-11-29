import json
import re
from functools import partial
from urllib.parse import urlsplit

import httpx
from lxml import html

from ....config import MIRURO, SUPERANIME_RETURN_ALL, SUPERANIME_TYPE_OF
from ...helpers import construct_site_based_regex

BASE_URL = MIRURO.rstrip("/")
REGEX = construct_site_based_regex(
    MIRURO, extra_regex=r"/watch/([A-Za-z0-9_-]+)(?=[/?#]|$)"
)
PAGE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
}

# Miruro embeds its search, episode and player data as SvelteKit JS literals.
JS_STRING = r'"(?:[^"\\]|\\.)*"'
SEARCH_ITEM = re.compile(
    r'\{id:"(?P<id>[\w-]+)",external_ids:\{[^{}]*\},title:\{(?P<title>[^{}]*)\}'
)
FIELD = re.compile(rf"(\w+):({JS_STRING})")
EPISODE_NUMBER = re.compile(r"(?:[,{]number:|\.number=)(\d+(?:\.\d+)?)\b")
TRACK = re.compile(r'\{track:"(\w+)",providers:\[')
PROVIDER = re.compile(r'\{provider:"[^"]+",')
SERVER = re.compile(
    r'\{server:"[^"]+",headers:(\{[^{}]*\}|null),'
    r'(?:embed:null,)?streams:\[([^\]]*)\]'
)
STREAM = re.compile(
    rf'\{{url:({JS_STRING}),format:"(hls|mp4)",quality:({JS_STRING}|null)'
)
SUBTITLE_LIST = re.compile(r"subtitles:\[([^\]]*)\]")
SUBTITLE = re.compile(r"\{([^{}]*)\}")


def string_fields(literal):
    return {key: json.loads(value) for key, value in FIELD.findall(literal)}


def watch_url(show_id):
    return f"{BASE_URL}/watch/{show_id}/x"


def watch_page(session, show_id, episode=1):
    response = session.get(
        watch_url(show_id), params={"ep": episode}, headers=PAGE_HEADERS
    )
    response.raise_for_status()
    return response.text


def search_miruro(session, query):
    response = session.get(
        BASE_URL + "/search", params={"q": query}, headers=PAGE_HEADERS
    )
    response.raise_for_status()
    # entityItems contains a second copy of some results.
    items = response.text.partition("items:[")[2].split("],entityItems:", 1)[0]
    for result in SEARCH_ITEM.finditer(items):
        titles = string_fields(result["title"])
        title = titles.get("english") or titles.get("romaji") or titles.get("native")
        if title:
            yield {"anime_url": watch_url(result["id"]), "name": title}


def is_http_url(url):
    parsed = urlsplit(url)
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def iter_sources(content):
    tracks = TRACK.split(content)
    by_type = list(zip(tracks[1::2], tracks[2::2]))
    wanted = ("dub",) if SUPERANIME_TYPE_OF == "dub" else ("ssub", "sub")
    for kind in wanted:
        for track, data in by_type:
            if track != kind:
                continue
            for provider in PROVIDER.split(data)[1:]:
                subtitle_list = SUBTITLE_LIST.search(provider)
                subtitles = []
                if subtitle_list:
                    for literal in SUBTITLE.findall(subtitle_list[1]):
                        entry = string_fields(literal)
                        if is_http_url(entry.get("file", "")):
                            subtitles.append({
                                "url": entry["file"],
                                "label": entry.get("label", ""),
                                "language": {"ch": "zh", "ge": "de", "in": "id", "ma": "ms", "po": "pt", "sp": "es"}.get(
                                    entry.get("language", ""), entry.get("language", "")),
                            })
                for headers, streams in SERVER.findall(provider):
                    for url, form, quality in STREAM.findall(streams):
                        url = json.loads(url)
                        if is_http_url(url):
                            yield (
                                url, form, json.loads(quality),
                                string_fields(headers), subtitles,
                            )


def extract(session, show_id, episode, first_page):
    content = first_page if episode == 1 else watch_page(session, show_id, episode)
    results = []
    seen = set()
    for url, form, quality, headers, subtitles in iter_sources(content):
        if url in seen:
            continue
        seen.add(url)
        if form == "hls":
            try:
                response = session.get(url, headers=headers, timeout=10)
                response.raise_for_status()
            except httpx.HTTPError:
                continue
            if not response.text.lstrip().startswith("#EXTM3U"):
                continue
            # Keep the master URL so the player can select audio and video together.
            if quality is None:
                heights = re.findall(r"RESOLUTION=\d+x(\d+)", response.text)
                quality = max(map(int, heights), default=None)

        results.append(
            {
                "stream_url": url,
                "quality": quality,
                "headers": headers,
                "subtitle": [entry["url"] for entry in subtitles],
                "subtitle_tracks": subtitles,
            }
        )
        if form == "hls":
            # These CDNs also serve media segments under image extensions.
            results[-1]["hls_segment_extensions"] = "m3u8,ts,m4s,mp4,aac,jpg,jpeg,image"
        if not SUPERANIME_RETURN_ALL:
            break
    return results


def fetcher(session, url, check, match):
    show_id = match.group(1)
    content = watch_page(session, show_id)
    episodes = {
        float(number) if "." in number else int(number)
        for number in EPISODE_NUMBER.findall(content)
    }
    for episode in sorted(episodes):
        if check(episode):
            yield partial(extract, session, show_id, episode, content), episode


def metadata_fetcher(session, url, match):
    document = html.fromstring(watch_page(session, match.group(1)))
    title = document.xpath("string(//title)").strip()
    if title.startswith("Watch ") and title.endswith(" - Miruro"):
        return {"titles": [title[len("Watch ") : -len(" - Miruro")]]}
    return {"titles": [title or match.group(1)]}
