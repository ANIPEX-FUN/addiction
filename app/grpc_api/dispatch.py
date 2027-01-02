"""Bind RPC messages to application operations without HTTP or ASGI."""

from functools import lru_cache
from inspect import Parameter, signature
from typing import get_type_hints

from google.protobuf.json_format import MessageToDict, ParseDict
from pydantic import ValidationError, create_model
from pydantic_core import to_jsonable_python
from starlette.background import BackgroundTasks

from app.application import Call
from app.application.anipex import batch_revisions
from app.core.errors import AppError
from app.core.metrics import CACHE_READS_TOTAL, STALE_SERVED_TOTAL
from app.domain.freshness import ensure_utc, utcnow
from app.grpc_api.bindings import OPERATIONS

INJECTED = {"request", "session", "background", "cache", "settings"}


@lru_cache
def operations():
    """Compile per-operation validators once, retaining annotated bounds and aliases."""
    result = {}
    for name, fn in OPERATIONS.items():
        hints = get_type_hints(fn, include_extras=True)
        params = signature(fn).parameters
        fields = {
            k: (hints[k], ... if p.default is Parameter.empty else p.default)
            for k, p in params.items()
            if k not in INJECTED
        }
        model = create_model(fn.__name__ + "Input", **fields)
        result[name] = (fn, model, params.keys() & INJECTED)
    return result


def arguments(model, message):
    raw = MessageToDict(message, preserving_proto_field_name=True)
    if "body" in model.model_fields:
        raw = {"body": raw}
    if "state" in model.model_fields:
        raw.setdefault("state", {})
    if "change" in model.model_fields:
        event = message.WhichOneof("change")
        if not event:
            raise AppError(422, "validation_error", "Missing change")
        change = raw.pop(event)
        expected = "sp_" + event.removesuffix("_event")
        if change.setdefault("event", expected) != expected:
            raise AppError(422, "validation_error", "Mismatched event")
        raw["change"] = change
    try:
        return dict(model.model_validate(raw))
    except ValidationError as exc:
        field = ".".join(map(str, exc.errors(include_input=False)[0]["loc"]))
        raise AppError(422, "validation_error", f"Invalid or missing {field}") from exc


def public_key(name, message):
    # Only time-independent, public reads. Schedule depends on the current
    # minute, external aliases record demand and video availability can expire.
    if name == "CatalogService.ListAnime":
        if message.HasField("has_video"):
            return None
    elif name not in ("SearchService.SearchAnime", "AnimeService.GetAnime"):
        return None
    if message.ByteSize() <= 2048:
        return (name, message.SerializeToString(deterministic=True))
    return None


async def invoke(state, name, message, reply):
    fast = public_key(name, message)
    if fast and (entry := state.grpc_hot.get(fast)):
        marker, expires, encoded = entry
        if state.cache.current(marker) and (not expires or expires > utcnow()):
            if name == "AnimeService.GetAnime" and state.settings.poster_base_url:
                previews = BackgroundTasks()
                previews.add_task(state.poster_client.title_previews, int(message.anime_ref))
                state.grpc_background.submit(previews)
            CACHE_READS_TOTAL.labels("protobuf", "hit").inc()
            return encoded
    operation, model, injected = operations()[name]
    kwargs = arguments(model, message)
    tasks = BackgroundTasks()
    if "background" in injected:
        kwargs["background"] = tasks
    for key in injected & {"cache", "settings"}:
        kwargs[key] = getattr(state, key)
    async with state.session_factory() as session:
        call = Call(state, name)
        batch_key = None
        if name == "AnimeService.BatchGetAnime":
            revisions = await batch_revisions(session, kwargs["body"].ids)
            call.scope["revisions"] = revisions
            batch_key = (name, tuple(revisions.items()))
            if batch_key in state.grpc_hot:
                CACHE_READS_TOTAL.labels("protobuf", "hit").inc()
                return state.grpc_hot[batch_key]
        result = await operation(request=call, session=session, **kwargs)
        if result.meta and result.meta.stale:
            STALE_SERVED_TOTAL.labels(route=name).inc()
        if result.status_code == 202 and result.content.get("status") == "pending":
            reply.pending.job_id = result.content["meta"]["job_id"]
            reply.pending.retry_after_seconds = int(result.headers["Retry-After"])
        else:
            marker = call.scope.get("hot_marker")
            reusable = result.cache_hit and marker and state.cache.current(marker)
            key = batch_key or (name, marker)
            hot = state.grpc_hot
            if reusable and key in hot:
                reply = hot[key]
                CACHE_READS_TOTAL.labels("protobuf", "hit").inc()
            else:
                # orjson stores UTC as +00:00 while Pydantic emits Z. Normalize
                # envelope timestamps for byte-compatible warm and cold reads.
                content = result.content
                if result.meta is not None and "meta" in content:
                    content = {**content, "meta": result.meta.model_dump(mode="json")}
                ParseDict(to_jsonable_python(content), reply.data, ignore_unknown_fields=True)
                reply.data.SetInParent()
                if reusable or batch_key:
                    reply = reply.SerializeToString()
                    meta = result.meta
                    if reusable and fast and meta and meta.freshness in ("local", "fresh") and not meta.stale:
                        deadlines = [ensure_utc(t) for t in (meta.fresh_until, meta.stale_until) if t]
                        hot.put(fast, (marker, min(deadlines, default=None), reply), len(reply))
                    else:
                        hot.put(key, reply, len(reply))
        if session.in_transaction():
            await session.commit()
    if result.background:
        tasks.add_task(result.background)
    if tasks.tasks:
        state.grpc_background.submit(tasks)
    return reply
