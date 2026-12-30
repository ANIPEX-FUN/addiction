from datetime import UTC, datetime, timedelta

from app.core.config import get_settings


def public_poster(anime_id, info, fallback, *, thumbnail=False):
    base = get_settings().poster_base_url.rstrip("/")
    if base and anime_id and (info.get("poster_webp") or candidates(info, fallback)):
        variant = "thumb" if thumbnail else "full"
        return f"{base}/api/v2/posters/{anime_id}/{variant}.webp"
    version = info.get("poster_mirror_version")
    if base and version:
        return f"{base}/api/v2/posters/{anime_id}.jpg?v={version}"
    return best_poster(info, fallback)


def candidates(info, fallback):
    images = info.get("posters_by_source") or {}
    urls = [images.get(k) for k in ("anilist", "tmdb", "aniliberty", "jikan", "animego", "shikimori_hd")]
    urls += [
        info.get("liberty_poster"),
        info.get("poster_original_url"),
        images.get("shikimori"),
        images.get("kodik"),
        images.get("legacy"),
        fallback,
    ]
    return list(dict.fromkeys(u for u in urls if isinstance(u, str) and u and "missing_original" not in u))


def best_poster(info, fallback):
    sizes = info.get("poster_sizes") or {}

    def rank(url):
        if url in sizes:
            width, height = sizes[url]
            return (height >= width, width, height)
        small = ("/preview/", "/x96/", "/x48/", "/v/250x350/", "/system/animes/original/", "/cover/medium/")
        return (True, 0 if any(s in url for s in small) else 1, 0)

    return max(candidates(info, fallback), key=rank, default=fallback)


def poster_due(info):
    now = datetime.now(UTC)
    if (info.get("poster_retry_after") or "") > now.isoformat():
        return False
    return (
        not info.get("poster_checked")
        or (info.get("poster_webp_checked") or "") < (now - timedelta(days=30)).isoformat()
    )
