from io import BytesIO

import httpx
from PIL import Image
from sqlalchemy import update

from app.domain.models import Anime, Studio
