from __future__ import annotations

from datetime import datetime

from app.domain.freshness import ensure_utc, utcnow

# Сезоны в каталоге нормализуются в англоязычные метки, как в Shikimori/AniLiberty:
# winter (декабрь–февраль), spring (март–май), summer (июнь–август), autumn (сентябрь–ноябрь).
# Декабрь относится к зимнему сезону следующего года: декабрь 2026 → winter 2027.
SEASON_LABELS: dict[int, str] = {
    12: "winter",
    1: "winter",
    2: "winter",
    3: "spring",
    4: "spring",
    5: "spring",
    6: "summer",
    7: "summer",
    8: "summer",
    9: "autumn",
    10: "autumn",
    11: "autumn",
}


def current_season(now: datetime | None = None) -> tuple[int, str]:
    moment = ensure_utc(now) if now is not None else utcnow()
    year = moment.year + (1 if moment.month == 12 else 0)
    return year, SEASON_LABELS[moment.month]
