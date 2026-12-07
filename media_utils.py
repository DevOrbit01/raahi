"""Shared, URL-only video extraction; no network or history side effects."""
import re
from urllib.parse import urlparse

VIDEO_EXTENSIONS = ('.mp4', '.m4v', '.mov', '.webm')


def _values(value):
    if isinstance(value, (list, tuple)):
        return value
    if isinstance(value, (str, dict)):
        return [value]
    return []


def extract_video_urls(source):
    """Keep property videos and IBC video media separate from photographs."""
    if not isinstance(source, dict):
        return ''
    candidates = []
    for key in ('videos', 'videoUrls', 'videoUrl'):
        candidates.extend(_values(source.get(key)))
    for item in _values(source.get('media')):
        if not isinstance(item, dict):
            continue
        url = item.get('url') or item.get('fileUrl') or ''
        path = urlparse(url).path.lower() if isinstance(url, str) else ''
        if str(item.get('filetype')) == '2' or path.endswith(VIDEO_EXTENSIONS):
            candidates.append(url)
    urls = []
    for value in candidates:
        if isinstance(value, dict):
            value = value.get('url') or value.get('fileUrl')
        if not isinstance(value, str):
            continue
        # Existing Excel/export URL fields are comma-delimited.
        for url in value.split(','):
            url = url.strip()
            try:
                parsed = urlparse(url)
                valid = parsed.scheme.lower() in ('http', 'https') and bool(parsed.hostname)
            except ValueError:
                valid = False
            if valid and url not in urls:
                urls.append(url)
    return ','.join(urls)


def video_extension(url):
    path = urlparse(url).path.lower()
    return next((ext for ext in VIDEO_EXTENSIONS if path.endswith(ext)), '.mp4')


def safe_listing_folder(value):
    """Use a single Windows-safe folder component for remote listing IDs."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', str(value or 'unknown')).strip(' .')[:120]
    if not name or name in ('.', '..'):
        name = 'unknown'
    if re.match(r'^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)', name, re.I):
        name = '_' + name
    return name
