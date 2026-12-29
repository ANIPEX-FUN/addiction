from sqlalchemy import select, text

from app.domain.models import Anime, AnimeExternalId, Episode, Translation, VideoSource
from app.domain.repositories import get_anime
from app.ingestion.mirror import AnimeBundle, NormalizedAnime, NormalizedExternalId, merge_catalog, upsert_anime_bundle
from app.workers.deduplicate import reconcile

FIELDS = dict(title_ru="Наруто", title_en="Naruto", year=2002, kind="tv", episodes_total=220)


def bundle(source, value, **fields):
    return AnimeBundle(source, NormalizedAnime({**FIELDS, **fields}, [NormalizedExternalId(source, value)]))


async def test_import_identity(app):
    async with app.state.session_factory.begin() as s:
        first = await upsert_anime_bundle(s, bundle("shikimori", "20"))
        assert await upsert_anime_bundle(s, bundle("mal", "20")) == first
        assert await upsert_anime_bundle(s, bundle("anilist", "30", kind="movie")) != first
        assert await upsert_anime_bundle(s, bundle("mal", "999")) != first
        assert await upsert_anime_bundle(s, bundle("anilib", "13", episodes_total=12)) != first


async def test_redirect_and_media(app, client):
    factory = app.state.session_factory
    async with factory.begin() as s:
        a = Anime(**FIELDS, slug="main", description="one", info={"nested": {"a": 1}})
        b = Anime(**FIELDS, slug="old", description="two", info={"nested": {"b": 2}})
        s.add_all([a, b])
        await s.flush()
        for row, source in ((a, "shikimori"), (b, "mal")):
            s.add(AnimeExternalId(anime_id=row.id, source=source, external_id="20"))
            ep = Episode(anime_id=row.id, season=1, number=1, is_released=row is b)
            tr = Translation(anime_id=row.id, source="kodik", translation_id="1")
            s.add_all([ep, tr])
            await s.flush()
        s.add(
            VideoSource(
                anime_id=b.id,
                episode_id=ep.id,
                translation_id=tr.id,
                source="kodik",
                kind="embed",
                state="ready",
                stream_key=f"{b.id}:{ep.id}:{tr.id}:kodik:embed:0:x",
                url="https://example.org",
            )
        )
    assert await reconcile(factory) == (1, 0)
    assert await reconcile(factory, True) == (1, 1)
    assert await reconcile(factory, True) == (0, 0)
    async with factory() as s:
        await merge_catalog(s, b.id, "legacy")
        merged = await get_anime(s, b.id)
        assert merged.id == (await get_anime(s, "old")).id == a.id
        assert merged.info["nested"] == {"a": 1, "b": 2}
        assert await s.scalar(text("SELECT originals::text LIKE '%two%' FROM anime_redirects"))
        video = await s.scalar(select(VideoSource))
        assert video.anime_id == a.id
        assert (await s.get(Episode, video.episode_id)).is_released
        assert (await s.get(Translation, video.translation_id)).anime_id == a.id
        assert video.stream_key.startswith(f"{a.id}:{video.episode_id}:{video.translation_id}:")
    data = (await client.post("/api/v2/anime/batch", json={"ids": [b.id, a.id]})).json()
    assert len(data["items"]) == 1 and not data["missing_ids"]
