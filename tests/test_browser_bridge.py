import json
import subprocess
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urljoin

import httpx


class BrowserBridgeTest(unittest.TestCase):
    def test_nested_playlists_headers_ranges_subtitles_and_private_routes(self):
        requests = []

        class Upstream(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                requests.append((self.path, self.headers.get('Referer'), self.headers.get('Range')))
                status = 200
                if self.path == '/master':
                    data = b'#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1000\nvariant/list.m3u8\n'
                elif self.path == '/variant/list.m3u8':
                    data = b'#EXTM3U\n#EXT-X-KEY:METHOD=AES-128,URI="../key"\n#EXTINF:2,\nsegment.jpg\n'
                elif self.path == '/key':
                    data = b'0123456789012345'
                elif self.path == '/subtitle':
                    data = b'WEBVTT\n\n00:00.000 --> 00:01.000\nHello\n'
                elif self.path == '/subtitle.ass':
                    data = (b'[Script Info]\nScriptType: v4.00+\n'
                            b'[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n'
                            b'Dialogue: 0,0:00:00.00,0:00:03.00,Default,,0,0,0,,Caption test\n')
                else:
                    data = b'segment bytes'
                    if self.headers.get('Range'):
                        data = data[:4]
                        status = 206
                self.send_response(status)
                self.send_header('Content-Length', str(len(data)))
                if status == 206:
                    self.send_header('Content-Range', 'bytes 0-3/13')
                self.end_headers()
                self.wfile.write(data)

        upstream = ThreadingHTTPServer(('127.0.0.1', 0), Upstream)
        threading.Thread(target=upstream.serve_forever, daemon=True).start()
        origin = f'http://127.0.0.1:{upstream.server_port}'
        script = Path(__file__).resolve().parents[1] / 'animdl/core/cli/helpers/players/browser_bridge.py'
        child = subprocess.Popen([sys.executable, str(script)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        try:
            child.stdin.write(json.dumps({'url': origin + '/master', 'headers': {'Referer': 'https://provider.example/'},
                                         'subtitles': [origin + '/subtitle', origin + '/subtitle.ass'],
                                         'subtitle_tracks': [{'url': origin + '/subtitle.ass', 'label': 'English Full', 'language': 'en'}]}) + '\n')
            child.stdin.close()
            ready = json.loads(child.stdout.readline())
            with httpx.Client() as client:
                page = client.get(ready['page'])
                self.assertEqual(page.status_code, 200)
                self.assertIn('hls.min.js', page.text)
                self.assertEqual(client.get(urljoin(ready['page'], 'hls.min.js')).status_code, 200)
                renderer = client.get(urljoin(ready['page'], 'ass/subtitles-octopus.js'))
                self.assertEqual(renderer.status_code, 200)
                self.assertIn('SubtitlesOctopus', renderer.text)
                self.assertEqual(client.get(urljoin(ready['page'], '/media/0')).status_code, 404)
                master = client.get(ready['media']['url'])
                variant = client.get(urljoin(ready['page'], master.text.splitlines()[-1]))
                self.assertNotIn(origin, variant.text)
                key = variant.text.split('URI="')[1].split('"')[0]
                self.assertEqual(client.get(urljoin(ready['page'], key)).content, b'0123456789012345')
                segment = urljoin(ready['page'], variant.text.splitlines()[-1])
                response = client.get(segment, headers={'Range': 'bytes=0-3'})
                self.assertEqual(response.status_code, 206)
                self.assertEqual(response.headers['Content-Range'], 'bytes 0-3/13')
                self.assertEqual(response.content, b'segm')
                self.assertIn('Hello', client.get(ready['media']['subtitles'][0]).text)
                self.assertEqual(ready['media']['subtitle_tracks'][1]['label'], 'English Full')
                self.assertEqual(ready['media']['subtitle_tracks'][1]['language'], 'en')
                self.assertEqual(ready['media']['subtitle_tracks'][1]['url'], ready['media']['subtitles'][1])
                ass = client.get(ready['media']['subtitles'][1])
                self.assertEqual(ass.status_code, 200)
                self.assertTrue(ass.text.startswith('[Script Info]'))
                self.assertIn('Caption test', ass.text)
            self.assertTrue(all(ref == 'https://provider.example/' for _, ref, _ in requests))
            self.assertIn(('/variant/segment.jpg', 'https://provider.example/', 'bytes=0-3'), requests)
        finally:
            child.terminate()
            child.wait(timeout=5)
            child.stdout.close()
            upstream.shutdown()
            upstream.server_close()


if __name__ == '__main__':
    unittest.main()
