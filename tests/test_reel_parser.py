"""Offline tests for the reel page parser (no network).
Fixture built programmatically so the hydration blob is always valid JSON.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.enrich.reel_parser import is_login_wall, parse_reel_page


def _blob() -> str:
    media_block = {
        "caption": {"text": "Creamy garlic pasta recipe - full steps! #cooking #recipes"},
        "like_count": 4213,
        "owner": {"username": "chef_amy"},
        "clips_music_attribution_info": {
            "audio_asset": {"title": "Original audio - chef_amy",
                            "artist_name": "chef_amy"},
        },
    }
    relay_model = {"data": {"xdt_api__v1__media": media_block}}
    adapter = {"adapter": {"model": relay_model}}
    relay_cache = ["RelayPrefetchedStreamCache", None, adapter]
    bbox = {"__bbox": {"require": [relay_cache]}}
    server_js = ["ScheduledServerJS", None, bbox]
    wrapped = {"require": [server_js]}
    return json.dumps(wrapped)


PAGE_OK = (
    '<!DOCTYPE html><html><head>'
    '<meta property="og:image" content="https://scontent.cdninstagram.com/v/fake_img.jpg?param=1&amp;x=2"/>'
    '<meta property="og:title" content="@chef_amy on Instagram: cooking pasta tonight"/>'
    f'<script type="application/json">{_blob()}</script>'
    '</head><body>ok</body></html>'
)

PAGE_WALL = """<!DOCTYPE html><html><head><title>Login • Instagram</title></head>
<body><div class="loginForm">Log in to continue</div></body></html>"""


def test_parse_full_signals():
    d = parse_reel_page(PAGE_OK)
    assert d.caption and "garlic pasta" in d.caption
    assert d.author_username == "chef_amy"
    assert d.like_count == 4213
    assert "Original audio" in (d.audio_title or "")
    assert d.og_image and d.og_image.startswith("https://scontent.cdninstagram.com")
    assert "&amp;" not in d.og_image


def test_parse_og_fallback_only():
    html = ('<meta property="og:title" content="12k likes, 89 comments - @streetfoodguy: '
            '&quot;best noodles in bangkok&quot;"/>')
    d = parse_reel_page(html)
    assert d.author_username == "streetfoodguy"


def test_login_wall_detection():
    assert is_login_wall(PAGE_WALL, "https://www.instagram.com/reel/Cxx/")
    assert not is_login_wall(PAGE_OK, "https://www.instagram.com/reel/Cxx/")
    assert is_login_wall("whatever", "https://www.instagram.com/accounts/login/?next=/reel/Cxx/")


def test_never_crashes_on_garbage():
    d = parse_reel_page("<html><body>{broken json!!!")
    assert d.caption is None
