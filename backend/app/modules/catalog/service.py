"""Catalog search, menu filtering, and distance-based ETA calculation."""

import difflib
import math
import re
from collections import defaultdict

from sqlalchemy.orm import Session

from app.core.errors import NotFoundError
from app.modules.auth.models import User
from app.modules.auth.service import default_coords_for_city
from app.modules.catalog import repository
from app.modules.catalog.models import Dish, Restaurant
from app.modules.catalog.schemas import (
    DishOut,
    DishPreview,
    MenuResponse,
    RestaurantDetail,
    RestaurantSummary,
    SearchFilters,
)
from app.modules.safety.service import (
    check_allergens,
    check_diet,
    normalize_allergens,
    sanitize_untrusted_text,
)

# Average city delivery speed (km/h) for ETA = prep_minutes + travel_minutes.
AVG_DELIVERY_SPEED_KMPH = 22.0
MIN_TRAVEL_MINUTES = 5
DEFAULT_TRAVEL_MINUTES = 15

# Common Indian dish/cuisine spelling variants normalized before catalog search.
_QUERY_PHRASE_ALIASES: tuple[tuple[str, str], ...] = (
    ("bada pav", "vada pav"),
    ("wada pav", "vada pav"),
    ("gulabjamun", "gulab jamun"),
    ("pavbhaji", "pav bhaji"),
    ("paneerbutter", "paneer butter"),
    ("masaladosa", "masala dosa"),
)
_QUERY_WORD_ALIASES: dict[str, str] = {
    "biriyani": "biryani",
    "briyani": "biryani",
    "birani": "biryani",
    "beryani": "biryani",
    "panir": "paneer",
    "idly": "idli",
    "dosai": "dosa",
    "chhole": "chole",
    "cholle": "chole",
    "pulav": "pulao",
    "pulaav": "pulao",
    "parotta": "paratha",
    "parota": "paratha",
    "prantha": "paratha",
    "pratha": "paratha",
    "nan": "naan",
    "manchuriyan": "manchurian",
    "noodels": "noodles",
    "nudels": "noodles",
    "sandwitch": "sandwich",
    "raitha": "raita",
    "rasamalai": "rasmalai",
    "khichadi": "khichdi",
    "tika": "tikka",
    "samosha": "samosa",
}


def _normalize_search_query(raw: str | None) -> str | None:
    if not raw:
        return None
    cleaned = re.sub(r"\s+", " ", raw.strip().lower())
    if not cleaned:
        return None
    for src, dst in _QUERY_PHRASE_ALIASES:
        cleaned = cleaned.replace(src, dst)
    words = [_QUERY_WORD_ALIASES.get(w, w) for w in cleaned.split(" ")]
    return " ".join(words)


def _fuzzy_match_term(
    query: str,
    restaurants: list[Restaurant],
    dishes_by_rest: dict[str, list[Dish]],
) -> str | None:
    """Return closest single catalog dish/cuisine word when exact query has 0 hits."""
    vocab: set[str] = set()
    for rest in restaurants:
        for tok in re.findall(r"[a-z]+", f"{rest.cuisine} {rest.name}".lower()):
            if len(tok) >= 4:
                vocab.add(tok)
        for dish in dishes_by_rest.get(rest.id, []):
            for tok in re.findall(r"[a-z]+", dish.name.lower()):
                if len(tok) >= 4:
                    vocab.add(tok)
    if not vocab:
        return None
    q_words = [w for w in re.findall(r"[a-z]+", query) if len(w) >= 4]
    if not q_words:
        return None
    corrected: list[str] = []
    changed = False
    for w in q_words:
        if w in vocab:
            corrected.append(w)
            continue
        match = difflib.get_close_matches(w, vocab, n=1, cutoff=0.76)
        if match:
            corrected.append(match[0])
            changed = True
        else:
            corrected.append(w)
    return " ".join(corrected) if changed else None


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle distance between two coordinates in kilometers."""
    r = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lng2 - lng1)
    a = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    return r * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def compute_distance_and_eta(
    restaurant: Restaurant,
    prep_minutes: int,
    user: User | None = None,
) -> tuple[float | None, int]:
    """Return (distance_km, eta_minutes) using prep time + distance-based travel."""
    user_lat = user.lat if user else None
    user_lng = user.lng if user else None
    if (user_lat is None or user_lng is None) and user is not None:
        user_lat, user_lng = default_coords_for_city(restaurant.city)
    if user_lat is None or user_lng is None:
        return None, prep_minutes + DEFAULT_TRAVEL_MINUTES

    dist = haversine_km(user_lat, user_lng, restaurant.lat, restaurant.lng)
    travel = max(MIN_TRAVEL_MINUTES, math.ceil((dist / AVG_DELIVERY_SPEED_KMPH) * 60))
    return round(dist, 2), prep_minutes + travel


def _dish_matches_filters(
    dish: Dish,
    *,
    query: str | None = None,
    veg_only: bool = False,
    jain_only: bool = False,
    max_price: int | None = None,
    min_spice: int | None = None,
    max_spice: int | None = None,
    excluded_allergens: list[str] | None = None,
    user: User | None = None,
    respect_user_profile: bool = True,
) -> bool:
    if veg_only and dish.veg_type != "veg":
        return False
    if jain_only and (not dish.jain_friendly or dish.veg_type != "veg"):
        return False
    if max_price is not None and dish.price > max_price:
        return False
    if min_spice is not None and dish.spice_level < min_spice:
        return False
    if max_spice is not None and dish.spice_level > max_spice:
        return False
    if excluded_allergens:
        if not check_allergens(excluded_allergens, dish.allergens, dish.veg_type).allowed:
            return False
    if respect_user_profile and user is not None:
        if not check_diet(user.diet, dish.veg_type, dish.jain_friendly).allowed:
            return False
        if not check_allergens(user.allergens, dish.allergens, dish.veg_type).allowed:
            return False
    if query and query not in dish.name.lower():
        return False
    return True


def _build_restaurant_model(
    restaurant: Restaurant,
    *,
    distance_km: float | None,
    eta_minutes: int | None,
    include_description: bool,
    matching_dishes: list[DishPreview] | None = None,
) -> RestaurantSummary | RestaurantDetail:
    base = {
        "id": restaurant.id,
        "name": sanitize_untrusted_text(restaurant.name, max_len=160),
        "city": restaurant.city,
        "cuisine": restaurant.cuisine,
        "lat": restaurant.lat,
        "lng": restaurant.lng,
        "rating": restaurant.rating,
        "open_hours": restaurant.open_hours,
        "is_open": restaurant.is_open,
        "price_band": restaurant.price_band,
        "distance_km": distance_km,
        "eta_minutes": eta_minutes,
        "matching_dishes": matching_dishes or [],
    }
    if include_description:
        return RestaurantDetail(
            **base,
            description=sanitize_untrusted_text(restaurant.description, max_len=400),
        )
    return RestaurantSummary(**base)


def get_restaurant_by_id(db: Session, restaurant_id: str) -> Restaurant | None:
    return repository.get_restaurant_by_id(db, restaurant_id)


def get_dish_with_restaurant(db: Session, dish_id: str) -> tuple[Dish, Restaurant]:
    dish = repository.get_dish_by_id(db, dish_id)
    if dish is None:
        raise NotFoundError(f"Dish '{dish_id}' not found.")
    restaurant = repository.get_restaurant_by_id(db, dish.restaurant_id)
    if restaurant is None:
        raise NotFoundError(f"Restaurant '{dish.restaurant_id}' not found.")
    return dish, restaurant


def get_dishes_by_ids(db: Session, dish_ids: list[str]) -> dict[str, Dish]:
    dishes = repository.get_dishes_by_ids(db, dish_ids)
    return {d.id: d for d in dishes}


def get_open_restaurants_with_dishes(
    db: Session,
    city: str,
) -> list[tuple[Restaurant, list[Dish]]]:
    """Load open restaurants in a city and all their dishes in 2 bulk queries."""
    restaurants = repository.list_restaurants(db, city=city, open_only=True)
    if not restaurants:
        return []
    dishes_by_rest: dict[str, list[Dish]] = defaultdict(list)
    for dish in repository.list_dishes_for_restaurants(db, [r.id for r in restaurants]):
        dishes_by_rest[dish.restaurant_id].append(dish)
    return [(r, dishes_by_rest.get(r.id, [])) for r in restaurants]


def search_restaurants(
    db: Session,
    filters: SearchFilters,
    user: User | None = None,
    *,
    include_description: bool = False,
    respect_user_profile: bool = True,
) -> list[RestaurantSummary | RestaurantDetail]:
    """Search restaurants with cuisine, diet, price, rating, spice, allergen, and ETA filters."""
    city = filters.city or (user.city if user else None)
    norm_cuisine = _normalize_search_query(filters.cuisine)
    restaurants = repository.list_restaurants(
        db,
        city=city,
        cuisine=norm_cuisine,
        min_rating=filters.min_rating,
        open_only=filters.open_only,
    )
    if not restaurants:
        return []

    query_lower = _normalize_search_query(filters.query)
    excluded = normalize_allergens(filters.exclude_allergens) or []
    dishes_by_rest: dict[str, list[Dish]] = defaultdict(list)
    for dish in repository.list_dishes_for_restaurants(db, [r.id for r in restaurants]):
        dishes_by_rest[dish.restaurant_id].append(dish)

    has_dish_constraint = any(
        [
            filters.veg_only,
            filters.jain_only,
            filters.max_price is not None,
            filters.min_spice is not None,
            filters.max_spice is not None,
            bool(excluded),
            respect_user_profile and user is not None,
        ]
    )

    def _run_search(active_query: str | None) -> list[RestaurantSummary | RestaurantDetail]:
        ranked_rows: list[tuple[int, RestaurantSummary | RestaurantDetail]] = []
        for rest in restaurants:
            rest_dishes = dishes_by_rest.get(rest.id, [])
            if not rest_dishes:
                continue

            rest_text_match = active_query is not None and (
                active_query in rest.name.lower() or active_query in rest.cuisine.lower()
            )
            matching_dishes = [
                d
                for d in rest_dishes
                if _dish_matches_filters(
                    d,
                    query=None if (active_query is None or rest_text_match) else active_query,
                    veg_only=filters.veg_only,
                    jain_only=filters.jain_only,
                    max_price=filters.max_price,
                    min_spice=filters.min_spice,
                    max_spice=filters.max_spice,
                    excluded_allergens=excluded,
                    user=user,
                    respect_user_profile=respect_user_profile,
                )
            ]

            if (has_dish_constraint or active_query is not None) and not matching_dishes:
                continue

            fastest_prep = min(d.prep_minutes for d in (matching_dishes or rest_dishes))
            dist_km, eta = compute_distance_and_eta(rest, fastest_prep, user)
            if filters.max_eta_minutes is not None and eta > filters.max_eta_minutes:
                continue

            # Rank direct query-matching dishes first when the restaurant cuisine also matched.
            top_dishes = sorted(
                matching_dishes,
                key=lambda d: (
                    0 if (active_query and active_query in d.name.lower()) else 1,
                    -d.rating,
                    d.price,
                    d.id,
                ),
            )[:3]
            has_direct_dish_match = (
                0
                if (active_query and any(active_query in d.name.lower() for d in matching_dishes))
                else 1
            )
            previews = [
                DishPreview(
                    id=d.id,
                    name=sanitize_untrusted_text(d.name, max_len=120),
                    price=d.price,
                    spice_level=d.spice_level,
                    veg_type=d.veg_type,
                )
                for d in top_dishes
            ]
            ranked_rows.append(
                (
                    has_direct_dish_match,
                    _build_restaurant_model(
                        rest,
                        distance_km=dist_km,
                        eta_minutes=eta,
                        include_description=include_description,
                        matching_dishes=previews,
                    ),
                )
            )
        ranked_rows.sort(
            key=lambda pair: (pair[0], -pair[1].rating, pair[1].eta_minutes or 999, pair[1].id)
        )
        return [row for _rank, row in ranked_rows[: filters.limit]]

    results = _run_search(query_lower)
    # Fallback to one fuzzy typo correction only when exact/alias search found nothing.
    if not results and query_lower:
        fuzzy_q = _fuzzy_match_term(query_lower, restaurants, dishes_by_rest)
        if fuzzy_q and fuzzy_q != query_lower:
            results = _run_search(fuzzy_q)
    return results


def get_menu(
    db: Session,
    restaurant_id: str,
    user: User | None = None,
    *,
    safe_only: bool = False,
    veg_only: bool = False,
    jain_only: bool = False,
    max_price: int | None = None,
    min_spice: int | None = None,
    max_spice: int | None = None,
    include_description: bool = False,
) -> MenuResponse:
    restaurant = repository.get_restaurant_by_id(db, restaurant_id)
    if restaurant is None:
        raise NotFoundError(f"Restaurant '{restaurant_id}' not found.")

    dishes = repository.list_dishes_for_restaurant(db, restaurant_id)
    filtered = [
        d
        for d in dishes
        if _dish_matches_filters(
            d,
            veg_only=veg_only,
            jain_only=jain_only,
            max_price=max_price,
            min_spice=min_spice,
            max_spice=max_spice,
            user=user,
            respect_user_profile=safe_only,
        )
    ]

    prep_base = min((d.prep_minutes for d in filtered), default=15)
    dist_km, eta = compute_distance_and_eta(restaurant, prep_base, user)
    rest_out = _build_restaurant_model(
        restaurant,
        distance_km=dist_km,
        eta_minutes=eta,
        include_description=include_description,
    )
    return MenuResponse(
        restaurant=rest_out,
        dishes=[DishOut.model_validate(d) for d in filtered],
    )
