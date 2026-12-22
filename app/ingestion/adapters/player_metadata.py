"""Read player metadata only. Authentication stays on the AniLib API host."""

import re
from urllib.parse import parse_qs, unquote, urlsplit

from bs4 import BeautifulSoup

from app.domain.genres import key as title_key
from app.ingestion.streams import Stream

SERVERS = {
    "main": "https://video1.cdnlibs.org/.%D0%B0s/",
    "secondary_1": "https://video2.cdnlibs.org/",
    "secondary_2": "https://video1.imglib.info/",
}
CVH = "https://plapi.cdnvideohub.com/api/v1/player/sv/"
RESOLUTIONS = dict(
    Tiny=144, Lowest=240, Low=360, Medium=480, High=720, FullHd=1080, Qhd=1440, **{"2k": 2048, "4k": 4096}
)


def unique(rows, anime, names, year):
    wanted = {title_key(s) for s in (anime.title_ru, anime.title_en, anime.title_jp) if s}
    matches = [
        r
        for r in rows
        if str(r.get(year)) == str(anime.year) and any(title_key(r[k]) in wanted for k in names if isinstance(r.get(k), str))
    ]
    return matches[0] if len(matches) == 1 else None


async def anilib(client, anime, number, season, token):
    if not token:
        return []
    headers = {
        "Authorization": "Bearer " + token.removeprefix("Bearer ").strip(),
        "Referer": "https://v3.animelib.org/",
    }

    async def get(path, **params):
        response = await client.get(
            "https://api.cdnlibs.org/api/" + path, params=params, headers=headers, follow_redirects=False
        )
        response.raise_for_status()
        return response.json()["data"]

    rows = await get(
        "anime",
        **{
            "q": anime.title_en or re.sub(r"\s*\[[^\]]+\]$", "", anime.title_ru),
            "fields[]": "releaseDate",
            "site_id[]": [1, 3],
        },
    )
    item = unique(
        [{**r, "year": str(r.get("releaseDate"))[:4]} for r in rows], anime, ("rus_name", "eng_name", "name"), "year"
    )
    if not item:
        return []
    episodes = await get("episodes", anime_id=item["slug_url"])
    matches = [e for e in episodes if str(e["number"]) == str(number)]
    if len(matches) != 1:
        return []
    episode = await get("episodes/" + str(int(matches[0]["id"])))
    rows = []
    for p in episode["players"]:
        if p["player"].lower() != "animelib":
            continue
        team = p.get("team") or {}
        base = SERVERS.get(p.get("video_domain"), SERVERS["main"])
        for v in (p.get("video") or {}).get("quality", []):
            href = v.get("href") or ""
            if not href.startswith("/uploads/") or not str(v.get("quality")).isdigit():
                continue
            rows.append(
                (
                    team.get("name") or "AniLib",
                    Stream(
                        number,
                        base + href.lstrip("/"),
                        str(team.get("id") or p["id"]),
                        season,
                        "mp4",
                        int(v["quality"]),
                        headers={"Referer": headers["Referer"], "User-Agent": client.headers["User-Agent"]},
                    ),
                )
            )
    return rows


async def aksor(client, url):
    video_id = urlsplit(url).path.split("/")[-1]
    response = await client.get(
        "https://player.aksor.tv/api/video/" + video_id,
        headers={"Referer": "https://old.yummyani.me/", "Accept": "application/json"},
    )
    response.raise_for_status()
    result = []
    for key, link in response.json()["qualities"].items():
        if link and link.startswith("https://") and re.fullmatch(r"q(?:360|480|720|1080|2k|4k)", key):
            quality = {"q2k": 2048, "q4k": 4096}.get(key) or int(key[1:])
            kind = "hls" if urlsplit(link).path.endswith(".m3u8") else "mp4"
            result.append(Stream(0, link, kind=kind, quality=quality))
    return result


async def cdnvideohub(client, url):
    parts = urlsplit(url)
    path = parts.path.strip("/").split("/")
    studio = parse_qs(parts.query).get("dubbing", [""])[0]
    if len(path) == 5:
        studio = unquote(path[2])
    season, episode = map(int, path[-2:]) if len(path) >= 4 else (1, 1)
    headers = {"Referer": "https://animego.me/"}
    page = await client.get(url, headers=headers, follow_redirects=False)
    page.raise_for_status()
    tag = BeautifulSoup(page.text, "html.parser").select_one("[data-title-id][data-publisher-id][data-aggregator]")
    if not tag or tag["data-title-id"] != path[1]:
        return []
    params = dict(pub=tag["data-publisher-id"], aggr=tag["data-aggregator"], id=path[1])
    playlist = await client.get(CVH + "playlist", params=params, headers=headers)
    playlist.raise_for_status()
    matches = [
        x
        for x in playlist.json()["items"]
        if (x.get("season") or 1, x.get("episode") or 1) == (season, episode) and x.get("voiceStudio") == studio
    ]
    if len(matches) != 1 or not str(matches[0].get("vkId")).isdigit():
        return []
    response = await client.get(CVH + "video/" + str(matches[0]["vkId"]), headers=headers)
    response.raise_for_status()
    sources = response.json()["sources"]
    result = []
    for key, link in sources.items():
        quality = RESOLUTIONS.get(key.removeprefix("mpeg").removesuffix("Url"))
        kind = {"hlsUrl": "hls", "dashUrl": "dash"}.get(key, "mp4" if quality else None)
        if kind and isinstance(link, str) and link.startswith("https://"):
            result.append(
                Stream(0, link, kind=kind, quality=quality, headers={"User-Agent": client.headers["User-Agent"]})
            )
    return result
