"""Finding the sources of a Miruro episode, on a recorded page (addresses replaced) and a session made up here."""
import threading
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from animdl.core.codebase.providers import miruro

PAGE = (Path(__file__).parent / "recorded" / "miruro-watch.html").read_text("utf-8")
MASTER = "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1,RESOLUTION=1920x1080\nindex.m3u8\n"


class Session:
    """Answers like httpx.Client.get. `ways`: start of a host name -> seconds to wait, or an exception to raise."""

    def __init__(self, ways=None, page=PAGE):
        self.ways, self.page, self.asked, self.lock = ways or {}, page, [], threading.Lock()
        self.busy, self.most, self.busy_hosts, self.shared_host = 0, 0, set(), False

    @contextmanager
    def stream(self, method, url, **kw):
        yield self.get(url, **kw)

    def get(self, url, params=None, headers=None, timeout=None):
        request = httpx.Request("GET", url)
        host = urlsplit(url).netloc
        if "/watch/" in url:
            self.asked.append(("page", params["ep"]))
            return httpx.Response(200, text=self.page, request=request)
        with self.lock:
            self.asked.append(("source", host))
            self.busy += 1
            self.most = max(self.most, self.busy)
            self.shared_host |= host in self.busy_hosts
            self.busy_hosts.add(host)
        try:
            way = next((w for start, w in self.ways.items() if host.startswith(start)), 0)
            if isinstance(way, Exception):
                raise way
            time.sleep(way)
            return httpx.Response(200, text=MASTER, request=request)
        finally:
            with self.lock:
                self.busy -= 1
                self.busy_hosts.discard(host)

    def sources(self):
        return [host for kind, host in self.asked if kind == "source"]


class Sources(unittest.TestCase):
    def find(self, session, episode=3, **kw):
        return list(miruro.find_sources(session, "recorded-show", episode, **kw))

    def test_the_first_good_one_does_not_wait_for_the_dead_ones(self):
        session = Session({"icarus": 1.5, "cloudflare": 1.5, "vault": 1.5, "vidplay": 1.5, "vid.": 1.5})
        began = time.time()
        found = miruro.find_sources(session, "recorded-show", 3)
        first = next(found)
        self.assertLess(time.time() - began, 0.8)
        self.assertEqual(first["name"], "ssub/bee/vidstream")
        found.close()

    def test_all_dead_sources_cost_a_few_waits_not_one_each(self):
        gone = httpx.ConnectTimeout("no answer")

        class Slow(Session):
            def get(self, url, **kw):
                if "/watch/" not in url:
                    time.sleep(0.2)
                return super().get(url, **kw)
        session = Slow({"": gone})
        began = time.time()
        self.assertEqual(self.find(session), [])
        self.assertLess(time.time() - began, 1.2)   # twelve of them, one after another: 2.4 s
        self.assertEqual(len(session.sources()), 12)

    def test_checks_are_polite(self):
        session = Session({"": 0.05})
        self.find(session)
        self.assertLessEqual(session.most, miruro.AT_ONCE)
        self.assertGreater(session.most, 1)
        self.assertFalse(session.shared_host, "two requests at one host at the same time")
        self.assertEqual(session.asked[0], ("page", 3))                      # the episode's own page, once
        self.assertEqual([a for a in session.asked if a[0] == "page"], [("page", 3)])

    def test_no_more_are_asked_than_wanted(self):
        session = Session()
        found = self.find(session, most=6)
        self.assertEqual(len(found), 6)
        self.assertLess(len(session.sources()), 12)

    def test_names_stay_the_same_on_every_episode(self):
        names = {s["name"] for s in self.find(Session())}
        self.assertEqual(names, {
            "ssub/sun/icarus", "ssub/sun/cloudflare", "ssub/sun/vault-6-direct", "ssub/sun/vault-7-direct", "ssub/bee/vidstream",
            "ssub/bee/hd", "ssub/bee/vidplay", "ssub/hop/vid",
            "sub/sun/icarus", "sub/sun/cloudflare", "sub/sun/vault-6-direct", "sub/sun/vault-7-direct"})
        other = PAGE.replace("cf01a14a6b812376ecb5df5dae4b4c868c", "cf01a14a6b812971c1a9197cd89047e7b1").replace("icarus-3-1", "icarus-3-4")
        self.assertEqual({s["name"] for s in self.find(Session(page=other))}, names)

    def test_two_servers_of_one_name_get_two_names(self):
        page = PAGE.replace('{server:"HD-2"', '{server:"Vidstream-2"')
        names = [s["name"] for s in self.find(Session(page=page))]
        self.assertEqual(len(set(names)), len(names))
        self.assertIn("ssub/bee/vidstream", names)
        self.assertIn("ssub/bee/vidstream 2", names)

    def test_the_wished_source_is_asked_first(self):
        session = Session({"": 0.05})
        first = next(miruro.find_sources(session, "recorded-show", 3, prefer="ssub/bee/vidplay"))
        self.assertEqual(session.sources()[0], "vidplay.cdn.example")
        self.assertIn("name", first)

    def test_different_providers_are_tried_side_by_side(self):
        session = Session({"": 0.05})
        self.find(session)
        self.assertEqual({h.split(".")[0] for h in session.sources()[:3]}, {"icarus-3-1", "vidstream-1", "vid"})

    def test_dub_is_asked_for_by_name_not_by_a_module_setting(self):
        found = self.find(Session(), kind="dub")
        self.assertTrue(found)
        self.assertTrue(all(s["name"].startswith("dub/") for s in found))
        self.assertEqual(miruro.SUPERANIME_TYPE_OF, "sub")

    def test_a_subtitle_list_kept_in_a_variable_is_found(self):
        by_name = {s["name"]: s for s in self.find(Session())}
        labels = [t["label"] for t in by_name["ssub/bee/vidstream"]["subtitle_tracks"]]
        self.assertEqual(labels, ["Arabic", "English", "French", "Arabic (2)", "English (2)", "French (2)"])
        self.assertEqual(by_name["ssub/bee/vidstream"]["subtitle"][1], "https://files.example/1.vtt")
        self.assertEqual(by_name["sub/sun/icarus"]["subtitle"], [])          # burned in

    def test_another_episodes_page_is_not_played(self):
        # Past the last episode the site answers with the page of the last one.
        self.assertEqual(self.find(Session(), episode=999), [])

    def test_the_master_playlist_comes_along(self):
        found = self.find(Session(), most=1)[0]
        self.assertEqual((found["master"], found["quality"]), (MASTER, 1080))

    def test_stopping_early_leaves_nothing_running(self):
        session = Session({"": 0.05})
        found = miruro.find_sources(session, "recorded-show", 3)
        next(found)
        found.close()
        time.sleep(0.2)
        asked = len(session.asked)
        time.sleep(0.2)
        self.assertEqual((len(session.asked), session.busy), (asked, 0))


class CommandLine(unittest.TestCase):
    """What animdl's own commands use: extract(), in the page's order."""

    def test_extract_keeps_the_pages_order(self):
        saved, miruro.SUPERANIME_RETURN_ALL = miruro.SUPERANIME_RETURN_ALL, True
        try:
            found = miruro.extract(Session({"icarus": 0.2}), "recorded-show", 3, PAGE)
        finally:
            miruro.SUPERANIME_RETURN_ALL = saved
        self.assertEqual([s["name"] for s in found][:3], ["ssub/sun/icarus", "ssub/sun/cloudflare", "ssub/sun/vault-6-direct"])
        self.assertEqual(len(found), 12)

    def test_extract_gives_one_unless_all_are_wanted(self):
        self.assertEqual(len(miruro.extract(Session(), "recorded-show", 3, PAGE)), 1)


if __name__ == "__main__":
    unittest.main()
