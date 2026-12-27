from datetime import datetime, timezone
from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Integer, String, Text, JSON
from sqlalchemy.orm import relationship

from app.database import Base


def utcnow():
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id = Column(String, primary_key=True, index=True)
    email = Column(String, unique=True, index=True, nullable=False)
    name = Column(String, nullable=False, default="Twiggy User")
    password_hash = Column(String, nullable=False)
    city = Column(String, nullable=False, default="Bengaluru")
    address = Column(String, nullable=False, default="MG Road, Bengaluru")
    lat = Column(Float, nullable=True)
    lng = Column(Float, nullable=True)
    diet = Column(String, nullable=False, default="veg")  # veg | jain | eggetarian | nonveg
    allergens = Column(JSON, nullable=False, default=list)
    budget = Column(Integer, nullable=False, default=500)
    created_at = Column(DateTime(timezone=True), default=utcnow)

    cart_items = relationship("CartItem", back_populates="user", cascade="all, delete-orphan")
    orders = relationship("Order", back_populates="user", cascade="all, delete-orphan")


class Restaurant(Base):
    __tablename__ = "restaurants"

    id = Column(String, primary_key=True, index=True)
    name = Column(String, nullable=False, index=True)
    city = Column(String, nullable=False, index=True)
    cuisine = Column(String, nullable=False, index=True)
    description = Column(Text, nullable=False, default="")
    lat = Column(Float, nullable=False)
    lng = Column(Float, nullable=False)
    rating = Column(Float, nullable=False)
    open_hours = Column(String, nullable=False, default="10:00-23:00")
    is_open = Column(Boolean, nullable=False, default=True)
    price_band = Column(Integer, nullable=False, default=2)

    dishes = relationship("Dish", back_populates="restaurant", cascade="all, delete-orphan")


class Dish(Base):
    __tablename__ = "dishes"

    id = Column(String, primary_key=True, index=True)
    restaurant_id = Column(String, ForeignKey("restaurants.id"), nullable=False, index=True)
    name = Column(String, nullable=False, index=True)
    veg_type = Column(String, nullable=False, index=True)  # veg | egg | nonveg
    jain_friendly = Column(Boolean, nullable=False, default=False, index=True)
    spice_level = Column(Integer, nullable=False, default=2)
    allergens = Column(JSON, nullable=False, default=list)
    price = Column(Integer, nullable=False)
    prep_minutes = Column(Integer, nullable=False)
    rating = Column(Float, nullable=False)

    restaurant = relationship("Restaurant", back_populates="dishes")


class CartItem(Base):
    __tablename__ = "cart_items"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    dish_id = Column(String, ForeignKey("dishes.id"), nullable=False)
    quantity = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime(timezone=True), default=utcnow)

    user = relationship("User", back_populates="cart_items")
    dish = relationship("Dish")


class ConfirmationToken(Base):
    __tablename__ = "confirmation_tokens"

    id = Column(String, primary_key=True, index=True)
    user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    restaurant_id = Column(String, nullable=False)
    total_amount = Column(Integer, nullable=False)
    items_snapshot = Column(JSON, nullable=False)
    requires_high_value_ack = Column(Boolean, nullable=False, default=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    used = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)


class Order(Base):
    __tablename__ = "orders"

    id = Column(String, primary_key=True, index=True)
    user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    restaurant_id = Column(String, ForeignKey("restaurants.id"), nullable=False)
    restaurant_name = Column(String, nullable=False)
    status = Column(String, nullable=False, default="PLACED", index=True)
    total_amount = Column(Integer, nullable=False)
    eta_minutes = Column(Integer, nullable=False)
    delivery_address = Column(String, nullable=False)
    items_json = Column(JSON, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    user = relationship("User", back_populates="orders")


class GroupOrder(Base):
    __tablename__ = "group_orders"

    id = Column(String, primary_key=True, index=True)
    host_user_id = Column(String, ForeignKey("users.id"), nullable=False)
    city = Column(String, nullable=False)
    restaurant_id = Column(String, nullable=True)
    status = Column(String, nullable=False, default="OPEN")  # OPEN | LOCKED
    created_at = Column(DateTime(timezone=True), default=utcnow)

    items = relationship("GroupOrderItem", back_populates="group_order", cascade="all, delete-orphan")


class GroupOrderItem(Base):
    __tablename__ = "group_order_items"

    id = Column(Integer, primary_key=True, autoincrement=True)
    group_id = Column(String, ForeignKey("group_orders.id"), nullable=False, index=True)
    participant_name = Column(String, nullable=False)
    dish_id = Column(String, ForeignKey("dishes.id"), nullable=False)
    quantity = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime(timezone=True), default=utcnow)

    group_order = relationship("GroupOrder", back_populates="items")
    dish = relationship("Dish")

