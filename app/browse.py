"""Page reader for the local engine: fetch a URL and return readable text (HTML or PDF).

Blocks loopback / private / link-local addresses so a model cannot reach local services
(e.g. the Fusion bridge on 127.0.0.1) or devices on the LAN.
"""
from __future__ import annotations

import html
import io
import ipaddress
import re
import socket
from urllib.parse import urljoin, urlparse

import httpx

MAX_BYTES = 8 * 1024 * 1024
MAX_CHARS = 9000
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) FORGE-engineering-assistant"


def _public(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            return False
    return True


def _html_to_text(raw: str) -> tuple[str, str]:
    title = re.search(r"<title[^>]*>(.*?)</title>", raw, re.S | re.I)
    raw = re.sub(r"(?is)<(script|style|noscript|svg|header|footer|nav)[^>]*>.*?</\1>", " ", raw)
    raw = re.sub(r"(?i)<br\s*/?>|</(p|div|li|tr|h[1-6]|table)>", "\n", raw)
    raw = re.sub(r"(?i)<(td|th)[^>]*>", " | ", raw)
    # tags may contain '>' inside quoted attribute values (e.g. JSON in data-* attributes)
    text = html.unescape(re.sub(r"""<(?:"[^"]*"|'[^']*'|[^'">])*>""", " ", raw))
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text).strip()
    return (html.unescape(title.group(1)).strip() if title else ""), text


def fetch_page(url: str, find: str = "") -> dict:
    """Return {title, url, text}. `find`: optional keywords; the text around them is returned first."""
    if not re.match(r"^https?://", url):
        raise ValueError("url must start with http:// or https://")
    current = url
    with httpx.Client(timeout=20, headers={"User-Agent": UA}, follow_redirects=False) as c:
        for _ in range(5):                       # follow redirects manually, re-checking every hop
            host = urlparse(current).hostname or ""
            if not _public(host):
                raise ValueError(f"blocked: {host} is not a public internet address")
            r = c.get(current)
            if r.is_redirect and "location" in r.headers:
                current = urljoin(current, r.headers["location"])
                continue
            break
    r.raise_for_status()
    body = r.content[:MAX_BYTES]
    ctype = r.headers.get("content-type", "").lower()
    if "pdf" in ctype or body[:4] == b"%PDF":
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(body))
        pages = [(p.extract_text() or "") for p in reader.pages[:40]]
        title, text = (reader.metadata.title if reader.metadata and reader.metadata.title else "PDF"), "\n".join(pages)
    else:
        title, text = _html_to_text(body.decode(r.encoding or "utf-8", errors="replace"))
    if find:
        words = [w.lower() for w in find.split() if len(w) > 2]
        hits = [m.start() for w in words for m in re.finditer(re.escape(w), text.lower())]
        if hits:
            snippets, seen = [], set()
            for h in sorted(hits)[:12]:
                a = max(0, h - 400)
                if any(abs(a - s) < 400 for s in seen):
                    continue
                seen.add(a)
                snippets.append(text[a:h + 600])
            text = "\n...\n".join(snippets) + "\n\n[full page start]\n" + text
    return {"title": title[:200], "url": current, "chars": len(text), "text": text[:MAX_CHARS],
            "truncated": len(text) > MAX_CHARS}
