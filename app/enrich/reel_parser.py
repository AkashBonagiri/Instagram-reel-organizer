"""Pure parsing functions for an Instagram reel permalink page.

Layered extraction: hydration JSON blobs -> og meta tags -> None.
Never raises on unexpected shapes; missing signals degrade to None.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from bs4 import BeautifulSoup

OG_IMAGE_RE = re.compile(r'property=["\']og:image["\'][^>]*content=["\']([^"\']+)', re.I)
OG_IMAGE_RE2 = re.compile(r'content=["\']([^"\']+)["\'][^>]*property=["\']og:image["\']', re.I)
LOGIN_MARKERS = ("/accounts/login", "loginForm", "Login • Instagram", "Log in to continue")


@dataclass
class ReelData:
    caption: str | None = None
    author_username: str | None = None
    audio_title: str | None = None
    like_count: int | None = None
    og_image: str | None = None
    extras: dict = field(default_factory=dict)


def is_login_wall(html: str, final_url: str) -> bool:
    if "/accounts/login" in final_url:
        return True
    head = html[:40000]
    return any(m in html[:len(html)] and m in head or m in html for m in LOGIN_MARKERS[:2]) \
        or "Login • Instagram" in head or "Log in to continue" in head


def _deep_find(node, key):
    """Depth-first search for dict key anywhere in nested JSON."""
    if isinstance(node, dict):
        if key in node:
            return node[key]
        for v in node.values():
            r = _deep_find(v, key)
            if r is not None:
                return r
    elif isinstance(node, list):
        for v in node:
            r = _deep_find(v, key)
            if r is not None:
                return r
    return None


def _hydration_blobs(soup: BeautifulSoup) -> list:
    blobs = []
    for tag in soup.find_all("script", {"type": "application/json"}):
        try:
            blobs.append(json.loads(tag.string or ""))
        except (json.JSONDecodeError, TypeError):
            continue
    # also the window.__additionalDataLoaded style payloads
    for tag in soup.find_all("script"):
        txt = tag.string or ""
        if "__additionalDataLoaded" in txt or "shortcode_media" in txt[:5000]:
            m = re.search(r'\((\{.*\})\)\s*;?\s*$', txt, re.S)
            if m:
                try:
                    blobs.append(json.loads(m.group(1)))
                except json.JSONDecodeError:
                    pass
    return blobs


def parse_reel_page(html: str) -> ReelData:
    data = ReelData()
    soup = BeautifulSoup(html, "lxml")

    # --- layer 1: hydration JSON ---
    for blob in _hydration_blobs(soup):
        if data.caption is None:
            # modern API shape: xdt_api__v1__media -> caption {text} | legacy edges
            media = _deep_find(blob, "xdt_api__v1__media") or _deep_find(blob, "shortcode_media")
            if isinstance(media, dict):
                cap = media.get("caption")
                if isinstance(cap, dict) and cap.get("text"):
                    data.caption = cap["text"]
                elif isinstance(cap, list) and cap:
                    t = _deep_find(cap[0], "text")
                    if t:
                        data.caption = t
                if data.caption is None:
                    edges = _deep_find(media, "edge_media_to_caption")
                    if isinstance(edges, dict):
                        e = edges.get("edges") or []
                        if e and isinstance(e[0], dict):
                            data.caption = (e[0].get("node") or {}).get("text")
            else:
                t = _deep_find(blob, "text") if isinstance(blob, dict) else None
                if isinstance(t, str) and 0 < len(t) <= 2200 and data.caption is None:
                    data.caption = t
        if data.author_username is None:
            u = _deep_find(blob, "owner") or _deep_find(blob, "user")
            if isinstance(u, dict):
                data.author_username = u.get("username")
        if data.audio_title is None:
            mus = (_deep_find(blob, "clips_music_attribution_info")
                   or _deep_find(blob, "audio_cluster")
                   or _deep_find(blob, "music_metadata"))
            if isinstance(mus, dict):
                a = mus.get("audio_asset") or mus.get("song") or mus
                data.audio_title = (a.get("title") or a.get("audio_title")
                                    or a.get("song_name")) if isinstance(a, dict) else None
        if data.like_count is None:
            ec = media.get("edge_media_preview_like") or media.get(
                "edge_liked_by") if isinstance((media := _deep_find(
                    blob, "shortcode_media") or _deep_find(blob, "xdt_api__v1__media")), dict) else None
            if isinstance(ec, dict):
                data.like_count = ec.get("count")
            elif isinstance(media, dict):
                lc = media.get("like_count")
                if isinstance(lc, int):
                    data.like_count = lc

    # --- layer 2: og/meta fallbacks ---
    m = OG_IMAGE_RE.search(html) or OG_IMAGE_RE2.search(html)
    if m:
        data.og_image = m.group(1).replace("&amp;", "&")
    if data.caption is None:
        md = soup.find("meta", attrs={"name": "description"})
        if md and md.get("content"):
            d = md["content"]
            # format: "123 likes, 4 comments - author on January 5, 2026: \"caption\""
            mm = re.search(r':\s*[“"](.*)[”"]\s*$', d, re.S)
            if mm:
                data.caption = mm.group(1)
    if data.author_username is None:
        ot = soup.find("meta", attrs={"property": "og:title"})
        if ot and ot.get("content"):
            c = ot["content"]
            mm = re.search(r'@([A-Za-z0-9._]+)', c) or re.search(r'^([A-Za-z0-9._]+)\s*(?:on|•|\(|:)', c)
            if mm:
                data.author_username = mm.group(1)

    data.extras["html_bytes"] = len(html)
    return data
