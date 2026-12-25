import asyncio
import json
import logging
from pathlib import Path

from sqlalchemy.dialects.postgresql import insert

from app.cache import cache
from app.config import get_settings
from app.db import engine, init_db, session_factory
from app.models import Play

logger = logging.getLogger(__name__)


def resolve_plays_path(configured: Path) -> Path:
    for candidate in (
        configured,
        Path("/app/data/plays.json"),
        Path("data/plays.json"),
        Path("../data/plays.json"),
    ):
        if candidate.exists():
            return candidate
    return configured


async def seed_plays(path: Path | None = None) -> int:
    await init_db()
    settings = get_settings()
    source = resolve_plays_path(path or settings.plays_json_path)
    records = json.loads(source.read_text(encoding="utf-8"))

    if not records:
        return 0

    rows = [
        {
            "slug": item["slug"],
            "title": item["title"],
            "category": item.get("category"),
            "category_subtitle": item.get("category_subtitle"),
            "success_rate": item.get("success_rate"),
            "success_rate_raw": item.get("success_rate_raw", ""),
            "attracts": item.get("attracts", ""),
            "requirements": item.get("requirements", ""),
            "prep_time": item.get("prep_time", ""),
            "bummers": item.get("bummers", []),
            "steps": item.get("steps", []),
            "callouts": item.get("callouts", []),
            "extra_sections": item.get("extra_sections", []),
            "footnotes": item.get("footnotes", []),
        }
        for item in records
    ]

    stmt = insert(Play).values(rows)
    upsert_stmt = stmt.on_conflict_do_update(
        index_elements=[Play.slug],
        set_={
            "title": stmt.excluded.title,
            "category": stmt.excluded.category,
            "category_subtitle": stmt.excluded.category_subtitle,
            "success_rate": stmt.excluded.success_rate,
            "success_rate_raw": stmt.excluded.success_rate_raw,
            "attracts": stmt.excluded.attracts,
            "requirements": stmt.excluded.requirements,
            "prep_time": stmt.excluded.prep_time,
            "bummers": stmt.excluded.bummers,
            "steps": stmt.excluded.steps,
            "callouts": stmt.excluded.callouts,
            "extra_sections": stmt.excluded.extra_sections,
            "footnotes": stmt.excluded.footnotes,
        },
    )

    async with session_factory() as session:
        await session.exec(upsert_stmt)
        await session.commit()

    was_connected = cache.is_connected
    if not was_connected:
        await cache.connect()
    await cache.invalidate_all()
    if not was_connected:
        await cache.close()

    return len(rows)


async def _main() -> None:
    logging.basicConfig(level=logging.INFO)
    count = await seed_plays()
    await engine.dispose()
    logger.info("Seeded %d plays into PostgreSQL.", count)


if __name__ == "__main__":
    asyncio.run(_main())
