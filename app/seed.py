import json
from sqlalchemy.orm import Session

from app.config import DATASET_DIR, CITY_CENTERS
from app.models import Dish, Restaurant, User
from app.auth import hash_password


def seed_database(db: Session) -> dict[str, int]:
    """Seed restaurants, dishes, and a demo user idempotently from the dataset."""
    existing_restaurants = db.query(Restaurant).count()
    existing_dishes = db.query(Dish).count()

    added_restaurants = 0
    added_dishes = 0

    if existing_restaurants == 0:
        restaurants_path = DATASET_DIR / "restaurants.json"
        with open(restaurants_path, "r", encoding="utf-8") as f:
            restaurants_data = json.load(f)
        for r in restaurants_data:
            db.add(
                Restaurant(
                    id=r["id"],
                    name=r["name"],
                    city=r["city"],
                    cuisine=r["cuisine"],
                    description=r.get("description", ""),
                    lat=float(r["lat"]),
                    lng=float(r["lng"]),
                    rating=float(r["rating"]),
                    open_hours=r.get("open_hours", "10:00-23:00"),
                    is_open=bool(r.get("is_open", True)),
                    price_band=int(r.get("price_band", 2)),
                )
            )
            added_restaurants += 1
        db.commit()

    if existing_dishes == 0:
        dishes_path = DATASET_DIR / "dishes.json"
        with open(dishes_path, "r", encoding="utf-8") as f:
            dishes_data = json.load(f)
        for d in dishes_data:
            db.add(
                Dish(
                    id=d["id"],
                    restaurant_id=d["restaurant_id"],
                    name=d["name"],
                    veg_type=d["veg_type"],
                    jain_friendly=bool(d.get("jain_friendly", False)),
                    spice_level=int(d.get("spice_level", 2)),
                    allergens=list(d.get("allergens", [])),
                    price=int(d["price"]),
                    prep_minutes=int(d["prep_minutes"]),
                    rating=float(d["rating"]),
                )
            )
            added_dishes += 1
        db.commit()

    # Seed default demo user for quick UI testing
    demo_email = "demo@twiggy.in"
    if not db.query(User).filter(User.email == demo_email).first():
        lat, lng = CITY_CENTERS["Bengaluru"]
        db.add(
            User(
                id="user_demo_01",
                email=demo_email,
                name="Aniket (Demo)",
                password_hash=hash_password("twiggy123"),
                city="Bengaluru",
                address="Indiranagar 100ft Rd, Bengaluru",
                lat=lat,
                lng=lng,
                diet="veg",
                allergens=["peanut"],
                budget=500,
            )
        )
        db.commit()

    return {"restaurants_added": added_restaurants, "dishes_added": added_dishes}

