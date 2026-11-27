"""Configuration and limits for Local News AI."""

DOMAIN = "local_news_ai"
NAME = "Local News AI"
GEMINI_PLATFORM = "google_generative_ai_conversation"
MAX_DISPLAY = 15

DEFAULTS = {
    "rss_interval": 60,
    "ai_interval": 180,
    "batch_size": 5,
    "history_days": 30,
    "min_importance": 3,
    "ticker_count": 10,
    "ticker_weight_local": 70,
    "ticker_weight_poland": 20,
    "ticker_weight_world": 10,
    "max_age": 48,
    "area": "Podleszany, Mielec, powiat mielecki, Podkarpacie, Polska",
    "ai_enabled": True,
    "fetch_excerpt": False,
}

SETTING_RANGES = {
    "rss_interval": (15, 1440),
    "ai_interval": (30, 1440),
    "batch_size": (1, 20),
    "history_days": (1, 30),
    "min_importance": (1, 5),
    "ticker_count": (1, MAX_DISPLAY),
    "ticker_weight_local": (0, 100),
    "ticker_weight_poland": (0, 100),
    "ticker_weight_world": (0, 100),
    "max_age": (1, 168),
}
MAX_FEEDS = 20
MAX_TEXT = 2500
MAX_HISTORY_DAYS = 30

REGIONS = ("Mielec", "powiat mielecki", "Podkarpacie", "Polska", "świat")
CATEGORIES = (
    "bezpieczeństwo",
    "wypadki",
    "pogoda",
    "komunikacja",
    "samorząd",
    "inwestycje",
    "gospodarka",
    "społeczeństwo",
    "inne",
)
EVENT_PUBLISHED = "local_news_ai_article_published"
