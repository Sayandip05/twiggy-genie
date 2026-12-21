"""Idempotent database seeder for Twiggy Genie (data/restaurants.json & data/dishes.json).

Preserves exact dataset IDs (R001..R120, D0001..D3000). Safe to re-run multiple times.
Usage:
    cd backend && .venv/bin/python -m scripts.seed
"""

import json
import logging
from pathlib import Path

from sqlalchemy.orm import Session

from app.core.config import REPO_ROOT
from app.core.database import get_session_factory
from app.core.logging import configure_logging
from app.modules.catalog.models import Dish, Restaurant

logger = logging.getLogger(__name__)

DATA_DIR = REPO_ROOT / "data"


def load_json(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def seed_catalog(session: Session, data_dir: Path = DATA_DIR) -> tuple[int, int]:
    """Upsert all restaurants and dishes preserving exact IDs. Returns (restaurants, dishes)."""
    restaurants_data = load_json(data_dir / "restaurants.json")
    dishes_data = load_json(data_dir / "dishes.json")

    for row in restaurants_data:
        session.merge(
            Restaurant(
                id=row["id"],
                name=row["name"],
                city=row["city"],
                cuisine=row["cuisine"],
                description=row["description"],
                lat=float(row["lat"]),
                lng=float(row["lng"]),
                rating=float(row["rating"]),
                open_hours=row["open_hours"],
                is_open=bool(row["is_open"]),
                price_band=int(row["price_band"]),
            )
        )

    # Flush restaurants first so dish foreign keys always exist.
    session.flush()

    for row in dishes_data:
        allergens = [str(item).strip().lower() for item in row.get("allergens", [])]
        session.merge(
            Dish(
                id=row["id"],
                restaurant_id=row["restaurant_id"],
                name=row["name"],
                veg_type=row["veg_type"],
                jain_friendly=bool(row["jain_friendly"]),
                spice_level=int(row["spice_level"]),
                allergens=allergens,
                price=int(row["price"]),
                prep_minutes=int(row["prep_minutes"]),
                rating=float(row["rating"]),
            )
        )

    session.commit()
    return len(restaurants_data), len(dishes_data)


def main() -> None:
    configure_logging()
    session_factory = get_session_factory()
    with session_factory() as session:
        restaurant_count, dish_count = seed_catalog(session)
    logger.info("Seeded %d restaurants and %d dishes.", restaurant_count, dish_count)


if __name__ == "__main__":
    main()
