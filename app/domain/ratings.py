"""AniPex rating v1. Keep this calculation stable for the data migration."""

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

SOURCES = ("shikimori", "mal", "anilist", "kinopoisk", "aniliberty")


def count_votes(value):
    if isinstance(value, str) and value.isascii() and value.isdigit() and len(value) <= 18:
        value = int(value)
    return value if type(value) is int and 0 <= value < 10**18 else None


def distribution_total(rows, key):
    if not isinstance(rows, list) or not rows:
        return None
    total = 0
    for row in rows:
        count = count_votes(row.get(key)) if isinstance(row, dict) else None
        if count is None:
            return None
        total += count
    return total


def source_scores(info):
    scores = {}
    for source in SOURCES:
        value = info.get(f"score_{source}")
        if value is None:
            continue
        try:
            score = Decimal(str(value))
        except InvalidOperation:
            continue
        if score.is_finite() and 0 < score <= 10:
            scores[source] = score
    return scores


def source_votes(info):
    votes = {}
    for source in SOURCES:
        count = count_votes(info.get(f"votes_{source}"))
        if count is not None:
            votes[source] = count
    total = distribution_total(info.get("score_stats"), "value")
    if total is not None:
        votes["shikimori"] = total
    return votes


def score_votes(info):
    """Count only votes from providers contributing a valid score."""
    votes = source_votes(info)
    return sum(votes.get(source, 0) for source in source_scores(info))


def anipex_score(info):
    scores = source_scores(info)
    votes = source_votes(info)
    weights = {s: votes[s] for s in scores if votes.get(s)}
    if not weights:
        weights = {s: 1 for s in scores if s not in votes}
    if not weights:
        return None
    mean = sum(scores[s] * n for s, n in weights.items()) / sum(weights.values())
    return mean.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
