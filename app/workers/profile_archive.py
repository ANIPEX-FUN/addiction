"""Replay only public title metadata from already fetched detail responses."""

import asyncio
import json
import logging
from urllib.parse import urlsplit

from sqlalchemy import select, tuple_
