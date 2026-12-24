import json
import re
import time
from collections import deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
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
PROVIDER = re.compile(r'\{provider:"([^"]+)",')
EPISODE_SHOWN = re.compile(r"episodeNumber:(\d+(?:\.\d+)?),tracks:")
SERVER = re.compile(
    r'\{server:"([^"]+)",headers:(\{[^{}]*\}|null),'
    r'(?:embed:null,)?streams:\[([^\]]*)\]'
)
STREAM = re.compile(
    rf'\{{url:({JS_STRING}),format:"(hls|mp4)",quality:({JS_STRING}|null)'
)
SUBTITLE_LIST = re.compile(r"subtitles:(?:\[([^\]]*)\]|(\w+))")
SUBTITLE = re.compile(r"\{([^{}]*)\}")
# A server's name with the parts that differ per episode or track: "cf01...6c-cloudflare-3", "icarus-3-1".
SERVER_NAME = re.compile(r"^(?:[0-9a-f]{16,}-)?(.*?)(?:-\d+)*$")

AT_ONCE = 4         # sources asked at the same time, never two at one host
SLOW = 2.5          # one that has not answered for this long no longer counts, so the next can start
MOST_WAITING = 8    # but no more than this many are ever open
CHECK_TIMEOUT = 10
PLAYLIST_LIMIT = 4 * 1024 * 1024  # bytes; one that long is not a playlist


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


def subtitle_entries(provider, content):
    """The provider's subtitles. A list that several providers share is not written out: `subtitles:c` refers to
    a variable filled earlier in the same script (`c[0]={...};c[1]={...}`)."""
    found = SUBTITLE_LIST.search(provider)
    if not found:
        return []
    literal = found[1]
    if literal is None:
        literal = "".join(re.findall(rf"\b{found[2]}\[\d+\]=(\{{[^{{}}]*\}})", content))
    subtitles = []
    for fields in SUBTITLE.findall(literal):
        entry = string_fields(fields)
        if is_http_url(entry.get("file", "")):
            subtitles.append({
                "url": entry["file"],
                "label": entry.get("label", ""),
                "language": {"ch": "zh", "ge": "de", "in": "id", "ma": "ms", "po": "pt", "sp": "es"}.get(
                    entry.get("language", ""), entry.get("language", "")),
            })
    return subtitles


def iter_sources(content, kind=None):
    """Every source the page lists for sub or dub (default: the configured one), in the page's order."""
    tracks = TRACK.split(content)
    by_type = list(zip(tracks[1::2], tracks[2::2]))
    # "ssub" comes with subtitle files, "sub" has them burned in.
    wanted = ("dub",) if (kind or SUPERANIME_TYPE_OF) == "dub" else ("ssub", "sub")
    names, urls = {}, set()
    for kind in wanted:
        for track, data in by_type:
            if track != kind:
                continue
            parts = PROVIDER.split(data)
            for provider, body in zip(parts[1::2], parts[2::2]):
                subtitles = subtitle_entries(body, content)
                for server, headers, streams in SERVER.findall(body):
                    for url, form, quality in STREAM.findall(streams):
                        url = json.loads(url)
                        if not is_http_url(url) or url in urls:
                            continue
                        urls.add(url)
                        name = f"{track}/{provider}/{SERVER_NAME.match(server)[1] or server}".lower()
                        names[name] = names.get(name, 0) + 1
                        yield {
                            "name": name if names[name] == 1 else f"{name} {names[name]}",
                            "provider": provider,
                            "track": track,
                            "url": url,
                            "form": form,
                            "quality": json.loads(quality),
                            "headers": string_fields(headers),
                            "subtitles": subtitles,
                        }


def playlist(session, source):
    """(a source's playlist, its address in the end), or None when it does not answer with one, soon and of a sane size."""
    began, body = time.monotonic(), bytearray()
    try:
        with session.stream("GET", source["url"], headers=source["headers"], timeout=CHECK_TIMEOUT) as response:
            response.raise_for_status()
            for chunk in response.iter_bytes():
                body += chunk
                if len(body) > PLAYLIST_LIMIT or time.monotonic() - began > 2 * CHECK_TIMEOUT:
                    return None
    except (httpx.HTTPError, httpx.InvalidURL, ValueError):
        return None
    text = body.decode("utf-8", "replace")
    return (text, str(response.url)) if text.lstrip("\ufeff \r\n\t").startswith("#EXTM3U") else None


def check_source(session, source):
    """The stream for a source that answers with a playlist, else None."""
    quality, master, base = source["quality"], None, None
    if source["form"] == "hls":
        answer = playlist(session, source)
        if answer is None:
            return None
        master, base = answer
        # Keep the master URL so the player can select audio and video together.
        if quality is None:
            heights = re.findall(r"RESOLUTION=\d+x(\d+)", master)
            quality = max(map(int, heights), default=None)
    _, provider, server = source["name"].split("/", 2)
    stream = {
        "stream_url": source["url"],
        "name": source["name"],
        "title": f"{provider} {server}" + (" (burned-in subtitles)" if source["track"] == "sub" else ""),
        "quality": quality,
        "headers": source["headers"],
        "subtitle": [entry["url"] for entry in source["subtitles"]],
        "subtitle_tracks": source["subtitles"],
    }
    if master is not None:
        # These CDNs also serve media segments under image extensions.
        stream["hls_segment_extensions"] = "m3u8,ts,m4s,mp4,aac,jpg,jpeg,image"
        # The playlist itself (and the address it came from in the end): a player can start without asking again.
        stream["master"], stream["master_url"] = master, base
    return stream


def check_sources(session, sources, most=None):
    """(position in `sources`, stream) of each source that works, as they answer. A few are asked at a time,
    never two at the same host; a source that hangs holds up nobody. Stops asking at `most` good ones."""
    waiting, asked, found = deque(enumerate(sources)), {}, 0
    pool = ThreadPoolExecutor(max_workers=MOST_WAITING, thread_name_prefix="miruro")
    try:
        while waiting or asked:
            now = time.monotonic()
            while waiting and len(asked) < MOST_WAITING and (
                sum(now - since < SLOW for _, _, since in asked.values()) < AT_ONCE
            ):
                hosts = {host for _, host, _ in asked.values()}
                free = next((item for item in waiting if urlsplit(item[1]["url"]).netloc not in hosts), None)
                if free is None:
                    break
                waiting.remove(free)
                position, source = free
                job = pool.submit(check_source, session, source)
                asked[job] = position, urlsplit(source["url"]).netloc, now
            done, _ = wait(asked, timeout=SLOW if waiting else None, return_when=FIRST_COMPLETED)
            for job in sorted(done, key=lambda job: asked[job][0]):
                position = asked.pop(job)[0]
                stream = job.result()
                if stream is not None:
                    yield position, stream
                    found += 1
                    if most is not None and found >= most:
                        return
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def side_by_side(sources, prefer=None):
    """The order to ask in: the wished source, then one of each provider in turn (two servers of one provider often
    fail together), those with subtitle files before those with burned-in ones."""
    turns, ranked = {}, []
    for source in sources:
        turn = turns[source["track"], source["provider"]] = turns.get((source["track"], source["provider"]), -1) + 1
        ranked.append((source["name"] != prefer, source["track"] == "sub", turn, source))
    return [source for *_, source in sorted(ranked, key=lambda rank: rank[:3])]


def find_sources(session, show_id, episode, kind="sub", prefer=None, most=None):
    """The episode's working sources as they are found, best guess first: for a player that wants to start with the
    first good one. One request for the page, then a few at a time for the playlists. `kind` is "sub" or "dub",
    `prefer` a stream's "name" from an earlier episode."""
    content = watch_page(session, show_id, episode)
    shown = EPISODE_SHOWN.search(content)
    if shown and float(shown[1]) != float(episode):
        return   # asked for an episode it does not have, the site shows another one
    sources = side_by_side(iter_sources(content, kind), prefer)
    for position, stream in check_sources(session, sources, most):
        yield {**stream, "rank": position}


def extract(session, show_id, episode, first_page):
    content = first_page if episode == 1 else watch_page(session, show_id, episode)
    sources = list(iter_sources(content))
    if SUPERANIME_RETURN_ALL:
        return [stream for _, stream in sorted(check_sources(session, sources), key=lambda found: found[0])]
    for source in sources:
        stream = check_source(session, source)
        if stream is not None:
            return [stream]
    return []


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
