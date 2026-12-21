"""Idempotent database seeder for Twiggy Genie (data/restaurants.json & data/dishes.json).

Preserves exact dataset IDs (R001..R120, D0001..D3000) using bulk upserts so remote
databases like NeonDB finish in a few round-trips instead of one query per row.
Safe to re-run multiple times.

Usage:
    cd backend && .venv/bin/python -m scripts.seed
"""

import json
import logging
from pathlib import Path
from typing import Any

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.core.config import REPO_ROOT
from app.core.database import get_session_factory
from app.core.logging import configure_logging
from app.modules.catalog.models import Dish, Restaurant

logger = logging.getLogger(__name__)

DATA_DIR = REPO_ROOT / "data"
BATCH_SIZE = 500


def load_json(path: Path) -> list[dict[str, Any]]:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def _bulk_upsert(session: Session, model: type[Any], rows: list[dict[str, Any]]) -> None:
    """Upsert rows in batches keyed by primary key `id` on Postgres or SQLite."""
    dialect = session.get_bind().dialect.name
    insert_fn = pg_insert if dialect == "postgresql" else sqlite_insert
    update_cols = [col.name for col in model.__table__.columns if col.name != "id"]

    for start in range(0, len(rows), BATCH_SIZE):
        batch = rows[start : start + BATCH_SIZE]
        stmt = insert_fn(model.__table__).values(batch)
        stmt = stmt.on_conflict_do_update(
            index_elements=["id"],
            set_={col: stmt.excluded[col] for col in update_cols},
        )
        session.execute(stmt)


def seed_catalog(session: Session, data_dir: Path = DATA_DIR) -> tuple[int, int]:
    """Bulk-upsert all restaurants and dishes preserving exact IDs."""
    restaurants_raw = load_json(data_dir / "restaurants.json")
    dishes_raw = load_json(data_dir / "dishes.json")

    restaurants = [
        {
            "id": row["id"],
            "name": row["name"],
            "city": row["city"],
            "cuisine": row["cuisine"],
            "description": row["description"],
            "lat": float(row["lat"]),
            "lng": float(row["lng"]),
            "rating": float(row["rating"]),
            "open_hours": row["open_hours"],
            "is_open": bool(row["is_open"]),
            "price_band": int(row["price_band"]),
        }
        for row in restaurants_raw
    ]
    dishes = [
        {
            "id": row["id"],
            "restaurant_id": row["restaurant_id"],
            "name": row["name"],
            "veg_type": row["veg_type"],
            "jain_friendly": bool(row["jain_friendly"]),
            "spice_level": int(row["spice_level"]),
            "allergens": [str(item).strip().lower() for item in row.get("allergens", [])],
            "price": int(row["price"]),
            "prep_minutes": int(row["prep_minutes"]),
            "rating": float(row["rating"]),
        }
        for row in dishes_raw
    ]

    _bulk_upsert(session, Restaurant, restaurants)
    _bulk_upsert(session, Dish, dishes)
    session.commit()
    return len(restaurants), len(dishes)


def main() -> None:
    configure_logging()
    session_factory = get_session_factory()
    with session_factory() as session:
        restaurant_count, dish_count = seed_catalog(session)
    logger.info("Seeded %d restaurants and %d dishes.", restaurant_count, dish_count)


if __name__ == "__main__":
    main()
