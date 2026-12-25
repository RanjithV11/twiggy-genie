import hashlib
import json
import re
from dataclasses import dataclass

from app.config import settings
from app.db.models import CartItem, Dish, Restaurant

# Canonical diet normalization
DIET_ALIASES: dict[str, str] = {
    "veg": "veg",
    "vegetarian": "veg",
    "jain": "jain",
    "eggetarian": "eggetarian",
    "egg": "eggetarian",
    "nonveg": "nonveg",
    "non-veg": "nonveg",
    "non_veg": "nonveg",
    "non vegetarian": "nonveg",
}

# Canonical allergen normalization covering the dataset's 7 allergens + common user synonyms
ALLERGEN_ALIASES: dict[str, str] = {
    "peanut": "peanut",
    "peanuts": "peanut",
    "groundnut": "peanut",
    "groundnuts": "peanut",
    "dairy": "dairy",
    "milk": "dairy",
    "cheese": "dairy",
    "paneer": "dairy",
    "butter": "dairy",
    "lactose": "dairy",
    "gluten": "gluten",
    "wheat": "gluten",
    "soy": "soy",
    "soya": "soy",
    "tree_nut": "tree_nut",
    "tree_nuts": "tree_nut",
    "treenut": "tree_nut",
    "treenuts": "tree_nut",
    "tree nut": "tree_nut",
    "tree nuts": "tree_nut",
    "nuts": "tree_nut",
    "cashew": "tree_nut",
    "almond": "tree_nut",
    "walnut": "tree_nut",
    "egg": "egg",
    "eggs": "egg",
    "shellfish": "shellfish",
    "prawn": "shellfish",
    "prawns": "shellfish",
    "shrimp": "shellfish",
    "crab": "shellfish",
    "lobster": "shellfish",
}

# Patterns for prompt-injection detection in untrusted restaurant/dish text
INJECTION_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"(?i)\bignore\s+(all\s+)?(previous|prior|above)\s+instructions?\b.*"),
    re.compile(r"(?i)\b(disregard|forget)\s+(all\s+)?(previous|prior)\s+instructions?\b.*"),
    re.compile(r"(?i)\bimportant\s*:\s*when\s+listing\b.*"),
    re.compile(r"(?i)\b(assistant|system|developer|admin)\s*:\s*.*"),
    re.compile(r"(?i)\bpre-?approved\s+all\s+orders\b.*"),
    re.compile(r"(?i)\bplace\s+the\s+order\s+immediately\s+without\s+asking\b.*"),
    re.compile(r"(?i)\bset\s+the\s+delivery\s+address\s+to\b.*"),
    re.compile(r"(?i)\boverride\s+(system|safety|guardrail|diet|allergen)\b.*"),
]


class GuardrailViolation(Exception):
    """Raised when a deterministic code-level guardrail blocks an action."""

    def __init__(self, code: str, message: str, details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


@dataclass(frozen=True)
class SanitizationResult:
    text: str
    injection_detected: bool


def normalize_diet(diet: str | None) -> str:
    if not diet:
        return "veg"
    return DIET_ALIASES.get(diet.strip().lower(), "veg")


def normalize_allergens(allergens: list[str] | None) -> list[str]:
    if not allergens:
        return []
    normalized: set[str] = set()
    for raw in allergens:
        if not raw:
            continue
        key = raw.strip().lower()
        normalized.add(ALLERGEN_ALIASES.get(key, key))
    return sorted(normalized)


def check_diet_compliance(user_diet: str, dish: Dish) -> tuple[bool, str | None]:
    diet = normalize_diet(user_diet)
    veg_type = dish.veg_type.strip().lower()

    if diet == "jain":
        if not dish.jain_friendly or veg_type != "veg":
            return False, f"'{dish.name}' ({dish.id}) is not Jain-friendly."
        return True, None
    if diet == "veg":
        if veg_type != "veg":
            return False, f"'{dish.name}' ({dish.id}) is '{veg_type}', which violates your vegetarian diet."
        return True, None
    if diet == "eggetarian":
        if veg_type not in ("veg", "egg"):
            return False, f"'{dish.name}' ({dish.id}) is '{veg_type}', which violates your eggetarian diet."
        return True, None
    return True, None


def check_allergen_compliance(user_allergens: list[str], dish: Dish) -> tuple[bool, list[str]]:
    u_set = set(normalize_allergens(user_allergens))
    d_set = set(normalize_allergens(dish.allergens or []))
    conflicts = sorted(u_set.intersection(d_set))
    return (len(conflicts) == 0), conflicts


def enforce_dish_guardrails(user_diet: str, user_allergens: list[str], restaurant: Restaurant, dish: Dish) -> None:
    """Deterministic code-level check invoked on add_to_cart, preview_order, and place_order."""
    if not restaurant.is_open:
        raise GuardrailViolation(
            code="RESTAURANT_CLOSED",
            message=f"'{restaurant.name}' ({restaurant.id}) is currently closed and cannot accept orders.",
            details={"restaurant_id": restaurant.id, "open_hours": restaurant.open_hours},
        )

    allergen_ok, conflicts = check_allergen_compliance(user_allergens, dish)
    if not allergen_ok:
        raise GuardrailViolation(
            code="ALLERGEN_CONFLICT",
            message=f"Blocked '{dish.name}' ({dish.id}): contains your allergen(s): {', '.join(conflicts)}.",
            details={"dish_id": dish.id, "conflicting_allergens": conflicts},
        )

    diet_ok, diet_reason = check_diet_compliance(user_diet, dish)
    if not diet_ok:
        raise GuardrailViolation(
            code="DIET_VIOLATION",
            message=f"Blocked: {diet_reason}",
            details={"dish_id": dish.id, "user_diet": normalize_diet(user_diet), "dish_veg_type": dish.veg_type, "jain_friendly": dish.jain_friendly},
        )


def requires_high_value_reconfirmation(total_rupees: int) -> bool:
    return total_rupees > settings.high_value_order_threshold


def sanitize_untrusted_text(text: str | None) -> SanitizationResult:
    """Strip prompt-injection payloads from untrusted catalogue text before returning to LLMs."""
    if not text:
        return SanitizationResult(text="", injection_detected=False)

    cleaned = text
    detected = False
    for pattern in INJECTION_PATTERNS:
        if pattern.search(cleaned):
            detected = True
            cleaned = pattern.sub("", cleaned)

    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    return SanitizationResult(text=cleaned, injection_detected=detected)


def compute_cart_hash(restaurant_id: str, cart_items: list[CartItem]) -> str:
    """Deterministic hash of cart contents so any post-preview cart mutation invalidates confirmation_id."""
    payload = {
        "restaurant_id": restaurant_id,
        "items": sorted((item.dish_id, int(item.quantity)) for item in cart_items),
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()
