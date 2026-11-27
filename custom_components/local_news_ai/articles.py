"""Article identity and conservative deduplication."""

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from difflib import SequenceMatcher
from hashlib import sha256
from unicodedata import normalize
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

TRACKING_PARAMS = {"fbclid", "gclid", "dclid", "msclkid", "mc_cid", "mc_eid"}
DUPLICATE_WINDOW = timedelta(hours=36)


def validate_url(value: str) -> str:
    """Accept an absolute HTTP(S) URL without credentials or control characters."""
    if not isinstance(value, str) or len(value) > 2048:
        raise ValueError("Invalid URL length")
    value = value.strip()
    if re.search(r"[\s\x00-\x1f\x7f\\]", value):
        raise ValueError("Unsafe URL characters")
    parts = urlsplit(value)
    if (
        parts.scheme not in {"http", "https"}
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or parts.port not in {None, 80, 443}
        or "%" in parts.hostname
    ):
        raise ValueError("Invalid HTTP(S) URL")
    return parts._replace(fragment="").geturl()


def canonical_url(value: str) -> str:
    """Keep meaningful URL parameters and remove common trackers."""
    parts = urlsplit(validate_url(value))
    host = parts.hostname.lower().rstrip(".")
    if ":" in host:
        host = f"[{host}]"
    if parts.port not in {None, 443 if parts.scheme == "https" else 80}:
        host = f"{host}:{parts.port}"
    query = [
        (key, item)
        for key, item in parse_qsl(parts.query, keep_blank_values=True)
        if not key.lower().startswith("utm_") and key.lower() not in TRACKING_PARAMS
    ]
    return urlunsplit(
        ("", host, parts.path.rstrip("/") or "/", urlencode(sorted(query)), "")
    )


def fingerprint(value: str) -> str:
    """Hash a deduplication key."""
    return sha256(value.encode()).hexdigest()


def words(value: str) -> list[str]:
    """Tokenize text with case and accent normalization."""
    value = normalize("NFKD", value.casefold().replace("ł", "l"))
    return re.findall(
        r"[^\W_]+", "".join(c for c in value if not "\u0300" <= c <= "\u036f")
    )


def title_signature(value: str) -> tuple[str, ...]:
    """Keep comparable tokens without retaining the headline in cleared data."""
    return tuple(
        ("#" if any(char.isdigit() for char in word) else "") + fingerprint(word)[:16]
        for word in words(value)
    )


def from_iso(value: str | None) -> datetime | None:
    """Read an aware date from storage."""
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value)
        return stamp.astimezone(UTC) if stamp.tzinfo else None
    except (ValueError, OverflowError):
        return None


@dataclass(frozen=True, slots=True)
class Feed:
    """Configured publisher."""

    name: str
    url: str
    enabled: bool = True
    priority: int = 3
    ticker_limit: int = 0


@dataclass(frozen=True, slots=True)
class Article:
    """Stored RSS item and optional analysis."""

    id: str
    keys: tuple[str, ...]
    signature: tuple[str, ...]
    fetched_at: str
    published_at: str | None = None
    original_title: str = ""
    description: str = ""
    url: str = ""
    source: str = ""
    sources: tuple[str, ...] = ()
    status: str = "pending"
    read: bool = False
    analysis: dict = field(default_factory=dict)

    @property
    def when(self) -> datetime:
        """Use discovery time for display when publication time is missing."""
        return from_iso(self.published_at) or datetime.fromisoformat(self.fetched_at)

    def public_data(self) -> dict:
        """Expose fields used by dashboards and automations."""
        return {
            "id": self.id,
            "original_title": self.original_title,
            "url": self.url,
            "source": self.source,
            "sources": list(self.sources),
            "published_at": self.published_at,
            "fetched_at": self.fetched_at,
            "read": self.read,
            "status": self.status,
            **self.analysis,
        }


def similar_title(left: Article, right: Article) -> bool:
    """Match nearby titles with exact words or a small wording addition."""
    if abs(left.when - right.when) > DUPLICATE_WINDOW:
        return False
    a, b = left.signature, right.signature
    if not a or not b:
        return False
    if a == b:
        return len(a) >= 4
    if min(len(a), len(b)) < 7:
        return False
    if [token for token in a if token.startswith("#")] != [
        token for token in b if token.startswith("#")
    ]:
        return False
    # Require the shorter headline to be a subsequence. Replacing a place,
    # person or action with a different word does not qualify.
    matcher = SequenceMatcher(None, a, b, autojunk=False)
    return matcher.ratio() >= 0.9 and sum(
        block.size for block in matcher.get_matching_blocks()
    ) == min(len(a), len(b))
