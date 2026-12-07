"""Stream direct video files to disk without buffering large media in memory."""
import os
from pathlib import Path
import time
from urllib.parse import urlparse

import requests


class RetryableVideoError(RuntimeError):
    pass


def save_video(url, destination, *, timeout=(15, 120), max_attempts=3, progress=None):
    """Download a direct MP4/M4V/MOV/WebM, preserving any old file on failure.

    No arbitrary size limit is imposed. HLS/DASH manifests and web-player pages
    are not video files and are deliberately not reported as successful videos.
    """
    parsed = urlparse(url)
    if parsed.scheme.lower() not in ('http', 'https') or not parsed.hostname:
        raise ValueError('Video URL must use HTTP or HTTPS')
    if parsed.path.lower().endswith(('.m3u8', '.mpd')):
        raise ValueError('Streaming playlists are not supported as direct video files')
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = Path(str(destination) + '.part')
    attempts = max(1, int(max_attempts))
    for attempt in range(1, attempts + 1):
        response = None
        try:
            response = requests.get(url, stream=True, timeout=timeout)
            status = response.status_code
            if status in (408, 425, 429) or 500 <= status <= 599:
                raise RetryableVideoError(f'Video server returned HTTP {status}')
            if status != 200:
                raise RuntimeError(f'Video server returned HTTP {status}')
            content_type = response.headers.get('Content-Type', '').lower()
            if any(kind in content_type for kind in ('text/html', 'mpegurl', 'dash+xml')):
                raise RuntimeError('The website returned a web page or playlist instead of a video')
            try:
                expected = int(response.headers.get('Content-Length', 0))
            except (ValueError, TypeError):
                expected = 0
            # iter_content transparently decompresses encoded HTTP responses.
            if response.headers.get('Content-Encoding'):
                expected = 0
            size = 0
            prefix = b''
            with partial.open('wb') as handle:
                for chunk in response.iter_content(chunk_size=256 * 1024):
                    if not chunk:
                        continue
                    size += len(chunk)
                    if len(prefix) < 64:
                        prefix += chunk[:64 - len(prefix)]
                    handle.write(chunk)
            if not size:
                raise RetryableVideoError('The website returned an empty video')
            if expected and size != expected:
                raise RetryableVideoError(f'Incomplete video: received {size} of {expected} bytes')
            is_iso_media = prefix[4:8] == b'ftyp'
            is_webm = prefix[:4] == b'\x1a\x45\xdf\xa3'
            if not (is_iso_media or is_webm):
                raise RuntimeError('Downloaded content does not have a supported video container signature')
            if destination.suffix.lower() == '.webm' and not is_webm:
                raise RuntimeError('Video content does not match the WebM file extension')
            if destination.suffix.lower() in ('.mp4', '.m4v', '.mov') and not is_iso_media:
                raise RuntimeError('Video content does not match the MP4/MOV file extension')
            os.replace(partial, destination)
            return {'bytes': size, 'content_type': content_type, 'attempts': attempt}
        except (requests.RequestException, RetryableVideoError) as exc:
            if attempt >= attempts:
                raise RuntimeError(f'Video download failed after {attempts} attempt(s): {exc}') from exc
            if progress:
                progress(f'Retrying video download ({attempt + 1}/{attempts}): {exc}')
            time.sleep(min(attempt, 3))
        finally:
            if response is not None:
                response.close()
            try:
                partial.unlink(missing_ok=True)
            except OSError:
                pass
