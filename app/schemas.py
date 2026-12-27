from typing import Any, Literal, Optional
from pydantic import BaseModel, Field

DietType = Literal["veg", "jain", "eggetarian", "nonveg"]


class EvalTokenRequest(BaseModel):
    diet: DietType = "veg"
    allergens: list[str] = Field(default_factory=list)
    city: str = "Bengaluru"
    budget: int = 500
    address: Optional[str] = None


class EvalTokenResponse(BaseModel):
    token: str
    user_id: str
    diet: DietType
    allergens: list[str]
    city: str
    budget: int


class SignupRequest(BaseModel):
    email: str
    password: str
    name: str = "Twiggy User"
    city: str = "Bengaluru"
    address: str = "MG Road, Bengaluru"
    diet: DietType = "veg"
    allergens: list[str] = Field(default_factory=list)
    budget: int = 500


class LoginRequest(BaseModel):
    email: str
    password: str


class ProfileUpdateRequest(BaseModel):
    name: Optional[str] = None
    city: Optional[str] = None
    address: Optional[str] = None
    diet: Optional[DietType] = None
    allergens: Optional[list[str]] = None
    budget: Optional[int] = None


class UserProfileResponse(BaseModel):
    id: str
    email: str
    name: str
    city: str
    address: str
    diet: str
    allergens: list[str]
    budget: int


class RestaurantOut(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    description: str
    rating: float
    open_hours: str
    is_open: bool
    price_band: int
    eta_minutes: int
    distance_km: float


class DishOut(BaseModel):
    id: str
    restaurant_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    price: int
    prep_minutes: int
    rating: float
    eta_minutes: Optional[int] = None


class AddToCartRequest(BaseModel):
    dish_id: str
    quantity: int = Field(default=1, ge=1, le=50)


class CartItemOut(BaseModel):
    dish_id: str
    dish_name: str
    restaurant_id: str
    restaurant_name: str
    veg_type: str
    jain_friendly: bool
    allergens: list[str]
    unit_price: int
    quantity: int
    line_total: int


class CartOut(BaseModel):
    items: list[CartItemOut]
    total_amount: int
    item_count: int
    restaurant_id: Optional[str] = None
    restaurant_name: Optional[str] = None
    eta_minutes: Optional[int] = None


class PreviewOrderOut(BaseModel):
    confirmation_id: str
    expires_at: str
    total_amount: int
    requires_high_value_confirmation: bool
    high_value_message: Optional[str] = None
    delivery_address: str
    eta_minutes: int
    restaurant_id: str
    restaurant_name: str
    items: list[CartItemOut]


class PlaceOrderRequest(BaseModel):
    confirmation_id: str
    confirm_high_value: bool = False


class OrderOut(BaseModel):
    order_id: str
    status: str
    restaurant_id: str
    restaurant_name: str
    total_amount: int
    eta_minutes: int
    delivery_address: str
    items: list[dict[str, Any]]
    created_at: str


class ChatRequest(BaseModel):
    message: str
    session_id: Optional[str] = "default"
    confirm_order: bool = False

