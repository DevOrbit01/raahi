from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import gui
from media_utils import extract_video_urls, safe_listing_folder
from scrapers.baanknet_ibc import _map_auction
from scrapers.baanknet_property import _map_property
from video_download import save_video
from scraper_runner import get_excel_headers


MP4 = b'\x00\x00\x00\x18ftypisom' + b'\x00' * 8
WEBM = b'\x1a\x45\xdf\xa3' + b'\x00' * 8


class VideoExtractionTests(unittest.TestCase):
    def test_supported_fields_formats_dedupe_and_reject_unsafe_schemes(self):
        source = {
            'videos': [
                'https://cdn.test/a.mp4',
                {'url': 'https://cdn.test/b.webm'},
                {'fileUrl': 'http://cdn.test/c'},
                {'url': 'javascript:alert(1)'},
                {'fileUrl': 'data:video/mp4;base64,abc'},
                'https://cdn.test/a.mp4',
            ],
            'videoUrls': 'https://cdn.test/d.mp4, javascript:bad, https://cdn.test/b.webm',
            'videoUrl': 'http://cdn.test/e',
            'media': [
                {'filetype': 2, 'url': 'https://cdn.test/f'},
                {'filetype': '2', 'fileUrl': 'https://cdn.test/g'},
                {'filetype': 1, 'url': 'https://cdn.test/not-video'},
                {'url': 'https://cdn.test/h.webm'},
            ],
        }
        self.assertEqual(extract_video_urls(source), ','.join([
            'https://cdn.test/a.mp4', 'https://cdn.test/b.webm', 'http://cdn.test/c',
            'https://cdn.test/d.mp4', 'http://cdn.test/e', 'https://cdn.test/f',
            'https://cdn.test/g', 'https://cdn.test/h.webm',
        ]))

    def test_real_mapper_outputs_video_urls(self):
        property_item = {'_source': {'propertyDetailId': 'P-1', 'propertyHeading': 'Factory', 'videoUrls': ['https://cdn.test/property.mp4']}}
        auction_item = {'_source': {'auctionId': 'A-1', 'auctionBrief': 'IBC asset', 'videoUrls': 'https://ibc.test/auction.mp4'}}
        self.assertEqual(_map_property(property_item, 'State', 'baanknet_property')['videoUrls'], 'https://cdn.test/property.mp4')
        self.assertEqual(_map_auction(auction_item, 'State')['videoUrls'], 'https://ibc.test/auction.mp4')


class VideoDownloadTests(unittest.TestCase):
    def _response(self, data, headers=None, status=200):
        return SimpleNamespace(status_code=status, headers=headers or {
            'Content-Type': 'video/mp4', 'Content-Length': str(len(data)),
        }, iter_content=lambda chunk_size: iter([data]), close=Mock())

    def test_streams_valid_mp4_and_atomically_saves(self):
        with TemporaryDirectory() as folder:
            dest = Path(folder) / 'clip.mp4'
            with patch('video_download.requests.get', return_value=self._response(MP4)) as request:
                result = save_video('https://cdn.test/clip.mp4', dest)
            self.assertEqual(dest.read_bytes(), MP4)
            self.assertEqual(result['bytes'], len(MP4))
            self.assertEqual(result['content_type'], 'video/mp4')
            self.assertTrue(request.call_args.kwargs.get('stream'))
            self.assertFalse(list(Path(folder).glob('*.part')))

    def test_streams_valid_webm(self):
        with TemporaryDirectory() as folder:
            dest = Path(folder) / 'clip.webm'
            with patch('video_download.requests.get', return_value=self._response(WEBM, {'Content-Type': 'video/webm', 'Content-Length': str(len(WEBM))})):
                save_video('https://cdn.test/clip.webm', dest)
            self.assertEqual(dest.read_bytes(), WEBM)

    def test_rejects_html_empty_bad_signature_and_truncated_without_replacing_good_file(self):
        invalid = [
            (b'<html>no</html>', {'Content-Type': 'text/html', 'Content-Length': '15'}),
            (b'', {'Content-Type': 'video/mp4', 'Content-Length': '0'}),
            (b'not a video', {'Content-Type': 'video/mp4', 'Content-Length': '11'}),
            (MP4, {'Content-Type': 'video/mp4', 'Content-Length': str(len(MP4) + 5)}),
        ]
        for body, headers in invalid:
            with self.subTest(body=body), TemporaryDirectory() as folder:
                dest = Path(folder) / 'clip.mp4'
                dest.write_bytes(b'previous-good-video')
                with patch('video_download.requests.get', return_value=self._response(body, headers)):
                    with self.assertRaises(RuntimeError):
                        save_video('https://cdn.test/clip.mp4', dest, max_attempts=1)
                self.assertEqual(dest.read_bytes(), b'previous-good-video')
                self.assertFalse(list(Path(folder).glob('*.part')))

    def test_retries_transient_failure_then_succeeds_and_cleans_partial(self):
        with TemporaryDirectory() as folder:
            dest = Path(folder) / 'clip.mp4'
            unavailable = self._response(b'', {'Content-Type': 'video/mp4', 'Content-Length': '0'}, status=503)
            good = self._response(MP4)
            with patch('video_download.requests.get', side_effect=[unavailable, good]) as request, patch('video_download.time.sleep'):
                save_video('https://cdn.test/clip.mp4', dest, max_attempts=2)
            self.assertGreaterEqual(request.call_count, 2)
            self.assertEqual(dest.read_bytes(), MP4)
            self.assertFalse(list(Path(folder).glob('*.part')))


    def test_rejects_forbidden_html_403_and_hls_and_cleans_interrupted_stream(self):
        for status, content_type in [(403, 'text/html'), (200, 'text/html')]:
            with self.subTest(status=status), TemporaryDirectory() as folder:
                dest = Path(folder) / 'clip.mp4'
                response = self._response(b'<html>blocked</html>', {'Content-Type': content_type}, status=status)
                with patch('video_download.requests.get', return_value=response):
                    with self.assertRaises(RuntimeError):
                        save_video('https://cdn.test/clip.mp4', dest, max_attempts=1)
                self.assertFalse(dest.exists())
                self.assertFalse(list(Path(folder).glob('*.part')))
        with TemporaryDirectory() as folder:
            with self.assertRaises(ValueError):
                save_video('https://cdn.test/stream.m3u8', Path(folder) / 'stream.mp4')
        with TemporaryDirectory() as folder:
            dest = Path(folder) / 'clip.mp4'
            dest.write_bytes(b'old-good-file')
            def broken_stream(chunk_size):
                yield MP4[:8]
                raise __import__('requests').ConnectionError('connection dropped')
            response = SimpleNamespace(status_code=200, headers={'Content-Type': 'video/mp4', 'Content-Length': '999'}, iter_content=broken_stream, close=Mock())
            with patch('video_download.requests.get', return_value=response), patch('video_download.time.sleep'):
                with self.assertRaises(RuntimeError):
                    save_video('https://cdn.test/clip.mp4', dest, max_attempts=1)
            self.assertEqual(dest.read_bytes(), b'old-good-file')
            self.assertFalse(list(Path(folder).glob('*.part')))


class VideoGuiTests(unittest.TestCase):
    def _video_saver(self, payloads):
        def save(url, destination, **kwargs):
            data = WEBM if url.endswith('.webm') else MP4
            behavior = payloads.pop(0)
            if isinstance(behavior, Exception):
                raise behavior
            Path(destination).parent.mkdir(parents=True, exist_ok=True)
            Path(destination).write_bytes(data)
            return {'bytes': len(data), 'content_type': 'video/webm' if url.endswith('.webm') else 'video/mp4'}
        return save

    def _app(self):
        return SimpleNamespace(
            root=SimpleNamespace(after=lambda delay, action: action()), update_status=Mock(), log=Mock(),
            open_file_btn=Mock(), download_selected_btn=Mock(), start_btn=Mock(), eauctions_access_btn=Mock(),
        )

    def test_gui_downloads_video_and_marks_success(self):
        item = {'listingId': '123', 'videoUrls': 'https://cdn.test/a.mp4,https://cdn.test/b.webm'}
        app = self._app()
        with TemporaryDirectory() as folder, patch.object(gui, 'save_items_to_excel', return_value='results.xlsx'), patch.object(gui, 'mark_items_seen') as seen, patch.object(gui.messagebox, 'showinfo'), patch.object(gui.messagebox, 'showwarning') as warning, patch.object(gui.messagebox, 'showerror') as error, patch.object(gui, 'save_video', side_effect=self._video_saver([True, True])) as saver:
            gui.ScraperGUI.run_download_thread(app, [item], folder, True)
            self.assertEqual(saver.call_count, 2)
            self.assertTrue((Path(folder) / 'videos' / safe_listing_folder('123') / 'video_1.mp4').exists())
            self.assertTrue((Path(folder) / 'videos' / safe_listing_folder('123') / 'video_2.webm').exists())
            seen.assert_called_with([item])

    def test_gui_failure_is_retryable_and_unchecked_skips_videos_but_marks_seen(self):
        item = {'listingId': '123', 'videoUrls': 'https://cdn.test/a.mp4'}
        app = self._app()
        with TemporaryDirectory() as folder, patch.object(gui, 'save_items_to_excel', return_value='results.xlsx'), patch.object(gui, 'mark_items_seen') as seen, patch.object(gui.messagebox, 'showwarning') as warning, patch.object(gui.messagebox, 'showinfo'), patch.object(gui, 'save_video', side_effect=self._video_saver([RuntimeError('transient'), True])) as saver:
            gui.ScraperGUI.run_download_thread(app, [item], folder, True)
            seen.assert_called_with([])
            warning.assert_called_once()
            gui.ScraperGUI.run_download_thread(app, [item], folder, True)
            seen.assert_called_with([item])
            self.assertTrue((Path(folder) / 'videos' / safe_listing_folder('123') / 'video_1.mp4').exists())
            gui.ScraperGUI.run_download_thread(app, [item], folder, False)
            self.assertEqual(saver.call_count, 2)
            seen.assert_called_with([item])

    def test_video_listing_directory_is_windows_safe(self):
        safe = safe_listing_folder('CON\\listing:42/..')
        self.assertNotIn('\\\\', safe)
        self.assertNotIn('/', safe)
        self.assertNotIn(':', safe)
        self.assertFalse(safe.endswith(('.', ' ')))

    def test_excel_headers_include_video_urls(self):
        self.assertIn('videoUrls', get_excel_headers([{'listingId': '123', 'videoUrls': 'https://cdn.test/a.mp4'}]))


if __name__ == '__main__':
    unittest.main()
