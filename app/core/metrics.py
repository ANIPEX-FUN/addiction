"""Prometheus-метрики API и воркеров.

Все метрики регистрируются в стандартном REGISTRY. В одном процессе может
работать либо API, либо воркер, либо scheduler, поэтому конфликтов имён нет.
"""

from __future__ import annotations

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest

# Используем отдельный реестр, чтобы тесты и повторные импорты не конфликтовали
# с дефолтным REGISTRY, и чтобы /metrics отдавал только метрики Addiction.
REGISTRY = CollectorRegistry()


def _counter(name: str, documentation: str, labels: tuple[str, ...] = ()) -> Counter:
    return Counter(name, documentation, labelnames=labels, registry=REGISTRY)


def _gauge(name: str, documentation: str, labels: tuple[str, ...] = ()) -> Gauge:
    return Gauge(name, documentation, labelnames=labels, registry=REGISTRY)


def _histogram(
    name: str,
    documentation: str,
    labels: tuple[str, ...] = (),
    buckets: tuple[float, ...] | None = None,
) -> Histogram:
    kwargs: dict[str, object] = {"labelnames": labels, "registry": REGISTRY}
    if buckets is not None:
        kwargs["buckets"] = buckets
    return Histogram(name, documentation, **kwargs)


# --- HTTP / API -----------------------------------------------------------------

HTTP_REQUESTS_TOTAL = _counter(
    "http_requests_total",
    "Total HTTP requests handled by the API",
    ("method", "route", "status"),
)
HTTP_REQUEST_DURATION_SECONDS = _histogram(
    "http_request_duration_seconds",
    "HTTP request latency in seconds",
    ("method", "route"),
    buckets=(0.005, 0.01, 0.025, 0.05, 0.075, 0.1, 0.15, 0.2, 0.3, 0.4, 0.6, 1.0, 2.0, 5.0),
)
HTTP_IN_FLIGHT_REQUESTS = _gauge(
    "http_in_flight_requests",
    "In-flight HTTP requests",
)

CACHE_READS_TOTAL = _counter(
    "cache_reads_total",
    "Cache reads by layer and result",
    ("layer", "result"),
)
CACHE_WRITES_TOTAL = _counter(
    "cache_writes_total",
    "Cache writes by layer and result",
    ("layer", "result"),
)
STALE_SERVED_TOTAL = _counter(
    "stale_served_total",
    "Responses served from stale mirror data",
    ("route",),
)
JOBS_ENQUEUED_TOTAL = _counter(
    "jobs_enqueued_total",
    "Jobs enqueued by the API",
    ("kind", "priority"),
)
PENDING_RESPONSES_TOTAL = _counter(
    "pending_responses_total",
    "202 Accepted responses returned to clients",
    ("route",),
)

DB_QUERIES_TOTAL = _counter(
    "db_queries_total",
    "Database queries executed",
    ("operation", "result"),
)
DB_QUERY_DURATION_SECONDS = _histogram(
    "db_query_duration_seconds",
    "Database query duration in seconds",
    ("operation",),
    buckets=(0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5),
)
DB_POOL_CONNECTIONS = _gauge(
    "db_pool_connections",
    "Database pool connections by state",
    ("state",),
)
DB_AVAILABLE = _gauge(
    "db_available",
    "1 if the database is reachable, else 0",
)

# Guardrail: API не должен ходить во внешние источники. Метрика обязана быть 0.
UPSTREAM_CALLS_FROM_API_TOTAL = _counter(
    "upstream_calls_from_api_total",
    "Upstream calls made from API processes (must stay 0)",
)

# --- Redis ----------------------------------------------------------------------

REDIS_AVAILABLE = _gauge(
    "redis_available",
    "1 if Redis cache is reachable, else 0",
)

# --- Workers / ingestion --------------------------------------------------------

WORKER_UP = _gauge(
    "worker_up",
    "1 if the worker process is running",
    ("source",),
)
SCHEDULER_LEADER = _gauge(
    "scheduler_leader",
    "1 if this scheduler instance holds the leader advisory lock",
)
WORKER_HANDLERS = _gauge(
    "worker_registered_handlers",
    "Number of registered job handlers in a worker process",
    ("source",),
)

UPSTREAM_REQUESTS_TOTAL = _counter(
    "upstream_requests_total",
    "Requests made to external sources",
    ("source", "operation", "result"),
)
UPSTREAM_LATENCY_SECONDS = _histogram(
    "upstream_latency_seconds",
    "External source request latency in seconds",
    ("source", "operation"),
    buckets=(0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 5.0, 10.0, 20.0, 60.0),
)
UPSTREAM_RATE_LIMIT_HITS_TOTAL = _counter(
    "upstream_rate_limit_hits_total",
    "HTTP 429/rate-limit responses from external sources",
    ("source",),
)
CIRCUIT_BREAKER_STATE = _gauge(
    "circuit_breaker_state",
    "Circuit breaker state for a source (0=closed, 1=half-open, 2=open)",
    ("source",),
)

JOBS_TOTAL = _counter(
    "jobs_total",
    "Jobs finished by workers",
    ("source", "kind", "state"),
)
JOB_DURATION_SECONDS = _histogram(
    "job_duration_seconds",
    "Job processing duration in seconds",
    ("source", "kind"),
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0),
)
QUEUE_DEPTH = _gauge(
    "queue_depth",
    "Number of queued jobs by source",
    ("source",),
)
QUEUE_AGE_SECONDS = _gauge(
    "queue_age_seconds",
    "Age in seconds of the oldest queued job by source",
    ("source",),
)
SYNC_LAST_SUCCESS_TIMESTAMP = _gauge(
    "sync_last_success_timestamp",
    "Unix timestamp of the last successful sync by source and operation",
    ("source", "operation"),
)
SNAPSHOTS_PRUNED = _counter("snapshots_pruned_total", "Expired raw snapshots removed")
RETENTION_LAST_SUCCESS = _gauge("retention_last_success_timestamp", "Last successful retention pass")
ADMISSION_TOTAL = _counter("admission_total", "Request admission decisions", ("result",))
KODIK_TOKEN_VALID = _gauge(
    "kodik_token_valid",
    "1 if the Kodik token is valid (set by worker-kodik)",
)


def render_metrics() -> bytes:
    return generate_latest(REGISTRY)


def metrics_content_type() -> str:
    from prometheus_client import CONTENT_TYPE_LATEST

    return CONTENT_TYPE_LATEST

CACHE_BYTES = _gauge("addiction_cache_payload_bytes", "Resident payload bytes", ("layer",))
CACHE_EVICTIONS = _counter("addiction_cache_evictions_total", "LRU evictions", ("layer",))
