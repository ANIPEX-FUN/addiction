from sqlalchemy import delete, select, update

from app.domain.models import Anime, AnimeExternalId, AnimeTitle, Job, SourceState
from app.ingestion.discovery import merge_result, normalize
