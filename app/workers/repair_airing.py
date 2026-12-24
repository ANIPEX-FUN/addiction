"""Reconcile catalog rows with saved profiles. Preview by default, persist with --apply."""

import argparse
import asyncio
from collections import Counter

from sqlalchemy import func, select, update

from app.core.config import get_settings
