from __future__ import annotations

from app.config import get_settings
from app.content_generation import ContentGenerator
from app.db import Database
from app.moderation_api import build_app
from app.service import AINewsService

settings = get_settings()
database = Database(settings.sqlite_path)
generator = ContentGenerator()
service = AINewsService(settings, database, generator)
app = build_app(settings=settings, service=service)
