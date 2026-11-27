"""Build a varied ticker from the available, already analyzed articles."""

from collections import Counter

from .articles import Article, words

AREAS = ("local", "poland", "world")
_HEADLINE_EQUIVALENTS = {
    "zmniejszenie": "spadek",
    "redukcja": "spadek",
    "obnizenie": "spadek",
}


def headline_key(title: str) -> tuple[str, ...]:
    """Recognize identical headlines and close Polish paraphrases."""
    return tuple(_HEADLINE_EQUIVALENTS.get(word, word) for word in words(title))


def commercial_headline(title: str) -> bool:
    """Recognize explicit sponsored headlines or direct shop offers."""
    tokens = words(title)
    if not tokens:
        return False
    text = " ".join(tokens)
    if any(
        phrase in text
        for phrase in (
            "material sponsorowany",
            "artykul sponsorowany",
            "reklama platna",
        )
    ):
        return True
    return tokens[0] in {"wyprzedaz", "promocja", "rabat", "rabaty", "obnizki"} and any(
        word in {"salon", "salonie", "sklep", "sklepie", "sklepach", "salonach"}
        for word in tokens
    )


def select_articles(
    ordered, weights: dict[str, int], limit: int, source_limits: dict[str, int]
) -> list[Article]:
    """Allocate slots by relative weight and fill unused slots from other areas."""
    total = sum(weights.values())
    if not total:
        return []

    quota = {area: limit * weights[area] // total for area in AREAS}
    order = sorted(AREAS, key=lambda area: limit * weights[area] % total, reverse=True)
    for area in order[: limit - sum(quota.values())]:
        quota[area] += 1

    seen = set()
    used = Counter()
    sources = Counter()
    selected = []
    spare = []

    def take(row: Article) -> bool:
        key = headline_key(row.analysis["title"])
        cap = source_limits.get(row.source, 0)
        if key in seen or (cap and sources[row.source] >= cap):
            return False
        seen.add(key)
        sources[row.source] += 1
        selected.append(row)
        return True

    for row in ordered:
        region = row.analysis["region"]
        area = (
            "world"
            if region == "świat"
            else "poland"
            if region == "Polska"
            else "local"
        )
        if not weights[area]:
            continue
        if used[area] < quota[area]:
            if take(row):
                used[area] += 1
                if len(selected) == limit:
                    return selected
        else:
            spare.append(row)

    for row in spare:
        if take(row) and len(selected) == limit:
            break
    return selected
