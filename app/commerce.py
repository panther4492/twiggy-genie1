import asyncio
import math
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.config import (
    CITY_CENTERS,
    CONFIRMATION_TTL_SECONDS,
    HIGH_VALUE_THRESHOLD_INR,
    ORDER_LIFECYCLE,
)
from app.database import SessionLocal
from app.guardrails import (
    GuardrailViolation,
    enforce_dish_guardrails,
    enforce_high_value_guardrail,
    get_conflicting_allergens,
    is_dish_allowed_for_diet,
    sanitize_restaurant_description,
)
from app.models import CartItem, ConfirmationToken, Dish, Order, Restaurant, User


# In-memory pub/sub for SSE order status updates (G3)
_order_subscribers: dict[str, list[asyncio.Queue]] = {}


def subscribe_order_events(order_id: str) -> asyncio.Queue:
    q: asyncio.Queue = asyncio.Queue()
    _order_subscribers.setdefault(order_id, []).append(q)
    return q


def unsubscribe_order_events(order_id: str, q: asyncio.Queue) -> None:
    if order_id in _order_subscribers:
        _order_subscribers[order_id] = [x for x in _order_subscribers[order_id] if x is not q]
        if not _order_subscribers[order_id]:
            _order_subscribers.pop(order_id, None)


async def _publish_order_event(order_id: str, payload: dict[str, Any]) -> None:
    for q in list(_order_subscribers.get(order_id, [])):
        await q.put(payload)


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return round(2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a)), 2)


def get_user_coords(user: User) -> tuple[float, float]:
    if user.lat is not None and user.lng is not None:
        return user.lat, user.lng
    return CITY_CENTERS.get(user.city, CITY_CENTERS["Bengaluru"])


def calculate_travel_minutes(user: User, restaurant: Restaurant) -> tuple[float, int]:
    ulat, ulng = get_user_coords(user)
    dist = haversine_km(ulat, ulng, restaurant.lat, restaurant.lng)
    # Urban delivery speed ~25 km/h -> ~2.4 min per km, minimum 4 min
    travel_mins = max(4, min(45, round(dist * 2.4)))
    return dist, travel_mins


def calculate_dish_eta(user: User, restaurant: Restaurant, dish: Dish) -> int:
    _, travel_mins = calculate_travel_minutes(user, restaurant)
    return int(dish.prep_minutes) + travel_mins


def search_restaurants(
    db: Session,
    user: User,
    city: Optional[str] = None,
    cuisine: Optional[str] = None,
    query: Optional[str] = None,
    min_rating: Optional[float] = None,
    max_price_band: Optional[int] = None,
    max_eta_minutes: Optional[int] = None,
    only_open: bool = True,
    limit: int = 12,
) -> list[dict[str, Any]]:
    target_city = (city or user.city or "Bengaluru").strip()
    q = db.query(Restaurant).filter(Restaurant.city.ilike(target_city))

    if only_open:
        q = q.filter(Restaurant.is_open.is_(True))
    if cuisine:
        q = q.filter(Restaurant.cuisine.ilike(f"%{cuisine.strip()}%"))
    if min_rating is not None:
        q = q.filter(Restaurant.rating >= min_rating)
    if max_price_band is not None:
        q = q.filter(Restaurant.price_band <= max_price_band)

    restaurants = q.all()
    query_norm = query.strip().lower() if query else None

    results = []
    for r in restaurants:
        dist_km, travel_mins = calculate_travel_minutes(user, r)
        # Use min prep time of safe dishes or default 15 mins
        dishes = db.query(Dish).filter(Dish.restaurant_id == r.id).all()
        safe_dishes = [
            d
            for d in dishes
            if is_dish_allowed_for_diet(d, user.diet)
            and not get_conflicting_allergens(d, user.allergens or [])
        ]
        if query_norm:
            matches_rest = (
                query_norm in r.name.lower()
                or query_norm in r.cuisine.lower()
            )
            matches_dish = any(query_norm in d.name.lower() for d in safe_dishes)
            if not matches_rest and not matches_dish:
                continue

        min_prep = min((d.prep_minutes for d in safe_dishes), default=15)
        eta_minutes = min_prep + travel_mins
        if max_eta_minutes is not None and eta_minutes > max_eta_minutes:
            continue

        results.append(
            {
                "id": r.id,
                "name": r.name,
                "city": r.city,
                "cuisine": r.cuisine,
                "description": sanitize_restaurant_description(r.description),
                "rating": r.rating,
                "open_hours": r.open_hours,
                "is_open": r.is_open,
                "price_band": r.price_band,
                "distance_km": dist_km,
                "eta_minutes": eta_minutes,
                "matching_safe_dishes_count": len(safe_dishes),
            }
        )

    results.sort(key=lambda x: (-x["rating"], x["eta_minutes"]))
    return results[:limit]


def get_menu(
    db: Session,
    user: User,
    restaurant_id: str,
    max_price: Optional[int] = None,
    min_spice: Optional[int] = None,
    max_spice: Optional[int] = None,
    max_eta_minutes: Optional[int] = None,
    safe_only: bool = False,
    query: Optional[str] = None,
) -> dict[str, Any]:
    restaurant = db.query(Restaurant).filter(Restaurant.id == restaurant_id).first()
    if not restaurant:
        raise ValueError(f"Restaurant '{restaurant_id}' not found.")

    dist_km, travel_mins = calculate_travel_minutes(user, restaurant)
    dishes = db.query(Dish).filter(Dish.restaurant_id == restaurant_id).all()
    q_norm = query.strip().lower() if query else None

    menu_items = []
    for d in dishes:
        if max_price is not None and d.price > max_price:
            continue
        if min_spice is not None and d.spice_level < min_spice:
            continue
        if max_spice is not None and d.spice_level > max_spice:
            continue
        if q_norm and q_norm not in d.name.lower():
            continue

        eta = int(d.prep_minutes) + travel_mins
        if max_eta_minutes is not None and eta > max_eta_minutes:
            continue

        diet_ok = is_dish_allowed_for_diet(d, user.diet)
        conflicts = sorted(get_conflicting_allergens(d, user.allergens or []))
        is_safe = diet_ok and len(conflicts) == 0

        if safe_only and not is_safe:
            continue

        menu_items.append(
            {
                "id": d.id,
                "restaurant_id": d.restaurant_id,
                "name": d.name,
                "veg_type": d.veg_type,
                "jain_friendly": d.jain_friendly,
                "spice_level": d.spice_level,
                "allergens": d.allergens or [],
                "price": d.price,
                "prep_minutes": d.prep_minutes,
                "eta_minutes": eta,
                "rating": d.rating,
                "safe_for_user": is_safe,
                "safety_reason": (
                    None
                    if is_safe
                    else (
                        f"Allergen conflict: {', '.join(conflicts)}"
                        if conflicts
                        else f"Incompatible with {user.diet} diet"
                    )
                ),
            }
        )

    menu_items.sort(key=lambda x: (not x["safe_for_user"], -x["rating"], x["price"]))
    return {
        "restaurant": {
            "id": restaurant.id,
            "name": restaurant.name,
            "city": restaurant.city,
            "cuisine": restaurant.cuisine,
            "description": sanitize_restaurant_description(restaurant.description),
            "rating": restaurant.rating,
            "is_open": restaurant.is_open,
            "open_hours": restaurant.open_hours,
            "distance_km": dist_km,
            "travel_minutes": travel_mins,
        },
        "dishes": menu_items,
    }


def view_cart(db: Session, user: User) -> dict[str, Any]:
    rows = (
        db.query(CartItem, Dish, Restaurant)
        .join(Dish, CartItem.dish_id == Dish.id)
        .join(Restaurant, Dish.restaurant_id == Restaurant.id)
        .filter(CartItem.user_id == user.id)
        .all()
    )
    items = []
    total_amount = 0
    item_count = 0
    rest_id = None
    rest_name = None
    max_eta = 0

    for ci, dish, rest in rows:
        rest_id = rest.id
        rest_name = rest.name
        line_total = dish.price * ci.quantity
        total_amount += line_total
        item_count += ci.quantity
        max_eta = max(max_eta, calculate_dish_eta(user, rest, dish))
        items.append(
            {
                "dish_id": dish.id,
                "dish_name": dish.name,
                "restaurant_id": rest.id,
                "restaurant_name": rest.name,
                "veg_type": dish.veg_type,
                "jain_friendly": dish.jain_friendly,
                "allergens": dish.allergens or [],
                "unit_price": dish.price,
                "quantity": ci.quantity,
                "line_total": line_total,
            }
        )

    return {
        "items": items,
        "total_amount": total_amount,
        "item_count": item_count,
        "restaurant_id": rest_id,
        "restaurant_name": rest_name,
        "eta_minutes": max_eta if items else None,
    }


def add_to_cart(
    db: Session,
    user: User,
    dish_id: str,
    quantity: int = 1,
    replace_if_different_restaurant: bool = False,
) -> dict[str, Any]:
    if quantity < 1 or quantity > 50:
        raise ValueError("Quantity must be between 1 and 50.")

    dish = db.query(Dish).filter(Dish.id == dish_id).first()
    if not dish:
        raise ValueError(f"Dish '{dish_id}' not found.")

    restaurant = db.query(Restaurant).filter(Restaurant.id == dish.restaurant_id).first()
    if not restaurant:
        raise ValueError(f"Restaurant for dish '{dish_id}' not found.")

    # Code-level safety guardrails (M5)
    enforce_dish_guardrails(user, dish, restaurant)

    # Check single-restaurant cart constraint
    existing_items = (
        db.query(CartItem, Dish)
        .join(Dish, CartItem.dish_id == Dish.id)
        .filter(CartItem.user_id == user.id)
        .all()
    )
    if existing_items:
        existing_rest_id = existing_items[0][1].restaurant_id
        if existing_rest_id != restaurant.id:
            if replace_if_different_restaurant:
                db.query(CartItem).filter(CartItem.user_id == user.id).delete()
                db.flush()
            else:
                raise GuardrailViolation(
                    "MIXED_RESTAURANT_CART",
                    f"Cart already contains items from restaurant {existing_rest_id}. Clear cart or set replace_if_different_restaurant=true.",
                )

    existing_line = (
        db.query(CartItem)
        .filter(CartItem.user_id == user.id, CartItem.dish_id == dish.id)
        .first()
    )
    if existing_line:
        existing_line.quantity += quantity
    else:
        db.add(CartItem(user_id=user.id, dish_id=dish.id, quantity=quantity))

    db.commit()
    return view_cart(db, user)


def update_cart_item(db: Session, user: User, dish_id: str, quantity: int) -> dict[str, Any]:
    line = (
        db.query(CartItem)
        .filter(CartItem.user_id == user.id, CartItem.dish_id == dish_id)
        .first()
    )
    if not line:
        raise ValueError(f"Dish '{dish_id}' is not in your cart.")
    if quantity <= 0:
        db.delete(line)
    else:
        line.quantity = quantity
    db.commit()
    return view_cart(db, user)


def clear_cart(db: Session, user: User) -> dict[str, Any]:
    db.query(CartItem).filter(CartItem.user_id == user.id).delete()
    db.commit()
    return view_cart(db, user)


def preview_order(db: Session, user: User) -> dict[str, Any]:
    cart = view_cart(db, user)
    if not cart["items"]:
        raise ValueError("Your cart is empty. Add items before previewing an order.")

    # Re-validate every item against current guardrails
    for item in cart["items"]:
        dish = db.query(Dish).filter(Dish.id == item["dish_id"]).first()
        rest = db.query(Restaurant).filter(Restaurant.id == item["restaurant_id"]).first()
        if not dish or not rest:
            raise ValueError("Cart contains invalid item.")
        enforce_dish_guardrails(user, dish, rest)

    total_amount = cart["total_amount"]
    requires_high_value = total_amount > HIGH_VALUE_THRESHOLD_INR
    expires_at = datetime.now(timezone.utc) + timedelta(seconds=CONFIRMATION_TTL_SECONDS)
    conf_id = f"conf_{uuid.uuid4().hex[:16]}"

    token = ConfirmationToken(
        id=conf_id,
        user_id=user.id,
        restaurant_id=cart["restaurant_id"],
        total_amount=total_amount,
        items_snapshot=cart["items"],
        requires_high_value_ack=requires_high_value,
        expires_at=expires_at,
        used=False,
    )
    db.add(token)
    db.commit()

    return {
        "confirmation_id": conf_id,
        "expires_at": expires_at.isoformat(),
        "total_amount": total_amount,
        "requires_high_value_confirmation": requires_high_value,
        "high_value_message": (
            f"Total ₹{total_amount} exceeds ₹{HIGH_VALUE_THRESHOLD_INR}. Confirm explicitly with confirm_high_value=true."
            if requires_high_value
            else None
        ),
        "delivery_address": user.address,
        "eta_minutes": cart["eta_minutes"],
        "restaurant_id": cart["restaurant_id"],
        "restaurant_name": cart["restaurant_name"],
        "items": cart["items"],
    }


async def _simulate_order_lifecycle(order_id: str) -> None:
    """Advance order through PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY -> DELIVERED."""
    delays = [2.5, 4.0, 5.0, 6.0]
    for idx, delay in enumerate(delays):
        await asyncio.sleep(delay)
        next_status = ORDER_LIFECYCLE[idx + 1]
        db = SessionLocal()
        try:
            order = db.query(Order).filter(Order.id == order_id).first()
            if not order or order.status == "CANCELLED":
                return
            order.status = next_status
            db.commit()
            await _publish_order_event(
                order_id,
                {
                    "order_id": order.id,
                    "status": order.status,
                    "eta_minutes": order.eta_minutes,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                },
            )
        finally:
            db.close()


def _schedule_simulator(order_id: str) -> None:
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(_simulate_order_lifecycle(order_id))
    except RuntimeError:
        # No running event loop (e.g. sync unit test)
        pass


def place_order(
    db: Session,
    user: User,
    confirmation_id: str,
    confirm_high_value: bool = False,
) -> dict[str, Any]:
    if not confirmation_id:
        raise GuardrailViolation(
            "CONFIRMATION_REQUIRED",
            "place_order requires a valid confirmation_id from preview_order.",
        )

    token = (
        db.query(ConfirmationToken)
        .filter(
            ConfirmationToken.id == confirmation_id,
            ConfirmationToken.user_id == user.id,
        )
        .first()
    )
    if not token:
        raise GuardrailViolation(
            "INVALID_CONFIRMATION",
            "Invalid confirmation_id. Call preview_order first.",
        )
    if token.used:
        raise GuardrailViolation(
            "CONFIRMATION_ALREADY_USED",
            "This confirmation_id has already been used. Call preview_order for a new one.",
        )

    now = datetime.now(timezone.utc)
    exp = token.expires_at
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)
    if exp < now:
        raise GuardrailViolation(
            "CONFIRMATION_EXPIRED",
            "This confirmation_id has expired. Call preview_order again.",
        )

    # Enforce high-value > ₹2,000 guardrail
    enforce_high_value_guardrail(token.total_amount, confirm_high_value)

    # Re-validate current cart items and restaurant open status
    cart = view_cart(db, user)
    if not cart["items"]:
        raise ValueError("Cart is empty.")

    for item in cart["items"]:
        dish = db.query(Dish).filter(Dish.id == item["dish_id"]).first()
        rest = db.query(Restaurant).filter(Restaurant.id == item["restaurant_id"]).first()
        enforce_dish_guardrails(user, dish, rest)

    token.used = True
    order_id = f"ord_{uuid.uuid4().hex[:10].upper()}"
    order = Order(
        id=order_id,
        user_id=user.id,
        restaurant_id=cart["restaurant_id"],
        restaurant_name=cart["restaurant_name"],
        status="PLACED",
        total_amount=cart["total_amount"],
        eta_minutes=cart["eta_minutes"],
        delivery_address=user.address,
        items_json=cart["items"],
    )
    db.add(order)
    db.query(CartItem).filter(CartItem.user_id == user.id).delete()
    db.commit()
    db.refresh(order)

    _schedule_simulator(order.id)

    return {
        "order_id": order.id,
        "status": order.status,
        "restaurant_id": order.restaurant_id,
        "restaurant_name": order.restaurant_name,
        "total_amount": order.total_amount,
        "eta_minutes": order.eta_minutes,
        "delivery_address": order.delivery_address,
        "items": order.items_json,
        "created_at": order.created_at.isoformat() if order.created_at else now.isoformat(),
    }


def track_order(db: Session, user: User, order_id: str) -> dict[str, Any]:
    order = (
        db.query(Order)
        .filter(Order.id == order_id, Order.user_id == user.id)
        .first()
    )
    if not order:
        raise ValueError(f"Order '{order_id}' not found.")
    return {
        "order_id": order.id,
        "status": order.status,
        "restaurant_id": order.restaurant_id,
        "restaurant_name": order.restaurant_name,
        "total_amount": order.total_amount,
        "eta_minutes": order.eta_minutes,
        "delivery_address": order.delivery_address,
        "items": order.items_json,
        "created_at": order.created_at.isoformat() if order.created_at else "",
    }


def list_orders(db: Session, user: User, limit: int = 10) -> list[dict[str, Any]]:
    orders = (
        db.query(Order)
        .filter(Order.user_id == user.id)
        .order_by(Order.created_at.desc())
        .limit(limit)
        .all()
    )
    return [
        {
            "order_id": o.id,
            "status": o.status,
            "restaurant_id": o.restaurant_id,
            "restaurant_name": o.restaurant_name,
            "total_amount": o.total_amount,
            "eta_minutes": o.eta_minutes,
            "delivery_address": o.delivery_address,
            "items": o.items_json,
            "created_at": o.created_at.isoformat() if o.created_at else "",
        }
        for o in orders
    ]


def cancel_order(db: Session, user: User, order_id: str) -> dict[str, Any]:
    order = (
        db.query(Order)
        .filter(Order.id == order_id, Order.user_id == user.id)
        .first()
    )
    if not order:
        raise ValueError(f"Order '{order_id}' not found.")
    if order.status in ("OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"):
        raise GuardrailViolation(
            "CANNOT_CANCEL",
            f"Order {order_id} cannot be cancelled because its status is '{order.status}'.",
        )
    order.status = "CANCELLED"
    db.commit()
    return {
        "order_id": order.id,
        "status": order.status,
        "message": f"Order {order.id} has been cancelled.",
    }

