"""Validate identifiers and check preview headers without storing audio."""
import re
import urllib.request
from urllib.parse import urlparse


def spotify_link(value):
    return f'https://open.spotify.com/track/{value}' if re.fullmatch(r'[A-Za-z0-9]{22}', value or '') else None


def preview_url(value):
    try:
        parsed = urlparse(value or '')
        return value if parsed.scheme == 'https' and parsed.hostname in {'p.scdn.co', 'audio-ak-spotify-com.akamaized.net'} else None
    except ValueError:
        return None


def preview_available(value):
    url = preview_url(value)
    if not url: return False
    try:
        with urllib.request.urlopen(urllib.request.Request(url, method='HEAD'), timeout=4) as response:
            return bool(preview_url(response.url)) and response.status == 200 and response.headers.get('Content-Type', '').startswith('audio/')
    except (OSError, ValueError):
        return False
