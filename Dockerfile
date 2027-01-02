FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml ./
RUN python -c "import tomllib; print(*tomllib.load(open('pyproject.toml','rb'))['project']['dependencies'], sep=chr(10))" > /tmp/deps.txt \
    && pip install -r /tmp/deps.txt
COPY app ./app
COPY alembic ./alembic
COPY alembic.ini ./

RUN pip install --no-deps .

FROM runtime AS previews
RUN pip install ".[previews]"

FROM runtime AS test
RUN pip install ".[dev]"
COPY tests ./tests
CMD ["python", "-m", "pytest", "-q"]

FROM runtime AS production
EXPOSE 8000 50051

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
