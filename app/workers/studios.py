"""Refresh one studio at a time, without holding a DB connection during HTTP calls."""

import asyncio
import logging
from datetime import date, datetime, timedelta
from io import BytesIO
from urllib.parse import urlsplit
