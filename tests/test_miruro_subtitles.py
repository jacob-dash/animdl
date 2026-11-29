import unittest
from animdl.core.codebase.providers import miruro


class MiruroSubtitleTest(unittest.TestCase):
    def test_preserves_language_labels_and_legacy_urls(self):
        content = ('{track:"sub",providers:[{provider:"example",'
                   'servers:[{server:"one",headers:null,streams:[{url:"https://example.org/video.mp4",format:"mp4",quality:"1080"}]}],'
                   'subtitles:[{language:"en",label:"English (Full)",file:"https://example.org/en.ass"},'
                   '{label:"French",file:"https://example.org/fr.vtt",language:"fr"},'
                   '{language:"en",label:"Bad",file:"file:///local"}]}]}')
        result = miruro.extract(None, 'test', 1, content)[0]
        self.assertEqual(result['subtitle'], ['https://example.org/en.ass', 'https://example.org/fr.vtt'])
        self.assertEqual(result['subtitle_tracks'], [
            {'url': 'https://example.org/en.ass', 'label': 'English (Full)', 'language': 'en'},
            {'url': 'https://example.org/fr.vtt', 'label': 'French', 'language': 'fr'},
        ])


if __name__ == '__main__':
    unittest.main()
