import json
from pathlib import Path
from sqlalchemy.orm import Session

from app.config import settings
from app.db.database import Base, SessionLocal, engine
from app.db.models import Dish, Restaurant


def seed_database(db: Session, data_dir: str | None = None) -> tuple[int, int]:
    """Idempotently seed all 120 restaurants and 3,000 dishes preserving exact IDs."""
    base = Path(data_dir or settings.data_dir)
    restaurants_path = base / "restaurants.json"
    dishes_path = base / "dishes.json"

    existing_restaurants = db.query(Restaurant).count()
    existing_dishes = db.query(Dish).count()
    if existing_restaurants >= 120 and existing_dishes >= 3000:
        return existing_restaurants, existing_dishes

    with restaurants_path.open("r", encoding="utf-8") as f:
        restaurants_data = json.load(f)
    with dishes_path.open("r", encoding="utf-8") as f:
        dishes_data = json.load(f)

    existing_r_ids = {r[0] for r in db.query(Restaurant.id).all()}
    new_restaurants = [
        Restaurant(
            id=r["id"],
            name=r["name"],
            city=r["city"],
            cuisine=r["cuisine"],
            description=r.get("description", ""),
            lat=float(r["lat"]),
            lng=float(r["lng"]),
            rating=float(r["rating"]),
            open_hours=r["open_hours"],
            is_open=bool(r["is_open"]),
            price_band=int(r["price_band"]),
        )
        for r in restaurants_data
        if r["id"] not in existing_r_ids
    ]
    if new_restaurants:
        db.bulk_save_objects(new_restaurants)
        db.flush()

    existing_d_ids = {d[0] for d in db.query(Dish.id).all()}
    new_dishes = [
        Dish(
            id=d["id"],
            restaurant_id=d["restaurant_id"],
            name=d["name"],
            veg_type=d["veg_type"],
            jain_friendly=bool(d["jain_friendly"]),
            spice_level=int(d["spice_level"]),
            allergens=[a.lower().strip() for a in (d.get("allergens") or [])],
            price=int(d["price"]),
            prep_minutes=int(d["prep_minutes"]),
            rating=float(d["rating"]),
        )
        for d in dishes_data
        if d["id"] not in existing_d_ids
    ]
    if new_dishes:
        db.bulk_save_objects(new_dishes)

    db.commit()
    return db.query(Restaurant).count(), db.query(Dish).count()


def init_and_seed() -> tuple[int, int]:
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        return seed_database(db)
    finally:
        db.close()


if __name__ == "__main__":
    r_count, d_count = init_and_seed()
    print(f"Seeded {r_count} restaurants and {d_count} dishes.")
