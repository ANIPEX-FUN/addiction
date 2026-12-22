from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.domain.refresh import parse_csv, pick_source, supports, sync_anime_request
from app.workers.queue import (
    DEFAULT_PRIORITY,
    PRIORITY_BACKFILL,
    PRIORITY_CATALOG,
    PRIORITY_SCHEDULE,
    PRIORITY_USER,
    SOURCE_JOB_KINDS,
    job_key_for,
    validate_job,
)


def test_job_key_is_stable_and_payload_sensitive():
    key_a = job_key_for("sync_anime", "shikimori", {"anime_id": 1, "external_id": "2"})
    key_b = job_key_for("sync_anime", "shikimori", {"external_id": "2", "anime_id": 1})
    key_c = job_key_for("sync_anime", "shikimori", {"anime_id": 2, "external_id": "2"})
    key_d = job_key_for("sync_anime", "aniliberty", {"external_id": "2", "anime_id": 1})
    assert key_a == key_b
    assert key_a != key_c
    assert key_a != key_d
    assert key_a.startswith("shikimori:sync_anime:")
    assert len(key_a) <= 200


def test_validate_job():
    validate_job("resolve_stream", "links")
    validate_job("sync_catalog", "shikimori")
    with pytest.raises(ValueError):
        validate_job("resolve_stream", "shikimori")
    with pytest.raises(ValueError):
        validate_job("sync_catalog", "unknown")
    with pytest.raises(ValueError):
        validate_job("does_not_exist", "shikimori")


def test_priority_order():
    assert PRIORITY_USER < PRIORITY_SCHEDULE < PRIORITY_CATALOG < PRIORITY_BACKFILL
    assert DEFAULT_PRIORITY["resolve_stream"] == PRIORITY_USER
    assert DEFAULT_PRIORITY["sync_schedule"] == PRIORITY_SCHEDULE
    assert DEFAULT_PRIORITY["sync_catalog"] == PRIORITY_CATALOG
    assert DEFAULT_PRIORITY["backfill"] == PRIORITY_BACKFILL
    # user-triggered refresh важнее планового каталога
    assert DEFAULT_PRIORITY["sync_anime"] < DEFAULT_PRIORITY["sync_catalog"]


def test_source_job_kinds():
    assert "resolve_stream" in SOURCE_JOB_KINDS["links"]
    assert "resolve_stream" not in SOURCE_JOB_KINDS["shikimori"]
    assert not supports("remote_search", "jutsu")
    assert not supports("sync_schedule", "jutsu")
    assert not supports("sync_catalog", "links")


def test_pick_source_prefers_supported():
    assert pick_source("sync_schedule", "animego", ("shikimori",), "shikimori") == "animego"
    assert pick_source("sync_schedule", "jutsu", ("shikimori",), "shikimori") == "shikimori"
    assert pick_source("sync_schedule", None, ("jutsu", "kodik"), "shikimori") == "kodik"
    assert pick_source("remote_search", "unknown", (), "shikimori") == "shikimori"


def test_pick_source_rejects_kind_without_any_source():
    class _FakeKinds(dict):
        pass

    with pytest.raises(ValueError):
        pick_source("no_such_kind", None, (), "shikimori")


def test_sync_anime_request_uses_preferred_external_id():
    ids = [
        SimpleNamespace(source="shikimori", external_id="40729", id_type="shikimori"),
        SimpleNamespace(source="aniliberty", external_id="123", id_type="source"),
    ]
    source, payload = sync_anime_request(7, ids, preferred_source="aniliberty")
    assert source == "aniliberty"
    assert payload == {"anime_id": 7, "external_id": "123", "id_type": "source"}

    source, payload = sync_anime_request(7, ids, preferred_source="kinopoisk")
    assert source == "shikimori"
    assert payload == {"anime_id": 7, "external_id": "40729", "id_type": "shikimori"}

    source, payload = sync_anime_request(7, [])
    assert source == "shikimori"
    assert payload == {"anime_id": 7}


def test_parse_csv():
    assert parse_csv(None) == []
    assert parse_csv(" Action, Drama ,, ") == ["Action", "Drama"]
    assert parse_csv("tv") == ["tv"]
