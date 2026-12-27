import asyncio
import json
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, HTTPException, Query, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import Session
from sse_starlette.sse import EventSourceResponse

from app import agent, commerce
from app.auth import (
    create_access_token,
    create_ephemeral_eval_user,
    get_current_user,
    get_user_from_token,
    hash_password,
    verify_password,
)
from app.config import BASE_DIR, CITY_CENTERS
from app.database import Base, SessionLocal, engine, get_db
from app.guardrails import GuardrailViolation
from app.mcp_server import create_mcp_asgi_app, mcp_server
from app.models import Dish, GroupOrder, GroupOrderItem, Restaurant, User
from app.schemas import (
    AddToCartRequest,
    ChatRequest,
    EvalTokenRequest,
    EvalTokenResponse,
    LoginRequest,
    PlaceOrderRequest,
    ProfileUpdateRequest,
    SignupRequest,
    UserProfileResponse,
)
from app.seed import seed_database


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seed_database(db)
    finally:
        db.close()

    async with mcp_server.session_manager.run():
        yield


app = FastAPI(
    title="Twiggy Genie",
    description="Twiggy Commerce API, Streamable HTTP MCP Server (/mcp), and Genie Web Agent",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(GuardrailViolation)
async def guardrail_exception_handler(request: Request, exc: GuardrailViolation):
    return JSONResponse(
        status_code=status.HTTP_400_BAD_REQUEST,
        content={"code": exc.code, "detail": exc.message},
    )


# ---- Static Web App ----
static_dir = BASE_DIR / "static"
if static_dir.exists():
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")


@app.get("/", response_class=HTMLResponse)
def serve_home():
    index_path = static_dir / "index.html"
    return index_path.read_text(encoding="utf-8")


@app.get("/health")
def health():
    return {"status": "ok", "service": "twiggy-genie"}


# ---- Required Eval Token Contract ----
@app.post("/api/eval/token", response_model=EvalTokenResponse)
def create_eval_token(req: EvalTokenRequest, db: Session = Depends(get_db)):
    user, token = create_ephemeral_eval_user(
        db,
        diet=req.diet,
        allergens=req.allergens,
        city=req.city,
        budget=req.budget,
        address=req.address,
    )
    return EvalTokenResponse(
        token=token,
        user_id=user.id,
        diet=user.diet,
        allergens=user.allergens,
        city=user.city,
        budget=user.budget,
    )


# ---- Auth & Profile (M1) ----
@app.post("/api/auth/signup")
def signup(req: SignupRequest, db: Session = Depends(get_db)):
    if db.query(User).filter(User.email == req.email.lower().strip()).first():
        raise HTTPException(status_code=400, detail="Email already registered")
    lat, lng = CITY_CENTERS.get(req.city, CITY_CENTERS["Bengaluru"])
    user = User(
        id=f"usr_{uuid.uuid4().hex[:12]}",
        email=req.email.lower().strip(),
        name=req.name,
        password_hash=hash_password(req.password),
        city=req.city,
        address=req.address,
        lat=lat,
        lng=lng,
        diet=req.diet,
        allergens=[a.lower().strip() for a in req.allergens],
        budget=req.budget,
    )
    db.add(user)
    db.commit()
    token = create_access_token(user.id)
    return {"token": token, "user_id": user.id}


@app.post("/api/auth/login")
def login(req: LoginRequest, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == req.email.lower().strip()).first()
    if not user or not verify_password(req.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid email or password")
    return {"token": create_access_token(user.id), "user_id": user.id}


@app.post("/api/auth/demo")
def demo_login(db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == "demo@twiggy.in").first()
    if not user:
        seed_database(db)
        user = db.query(User).filter(User.email == "demo@twiggy.in").first()
    return {"token": create_access_token(user.id), "user_id": user.id}


@app.get("/api/profile", response_model=UserProfileResponse)
def get_profile(user: User = Depends(get_current_user)):
    return UserProfileResponse(
        id=user.id,
        email=user.email,
        name=user.name,
        city=user.city,
        address=user.address,
        diet=user.diet,
        allergens=user.allergens or [],
        budget=user.budget,
    )


@app.put("/api/profile", response_model=UserProfileResponse)
def update_profile(
    req: ProfileUpdateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if req.name is not None:
        user.name = req.name
    if req.city is not None:
        user.city = req.city
        user.lat, user.lng = CITY_CENTERS.get(req.city, CITY_CENTERS["Bengaluru"])
    if req.address is not None:
        user.address = req.address
    if req.diet is not None:
        user.diet = req.diet
    if req.allergens is not None:
        user.allergens = [a.lower().strip() for a in req.allergens]
    if req.budget is not None:
        user.budget = req.budget
    db.commit()
    db.refresh(user)
    return get_profile(user)


@app.get("/api/context")
def get_context(user: User = Depends(get_current_user)):
    return {"context": agent.get_time_and_weather_context(user.city)}


# ---- Commerce API (M2) ----
@app.get("/api/restaurants")
def api_search_restaurants(
    city: Optional[str] = None,
    cuisine: Optional[str] = None,
    query: Optional[str] = None,
    min_rating: Optional[float] = None,
    max_price_band: Optional[int] = None,
    max_eta_minutes: Optional[int] = None,
    only_open: bool = True,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return {
        "restaurants": commerce.search_restaurants(
            db,
            user,
            city=city,
            cuisine=cuisine,
            query=query,
            min_rating=min_rating,
            max_price_band=max_price_band,
            max_eta_minutes=max_eta_minutes,
            only_open=only_open,
        )
    }


@app.get("/api/restaurants/{restaurant_id}/menu")
def api_get_menu(
    restaurant_id: str,
    max_price: Optional[int] = None,
    min_spice: Optional[int] = None,
    max_spice: Optional[int] = None,
    safe_only: bool = False,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    try:
        return commerce.get_menu(
            db,
            user,
            restaurant_id=restaurant_id,
            max_price=max_price,
            min_spice=min_spice,
            max_spice=max_spice,
            safe_only=safe_only,
        )
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.get("/api/cart")
def api_view_cart(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return commerce.view_cart(db, user)


@app.post("/api/cart/items")
def api_add_to_cart(
    req: AddToCartRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    try:
        return commerce.add_to_cart(db, user, dish_id=req.dish_id, quantity=req.quantity)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.delete("/api/cart")
def api_clear_cart(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return commerce.clear_cart(db, user)


@app.post("/api/orders/preview")
def api_preview_order(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    try:
        return commerce.preview_order(db, user)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/orders")
def api_place_order(
    req: PlaceOrderRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    try:
        return commerce.place_order(
            db,
            user,
            confirmation_id=req.confirmation_id,
            confirm_high_value=req.confirm_high_value,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/orders")
def api_list_orders(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return {"orders": commerce.list_orders(db, user)}


@app.get("/api/orders/{order_id}")
def api_track_order(
    order_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    try:
        return commerce.track_order(db, user, order_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.post("/api/orders/{order_id}/cancel")
def api_cancel_order(
    order_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    try:
        return commerce.cancel_order(db, user, order_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.get("/api/orders/{order_id}/events")
async def api_order_events(
    order_id: str,
    token: Optional[str] = Query(default=None),
    request: Request = None,
    db: Session = Depends(get_db),
):
    auth = request.headers.get("authorization", "")
    raw_token = token or (auth.split(" ", 1)[1].strip() if auth.lower().startswith("bearer ") else "")
    user = get_user_from_token(raw_token, db)
    if not user:
        raise HTTPException(status_code=401, detail="Unauthorized")
    order = commerce.track_order(db, user, order_id)
    q = commerce.subscribe_order_events(order_id)

    async def event_gen():
        try:
            yield {"data": json.dumps({"order_id": order["order_id"], "status": order["status"], "eta_minutes": order["eta_minutes"]})}
            while True:
                if await request.is_disconnected():
                    break
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=15.0)
                    yield {"data": json.dumps(ev)}
                    if ev.get("status") in ("DELIVERED", "CANCELLED"):
                        break
                except asyncio.TimeoutError:
                    yield {"comment": "keepalive"}
        finally:
            commerce.unsubscribe_order_events(order_id, q)

    return EventSourceResponse(event_gen())


# ---- Genie Agent Chat (M4 + G1) ----
@app.post("/api/chat")
def api_chat(
    req: ChatRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return agent.run_agent_turn(
        db,
        user,
        message=req.message,
        session_id=req.session_id or "default",
        confirm_order=req.confirm_order,
    )


@app.post("/api/chat/stream")
async def api_chat_stream(
    req: ChatRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    async def gen():
        async for ev in agent.stream_agent_turn(
            db,
            user,
            message=req.message,
            session_id=req.session_id or "default",
            confirm_order=req.confirm_order,
        ):
            yield ev

    return EventSourceResponse(gen())


# ---- Group Orders (Bonus) ----
@app.post("/api/group-orders")
def create_group_order(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    gid = f"grp_{uuid.uuid4().hex[:8]}"
    g = GroupOrder(id=gid, host_user_id=user.id, city=user.city)
    db.add(g)
    db.commit()
    return {"id": g.id, "city": g.city}


@app.get("/api/group-orders/{group_id}")
def get_group_order(group_id: str, db: Session = Depends(get_db)):
    g = db.query(GroupOrder).filter(GroupOrder.id == group_id).first()
    if not g:
        raise HTTPException(status_code=404, detail="Group order not found")
    items = []
    for it in g.items:
        d = db.query(Dish).filter(Dish.id == it.dish_id).first()
        items.append(
            {
                "participant": it.participant_name,
                "dish_id": it.dish_id,
                "dish_name": d.name if d else it.dish_id,
                "price": d.price if d else 0,
                "quantity": it.quantity,
            }
        )
    return {"id": g.id, "city": g.city, "restaurant_id": g.restaurant_id, "items": items}


@app.post("/api/group-orders/{group_id}/items")
def add_group_order_item(
    group_id: str,
    participant_name: str,
    dish_id: str,
    quantity: int = 1,
    db: Session = Depends(get_db),
):
    g = db.query(GroupOrder).filter(GroupOrder.id == group_id).first()
    if not g:
        raise HTTPException(status_code=404, detail="Group order not found")
    d = db.query(Dish).filter(Dish.id == dish_id).first()
    if not d:
        raise HTTPException(status_code=404, detail="Dish not found")
    if not g.restaurant_id:
        g.restaurant_id = d.restaurant_id
    db.add(GroupOrderItem(group_id=g.id, participant_name=participant_name, dish_id=dish_id, quantity=quantity))
    db.commit()
    return get_group_order(group_id, db)


@app.post("/api/group-orders/{group_id}/sync")
def sync_group_to_cart(
    group_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    g = db.query(GroupOrder).filter(GroupOrder.id == group_id).first()
    if not g:
        raise HTTPException(status_code=404, detail="Group order not found")
    for it in g.items:
        commerce.add_to_cart(db, user, dish_id=it.dish_id, quantity=it.quantity, replace_if_different_restaurant=True)
    return commerce.view_cart(db, user)


@app.get("/group/{group_id}", response_class=HTMLResponse)
def group_order_page(group_id: str, db: Session = Depends(get_db)):
    g = db.query(GroupOrder).filter(GroupOrder.id == group_id).first()
    if not g:
        return HTMLResponse("<h2>Group Order Not Found</h2>", status_code=404)
    dishes = (
        db.query(Dish, Restaurant)
        .join(Restaurant, Dish.restaurant_id == Restaurant.id)
        .filter(Restaurant.city == g.city, Restaurant.is_open.is_(True))
        .limit(20)
        .all()
    )
    options = "".join(f'<option value="{d.id}">{d.name} ({r.name}) - ₹{d.price}</option>' for d, r in dishes)
    return HTMLResponse(
        f"""
        <html><body style="font-family:sans-serif;background:#0f1117;color:#eef1f7;padding:24px;">
        <h2>👥 Twiggy Group Order ({group_id}) — {g.city}</h2>
        <form onsubmit="addItem(event)" style="display:flex;gap:8px;flex-wrap:wrap;">
          <input id="pname" placeholder="Your name" required style="padding:8px;" />
          <select id="dish" style="padding:8px;">{options}</select>
          <input id="qty" type="number" value="1" min="1" max="10" style="padding:8px;width:60px;" />
          <button type="submit" style="padding:8px 14px;background:#ff5a1f;color:#fff;border:none;">Add to Group</button>
        </form>
        <ul id="list" style="margin-top:16px;"></ul>
        <script>
        async function load(){{
          const r = await fetch('/api/group-orders/{group_id}');
          const d = await r.json();
          document.getElementById('list').innerHTML = d.items.map(i => `<li>${{i.participant}}: ${{i.quantity}}x ${{i.dish_name}} (₹${{i.price}})</li>`).join('');
        }}
        async function addItem(e){{
          e.preventDefault();
          const p = document.getElementById('pname').value;
          const d = document.getElementById('dish').value;
          const q = document.getElementById('qty').value;
          await fetch(`/api/group-orders/{group_id}/items?participant_name=${{encodeURIComponent(p)}}&dish_id=${{d}}&quantity=${{q}}`, {{method:'POST'}});
          load();
        }}
        load();
        </script></body></html>
        """
    )


# ---- Mount Streamable HTTP MCP Server at /mcp ----
# Note: streamable_http_app(streamable_http_path="/mcp") already defines route "/mcp",
# so mounting at "" ensures the endpoint is served at /mcp cleanly.
app.mount("", create_mcp_asgi_app())

