"""Replay only public title metadata from already fetched detail responses."""

import asyncio
import json
import logging
from urllib.parse import urlsplit

from sqlalchemy import select, tuple_
from sqlalchemy.exc import OperationalError

from app.domain.models import AnimeExternalId, RawSnapshot
