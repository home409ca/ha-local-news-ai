"""Test input parsing, network limits and article matching."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from custom_components.local_news_ai.articles import Feed, canonical_url
from custom_components.local_news_ai.rss import (
    DownloadError,
    download,
    parse_feed,
    public_ip,
)
from custom_components.local_news_ai.storage import merge

NOW = datetime(2026, 11, 26, 20, tzinfo=UTC)
FEED = Feed("Test feed", "https://news.example/rss")


def rss_xml(
    url="/report",
    guid="report",
    *,
    title="Utrudnienia po zderzeniu dwóch aut przy ulicy Wolności",
):
    return f"""<rss version="2.0"><channel><item>
      <title>{title}</title><link>{url}</link><guid>{guid}</guid>
      <description><![CDATA[<p>Ruch na ulicy Wolności odbywa się wahadłowo.</p>
      <script>ignored()</script>]]></description>
      <pubDate>Thu, 26 Nov 2026 19:30:00 +0000</pubDate>
      </item></channel></rss>""".encode()


def test_full_feed_content_is_used_when_supplied():
    xml = rss_xml().replace(
        b"</item>",
        b'<content:encoded xmlns:content="urn:content">Pelna tresc artykulu.</content:encoded></item>',
    )
    assert (
        parse_feed(xml, FEED, FEED.url, NOW)[0].description == "Pelna tresc artykulu."
    )


def test_parse_rss_atom_and_canonical_url():
    item = parse_feed(rss_xml("/report?utm_source=feed#part"), FEED, FEED.url, NOW)[0]
    assert item.url == "https://news.example/report?utm_source=feed"
    assert item.description == "Ruch na ulicy Wolności odbywa się wahadłowo."
    assert item.when.hour == 19
    assert canonical_url(item.url) == "//news.example/report"
    atom = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>1</id>
      <title>New road closure</title><link rel="self" href="/irrelevant"/>
      <link rel="alternate" href="/atom"/><summary>Road no longer open.</summary>
      <updated>2026-11-26T19:50:00Z</updated></entry></feed>"""
    assert parse_feed(atom, FEED, FEED.url, NOW)[0].url == "https://news.example/atom"


@pytest.mark.parametrize(
    "body",
    [
        b"<rss><channel>",
        b"<html><title>Blocked</title></html>",
        b"""<!DOCTYPE rss [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>
    <rss><channel>&xxe;</channel></rss>""",
    ],
)
def test_invalid_and_untrusted_xml(body):
    with pytest.raises(DownloadError):
        parse_feed(body, FEED, FEED.url, NOW)


def test_match_guid_url_and_conservative_similarity():
    article = parse_feed(rss_xml(), FEED, FEED.url, NOW)[0]
    by_guid = parse_feed(rss_xml("/moved"), FEED, FEED.url, NOW)[0]
    by_url = parse_feed(
        rss_xml("/report?utm_source=feed", "different"), FEED, FEED.url, NOW
    )[0]
    news_feed = Feed("Other", "https://other.example/feed", priority=5)

    def from_other(url, title):
        return parse_feed(
            rss_xml(url, guid=url, title=title), news_feed, news_feed.url, NOW
        )[0]

    exact_title = from_other("/exact", article.original_title)
    close_title = from_other("/largely-same", f"{article.original_title} dzisiaj")
    other_event = from_other(
        "/different-event", article.original_title.replace("Wolności", "Kościuszki")
    )
    future = replace(
        from_other("/later", article.original_title),
        published_at=(NOW + timedelta(days=3)).isoformat(),
    )
    articles = {}
    merge([article, by_guid, by_url, exact_title, close_title, other_event], articles)
    assert len(articles) == 2
    assert articles[article.id].sources == ("Test feed", "Other")
    assert by_guid.id in articles[article.id].keys
    assert close_title.id in articles[article.id].keys
    assert other_event.id in articles
    articles = {}
    merge([article, future], articles)
    assert len(articles) == 2


@pytest.mark.parametrize(
    "ip",
    ["127.0.0.1", "169.254.169.254", "192.168.1.1", "224.0.0.1", "::ffff:127.0.0.1"],
)
def test_nonpublic_addresses(ip):
    assert not public_ip(ip)


def response(*, status=200, headers=None, chunks=(), content_type="text/html"):
    async def stream(_size):
        for chunk in chunks:
            yield chunk

    return SimpleNamespace(
        status=status,
        headers=headers or {},
        content_type=content_type,
        raise_for_status=MagicMock(),
        content=SimpleNamespace(iter_chunked=stream),
    )


def session_with(*responses):
    session = MagicMock()
    contexts = []
    for item in responses:
        context = MagicMock()
        context.__aenter__ = AsyncMock(return_value=item)
        context.__aexit__ = AsyncMock(return_value=False)
        contexts.append(context)
    session.get.side_effect = contexts
    return session


async def test_download_follows_public_redirect_and_bounds_bytes():
    first = response(status=302, headers={"Location": "/feed"})
    body = response(chunks=(b"abc", b"defg"))
    session = session_with(first, body)
    with pytest.raises(DownloadError, match="size"):
        await download(session, FEED.url, 5)
    assert session.get.call_args.args == ("https://news.example/feed",)
    assert session.get.call_args.kwargs["allow_redirects"] is False
    assert (await download(session_with(body), FEED.url, 5, partial=True))[
        0
    ] == b"abcde"


async def test_download_refuses_local_redirect_before_connecting():
    session = session_with(
        response(status=302, headers={"Location": "http://127.0.0.1/x"})
    )
    with pytest.raises(ValueError, match="public"):
        await download(session, FEED.url, 20)
    assert session.get.call_count == 1
