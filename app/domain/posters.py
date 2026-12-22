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
