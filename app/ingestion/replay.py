"""Fill missing metadata from recorded responses without changing freshness or URLs."""

import asyncio

import orjson
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert

from app.core.config import get_settings
from app.core.db import create_engine, create_session_factory
from app.domain.models import AnimeExternalId, RawSnapshot
from app.ingestion.adapters.aniliberty import episode_info, liberty_info
from app.ingestion.adapters.kodik import kodik_info
from app.ingestion.adapters.shikimori import shiki_info


async def replay(factory):
    async with factory() as session:
        ext = {(r.source, r.external_id): r.anime_id for r in await session.scalars(select(AnimeExternalId))}
    cursor = 2**63 - 1
    while True:
        async with factory.begin() as session:
            rows = (
                await session.execute(
                    select(RawSnapshot.id, RawSnapshot.source, RawSnapshot.payload)
                    .where(
                        RawSnapshot.id < cursor,
                        RawSnapshot.source.in_(("aniliberty", "shikimori", "kodik")),
                        RawSnapshot.operation.in_(
                            ("anime.release", "anime.detail", "detail", "catalog.list", "catalog", "catalog.releases")
                        ),
                    )
                    .order_by(RawSnapshot.id.desc())
                    .limit(32)
                )
            ).all()
            if not rows:
                break
            cursor = rows[-1].id
            patches = {}
            episodes = []
            mal = []
            for _, source, payload in rows:
                items = (
                    payload if isinstance(payload, list) else payload.get("results") or payload.get("data") or [payload]
                )
                for item in items:
                    key = ext.get((source, str(item.get("id"))))
                    if not key:
                        continue
                    if source == "shikimori":
                        info = shiki_info(item)
                        if item.get("myanimelist_id"):
                            mal.append(
                                dict(anime_id=key, source="mal", external_id=str(item["myanimelist_id"]), id_type="id")
                            )
                    elif source == "aniliberty":
                        info = liberty_info(item)
                        for ep in item.get("episodes") or []:
                            episodes.append(
                                dict(key=key, num=int(ep["ordinal"]), data=orjson.dumps(episode_info(ep)).decode())
                            )
                    else:
                        info = kodik_info(item.get("material_data") or {})
                    for k, v in info.items():
                        if v is not None:
                            patches.setdefault(key, {}).setdefault(k, v)
            if patches:
                await session.execute(
                    text(
                        "UPDATE anime SET info=CAST(:data AS jsonb) || info WHERE id=:key AND NOT info @> CAST(:data AS jsonb)"
                    ),
                    [dict(key=k, data=orjson.dumps(v).decode()) for k, v in sorted(patches.items())],
                )
            if episodes:
                await session.execute(
                    text(
                        "UPDATE episodes SET info=CAST(:data AS jsonb) || info WHERE anime_id=:key AND number=:num AND season=1 AND info='{}'"
                    ),
                    episodes,
                )
            if mal:
                await session.execute(insert(AnimeExternalId).values(mal).on_conflict_do_nothing())


async def main():
    engine = create_engine(get_settings())
    try:
        await replay(create_session_factory(engine))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
