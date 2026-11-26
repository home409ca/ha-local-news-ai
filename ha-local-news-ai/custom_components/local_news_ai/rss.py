"""Fetch bounded public RSS/Atom feeds and optional article excerpts."""

import asyncio
import re
import socket
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from ipaddress import ip_address
from urllib.parse import urljoin, urlsplit
from xml.etree.ElementTree import ParseError

from aiohttp import ClientSession, ClientTimeout, TCPConnector
from aiohttp.resolver import ThreadedResolver
from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException
from homeassistant.util.ssl import get_default_context

from .articles import (
    Article,
    Feed,
    canonical_url,
    fingerprint,
    title_signature,
    validate_url,
)
from .const import MAX_TEXT

FEED_BYTES = 512 * 1024
EXCERPT_BYTES = 96 * 1024
MAX_ITEMS = 75


class DownloadError(Exception):
    """A resource could not be downloaded or read safely."""


def public_ip(value: str) -> bool:
    """Reject local, reserved and multicast addresses."""
    address = ip_address(value)
    address = getattr(address, "ipv4_mapped", None) or address
    return address.is_global and not address.is_multicast


class PublicResolver(ThreadedResolver):
    """Connect only to the public addresses returned by DNS."""

    async def resolve(self, host: str, port: int = 0, family: int = socket.AF_INET):
        answers = await super().resolve(host, port, family)
        allowed = [answer for answer in answers if public_ip(answer["host"])]
        if not allowed:
            raise OSError("DNS returned no public addresses")
        return allowed


def public_url(url: str) -> str:
    """Check IP literals before the connector can bypass DNS resolution."""
    url = validate_url(url)
    host = urlsplit(url).hostname.rstrip(".")
    try:
        literal = ip_address(host)
    except ValueError:
        # Some OS resolvers accept hexadecimal, decimal or shortened IPv4 forms.
        if host == "localhost" or re.fullmatch(
            r"(?i)(?:0x[0-9a-f]+|[0-9]+)(?:\.(?:0x[0-9a-f]+|[0-9]+))*", host
        ):
            raise ValueError("Unsupported host")
    else:
        if not public_ip(str(literal)):
            raise ValueError("Address is not public")
    return url


def new_session() -> ClientSession:
    """Create a dedicated pool without proxy, cookies or automatic redirects."""
    from aiohttp import DummyCookieJar

    return ClientSession(
        connector=TCPConnector(
            resolver=PublicResolver(),
            limit=5,
            ttl_dns_cache=60,
            ssl=get_default_context(),
        ),
        timeout=ClientTimeout(total=10),
        cookie_jar=DummyCookieJar(),
        headers={"User-Agent": "Local News AI/1.0 (Home Assistant RSS reader)"},
    )


async def download(
    session: ClientSession, url: str, limit: int, *, partial: bool = False
) -> tuple[bytes, str]:
    """Bound decompressed bytes, time and redirects, validating every hop."""
    headers = {"Range": f"bytes=0-{limit - 1}"} if partial else {}
    async with asyncio.timeout(15):
        for _ in range(4):
            url = public_url(url)
            async with session.get(
                url, allow_redirects=False, headers=headers
            ) as response:
                if response.status in {301, 302, 303, 307, 308}:
                    if not (location := response.headers.get("Location")):
                        raise DownloadError("Redirect with no location")
                    url = urljoin(url, location)
                    continue
                response.raise_for_status()
                if partial and response.content_type not in {
                    "text/html",
                    "application/xhtml+xml",
                }:
                    raise DownloadError("Article response is not HTML")
                body = bytearray()
                async for chunk in response.content.iter_chunked(8192):
                    remaining = limit - len(body)
                    if len(chunk) > remaining and not partial:
                        raise DownloadError("Feed exceeds size limit")
                    body.extend(chunk[:remaining])
                    if partial and len(body) == limit:
                        break
                return bytes(body), url
    raise DownloadError("Too many redirects")


class TextParser(HTMLParser):
    """Extract visible text or paragraphs without loading external resources."""

    def __init__(self, paragraphs_only: bool) -> None:
        super().__init__(convert_charrefs=True)
        self.paragraphs_only = paragraphs_only
        self.parts: list[str] = []
        self.in_paragraph = False
        self.hidden: str | None = None

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "template", "noscript"} and not self.hidden:
            self.hidden = tag
        if tag == "p" and not self.hidden:
            self.in_paragraph = True
        if tag in {"p", "br", "div", "li"}:
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag == self.hidden:
            self.hidden = None
        if tag == "p" and not self.hidden:
            self.in_paragraph = False
        if tag in {"p", "div", "li"}:
            self.parts.append(" ")

    def handle_data(self, data):
        if not self.hidden and (not self.paragraphs_only or self.in_paragraph):
            self.parts.append(data)


def plain_text(value: str, *, paragraphs_only: bool = False) -> str:
    """Strip markup and collapse whitespace."""
    parser = TextParser(paragraphs_only)
    parser.feed(value)
    parser.close()
    return " ".join("".join(parser.parts).split())


def _date(value: str, now: datetime) -> str | None:
    if not value:
        return None
    try:
        try:
            stamp = datetime.fromisoformat(value)
        except ValueError:
            stamp = parsedate_to_datetime(value)
        stamp = stamp.replace(tzinfo=stamp.tzinfo or UTC).astimezone(UTC)
        return stamp.isoformat() if stamp <= now + timedelta(minutes=15) else None
    except (ValueError, TypeError, OverflowError):
        return None


def _tag(node) -> str:
    return node.tag.rsplit("}", 1)[-1].lower()


def parse_feed(body: bytes, feed: Feed, final_url: str, now: datetime) -> list[Article]:
    """Parse RSS 2, RSS 1/RDF or Atom without DTDs or XML entities."""
    try:
        root = ElementTree.fromstring(body, forbid_dtd=True)
    except (ParseError, DefusedXmlException, LookupError) as err:
        raise DownloadError("Invalid RSS or Atom XML") from err

    kind = _tag(root)
    if kind == "rss":
        channels = [channel for channel in root if _tag(channel) == "channel"]
        if not channels:
            raise DownloadError("RSS has no channel")
        entries = [node for node in channels[0] if _tag(node) == "item"]
    elif kind in {"feed", "rdf"}:
        entries = [
            node
            for node in root
            if _tag(node) == ("entry" if kind == "feed" else "item")
        ]
    else:
        raise DownloadError("Response is not RSS or Atom")

    articles = []
    feed_key = canonical_url(feed.url)
    for entry in entries[:MAX_ITEMS]:
        fields: dict[str, str] = {}
        for node in entry:
            key = _tag(node)
            if key == "link" and node.get("rel", "alternate") != "alternate":
                continue
            value = (node.get("href") or "".join(node.itertext())).strip()
            if value:
                fields.setdefault(key, value)
        title = plain_text(fields.get("title", ""))[:250]
        if not title or not fields.get("link"):
            continue
        try:
            url = public_url(urljoin(final_url, fields["link"]))
        except ValueError:
            continue
        url_key = fingerprint("url:" + canonical_url(url))
        keys = [url_key]
        if guid := fields.get("guid") or fields.get("id"):
            keys.append(fingerprint(f"guid:{feed_key}:{guid}"))
        description = plain_text(
            next(
                (
                    fields[key]
                    for key in ("description", "summary", "encoded", "content")
                    if key in fields
                ),
                "",
            )
        )[:MAX_TEXT]
        published = _date(
            fields.get("pubdate")
            or fields.get("published")
            or fields.get("date")
            or fields.get("updated", ""),
            now,
        )
        articles.append(
            Article(
                id=url_key,
                keys=tuple(keys),
                signature=title_signature(title),
                published_at=published,
                fetched_at=now.isoformat(),
                original_title=title,
                description=description,
                url=url,
                source=feed.name,
                sources=(feed.name,),
            )
        )
    return articles


async def fetch_feed(
    hass, session: ClientSession, feed: Feed, now: datetime
) -> list[Article]:
    """Download the feed and parse outside Home Assistant's event loop."""
    data, url = await download(session, feed.url, FEED_BYTES)
    return await hass.async_add_executor_job(parse_feed, data, feed, url, now)


def _excerpt(body: bytes) -> str:
    return plain_text(body.decode("utf-8", errors="replace"), paragraphs_only=True)[
        :MAX_TEXT
    ]


async def fetch_excerpt(hass, session: ClientSession, url: str) -> str:
    """Read paragraphs from the first part of one HTML response."""
    body, _ = await download(session, url, EXCERPT_BYTES, partial=True)
    return await hass.async_add_executor_job(_excerpt, body)
