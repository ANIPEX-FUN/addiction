"""Kodik metadata API. Credentials only travel in POST bodies."""

from collections import defaultdict
from dataclasses import replace
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from cryptography.fernet import Fernet, InvalidToken

from app.core.metrics import KODIK_TOKEN_VALID
from app.ingestion.adapters._helpers import clean_int, parse_datetime
from app.ingestion.contracts import InvalidPayloadError, UpstreamError
from app.ingestion.mirror import (
    AnimeBundle,
    NormalizedAnime,
    NormalizedEpisode,
    NormalizedExternalId,
    NormalizedScheduleEntry,
    NormalizedTitle,
    NormalizedTranslation,
)
from app.ingestion.resilience import ResilientClient
from app.ingestion.streams import episode_media


class TokenRejected(InvalidPayloadError):
    pass


class TokenManager:
    def __init__(self, settings):
        self.settings = settings

    def cipher(self):
        return Fernet(self.settings.secret_key.encode()) if self.settings.secret_key else None

    def read(self, state):
        token = self.settings.kodik_token.strip()
        if self.settings.kodik_token_file:
            token = Path(self.settings.kodik_token_file).read_text(encoding="utf-8-sig").strip()
        if not token and state.token and self.settings.secret_key:
            try:
                token = self.cipher().decrypt(state.token.encode()).decode()
            except InvalidToken as exc:
                raise TokenRejected("Cannot decrypt stored Kodik token") from exc
        if not token:
            raise TokenRejected("Kodik token is not configured")
        return token

    def save(self, state, token, now):
        cipher = self.cipher()
        if cipher:
            state.token = cipher.encrypt(token.encode()).decode()
        state.token_checked_at = now
        KODIK_TOKEN_VALID.set(1)


class KodikAdapter(ResilientClient):
    def __init__(self, token, **kwargs):
        super().__init__(source="kodik", base_url="https://kodik-api.com", **kwargs)
        self.token = token

    async def call(self, endpoint, operation, **params):
        data = {"types": "anime,anime-serial", "limit": 50, "with_material_data": "true", **params}
        result = await self.request_json(
            "POST",
            "/" + endpoint,
            operation=operation,
            form={**data, "token": self.token},
            params_for_hash=data,
            secret=self.token,
        )
        body = result.payload
        if not isinstance(body, dict):
            raise InvalidPayloadError("Malformed Kodik response")
        if "error" in body:
            if (
                "token" in str(body["error"]).lower()
                or "токен" in str(body["error"]).lower()
                or operation == "validate"
            ):
                raise TokenRejected("Kodik rejected token")
            raise UpstreamError("Kodik API rejected request")
        if not isinstance(body.get("results"), list):
            raise InvalidPayloadError("Kodik results missing")
        return result

    async def validate(self):
        return await self.call("list", "validate", limit=1)

    async def fetch_anime(self, external_id):
        key = "shikimori_id" if str(external_id).isdigit() else "id"
        params = {key: external_id, "with_seasons": "true", "with_episodes": "true"}
        return await self._pages("search", "detail", **params)

    async def _pages(self, endpoint, operation, **params):
        result = page = await self.call(endpoint, operation, **params)
        items = list(page.payload["results"])
        snapshots = list(page.snapshots)
        seen = set()
        while page.payload.get("next_page"):
            cursor = next_cursor(page.payload)
            if not cursor or cursor in seen:
                raise InvalidPayloadError("Invalid Kodik pagination cursor")
            seen.add(cursor)
            page = await self.call(endpoint, operation, **params, next=cursor)
            items.extend(page.payload["results"])
            snapshots.extend(page.snapshots)
        return replace(result, payload={**result.payload, "results": items}, snapshots=snapshots)

    async def search(self, query, **filters):
        return await self.call("search", "search", title=query)

    async def schedule(self):
        return await self._pages("list", "schedule", anime_status="ongoing", types="anime-serial", limit=100)

    async def catalog(self, cursor=None):
        return await self.call("list", "catalog", **({"next": cursor} if cursor else {}))


def next_cursor(payload):
    # Never follow a returned URL or put its token in the job.
    return parse_qs(urlsplit(payload.get("next_page") or "").query).get("next", [None])[0]


def normalize(payload, detail=False):
    groups = defaultdict(list)
    for item in payload["results"]:
        groups[str(item.get("shikimori_id") or item["id"])].append(item)
    bundles = []
    for key, items in groups.items():
        first = items[0]
        data = first.get("material_data") or {}
        title = first["title"]
        fields = dict(
            info={**kodik_info(data), **kodik_ids(items)},
            title_ru=title,
            title_en=first.get("title_orig"),
            year=clean_int(first.get("year")),
            episodes_total=clean_int(data.get("episodes_total")),
            description=data.get("anime_description"),
            poster_url=data.get("anime_poster_url"),
            genres=data.get("anime_genres"),
            studios=data.get("anime_studios"),
            kind=data.get("anime_kind"),
            status=data.get("anime_status"),
        )
        ids = [NormalizedExternalId("kodik", str(v["id"])) for v in items]
        if first.get("shikimori_id"):
            ids.append(NormalizedExternalId("shikimori", key))
        bundle = AnimeBundle(
            "kodik", NormalizedAnime(fields, ids, [NormalizedTitle(title)]), replace_translations=False
        )
        at = parse_datetime(data.get("next_episode_at"))
        if at:
            bundle.schedule_entries.append(
                NormalizedScheduleEntry(key, title, at, (clean_int(data.get("episodes_aired")) or 0) + 1)
            )
        if detail:
            translations = {}
            episodes = set()
            for item in items:
                tr = item.get("translation") or {}
                tid = str(tr.get("id") or item["id"])
                translations[tid] = NormalizedTranslation(
                    tid, tr.get("title"), tr.get("type"), "kodik", 1, clean_int(item.get("last_episode"))
                )
                seasons = item.get("seasons") or {}
                if not seasons and item.get("type") == "anime":
                    seasons = {"1": {"episodes": {"1": item}}}
                for season, info in seasons.items():
                    for episode, video in (info.get("episodes") or {}).items():
                        if not str(episode).isdigit() or not str(season).isdigit():
                            continue
                        number = int(episode)
                        episodes.add((int(season), number))
                        url = video.get("link") if isinstance(video, dict) else video
                        bundle.streams.extend(episode_media(number, int(season), tid, video, link=url))
            bundle.translations = list(translations.values())
            bundle.episodes = [NormalizedEpisode(n, season=s, is_released=True) for s, n in sorted(episodes)]
        bundles.append(bundle)
    return bundles


def kodik_ids(items):
    ids = {}
    for key in ("kinopoisk_id", "imdb_id"):
        values = {str(v[key]) for v in items if v.get(key)}
        if len(values) == 1:
            ids[key] = values.pop()
    return ids


def kodik_info(data):
    countries = data.get("countries") or []
    return {
        "country": countries[0] if countries else None,
        "kodik_aired": clean_int(data.get("episodes_aired")),
        "votes_kinopoisk": data.get("kinopoisk_votes"),
        "score_kinopoisk": data.get("kinopoisk_rating"),
        "kodik_screenshots": data.get("screenshots"),
    }
