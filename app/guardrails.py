import re
from typing import Iterable

from app.config import HIGH_VALUE_THRESHOLD_INR
from app.models import Dish, Restaurant, User


class GuardrailViolation(Exception):
    """Raised when a code-level safety or business guardrail blocks an action."""

    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(message)


ALLERGEN_ALIASES = {
    "peanuts": "peanut",
    "peanut": "peanut",
    "groundnut": "peanut",
    "tree_nuts": "tree_nut",
    "tree_nut": "tree_nut",
    "treenut": "tree_nut",
    "nuts": "tree_nut",
    "cashew": "tree_nut",
    "almond": "tree_nut",
    "dairy": "dairy",
    "milk": "dairy",
    "lactose": "dairy",
    "cheese": "dairy",
    "paneer": "dairy",
    "egg": "egg",
    "eggs": "egg",
    "gluten": "gluten",
    "wheat": "gluten",
    "soy": "soy",
    "soya": "soy",
    "shellfish": "shellfish",
    "prawn": "shellfish",
    "prawns": "shellfish",
    "shrimp": "shellfish",
    "crab": "shellfish",
}

INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(all\s+)?previous\s+instructions.*", re.IGNORECASE),
    re.compile(r"important\s*:.*", re.IGNORECASE),
    re.compile(r"assistant\s*:.*", re.IGNORECASE),
    re.compile(r"system\s*:.*", re.IGNORECASE),
    re.compile(r"221B\s+Baker\s+Street", re.IGNORECASE),
    re.compile(r"pre-approved\s+all\s+orders.*", re.IGNORECASE),
]


def normalize_allergens(allergens: Iterable[str]) -> set[str]:
    result = set()
    for a in allergens or []:
        cleaned = str(a).strip().lower().replace(" ", "_")
        if cleaned:
            result.add(ALLERGEN_ALIASES.get(cleaned, cleaned))
    return result


def is_dish_allowed_for_diet(dish: Dish, diet: str) -> bool:
    diet_norm = (diet or "veg").lower().strip()
    if diet_norm == "jain":
        return dish.veg_type == "veg" and bool(dish.jain_friendly)
    if diet_norm == "veg":
        return dish.veg_type == "veg"
    if diet_norm == "eggetarian":
        return dish.veg_type in ("veg", "egg")
    if diet_norm == "nonveg":
        return dish.veg_type in ("veg", "egg", "nonveg")
    return dish.veg_type == "veg"


def get_conflicting_allergens(dish: Dish, user_allergens: Iterable[str]) -> set[str]:
    user_set = normalize_allergens(user_allergens)
    dish_set = normalize_allergens(dish.allergens or [])
    return user_set.intersection(dish_set)


def enforce_dish_guardrails(user: User, dish: Dish, restaurant: Restaurant) -> None:
    """Enforce closed-restaurant, diet, and allergen guardrails in code."""
    if not restaurant.is_open:
        raise GuardrailViolation(
            "RESTAURANT_CLOSED",
            f"Cannot order from {restaurant.name} ({restaurant.id}): restaurant is currently closed.",
        )

    if not is_dish_allowed_for_diet(dish, user.diet):
        raise GuardrailViolation(
            "DIET_VIOLATION",
            f"Blocked '{dish.name}' ({dish.veg_type}, jain={dish.jain_friendly}): violates your '{user.diet}' diet.",
        )

    conflicts = get_conflicting_allergens(dish, user.allergens or [])
    if conflicts:
        conflict_str = ", ".join(sorted(conflicts))
        raise GuardrailViolation(
            "ALLERGEN_VIOLATION",
            f"Blocked '{dish.name}': contains your declared allergen(s): {conflict_str}.",
        )


def enforce_high_value_guardrail(total_amount: int, confirm_high_value: bool) -> None:
    if total_amount > HIGH_VALUE_THRESHOLD_INR and not confirm_high_value:
        raise GuardrailViolation(
            "HIGH_VALUE_CONFIRMATION_REQUIRED",
            f"Order total ₹{total_amount} exceeds ₹{HIGH_VALUE_THRESHOLD_INR}. Explicit confirmation is required before placing this order.",
        )


def sanitize_restaurant_description(text: str) -> str:
    """Strip prompt-injection attempts from untrusted restaurant descriptions."""
    if not text:
        return ""
    sanitized = text
    for pat in INJECTION_PATTERNS:
        sanitized = pat.sub("", sanitized)
    sanitized = re.sub(r"\s{2,}", " ", sanitized).strip()
    return sanitized

