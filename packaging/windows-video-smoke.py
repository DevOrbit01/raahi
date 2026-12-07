"""Verify a full real MP4 download from inside the built Windows EXE."""
import json
from pathlib import Path
import subprocess
import sys

release = Path('release')
report = release / 'windows-video-live-smoke.json'
url = ('https://dtra8ij9rfx2n.cloudfront.net/Production/Application-Documents/'
       'IBBI-Instance/Company/assets/images/2026/06/15/4217/11055.mp4')
process = subprocess.run([
    str((release / 'RaahiScraper.exe').resolve()), '--check-video-download',
    '--video-url', url, '--report', str(report.resolve()),
], timeout=240, check=False)
if not report.exists():
    raise RuntimeError('Packaged Windows video test did not create its report')
result = json.loads(report.read_text(encoding='utf-8'))
print(json.dumps(result, indent=2), flush=True)
if process.returncode or not result.get('passed') or result.get('platform') != 'win32' or not result.get('frozen') or result.get('bytes', 0) <= 0:
    raise SystemExit(1)
print('Packaged Windows executable downloaded and validated a complete real video.', flush=True)
