import pandas as pd
import numpy as np
from fastapi import FastAPI, UploadFile, File, BackgroundTasks, HTTPException, Request  # type: ignore
from fastapi.middleware.cors import CORSMiddleware  # type: ignore
from fastapi.responses import StreamingResponse, Response, JSONResponse  # type: ignore
from pydantic import BaseModel, Field  # type: ignore
from typing import Literal, Optional
import re
import random
import csv
import os
import sqlite3
import time
import asyncio
import json
import uuid
import logging
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
import ml_model  # type: ignore
import event_ledger  # type: ignore
import event_pipeline  # type: ignore
import auth_store  # type: ignore
import business_reporting  # type: ignore
import document_intake  # type: ignore
import expiry_engine  # type: ignore
import market_intelligence  # type: ignore
import wms_dispatch  # type: ignore
import alerts_engine  # type: ignore
import growth_forecaster  # type: ignore
import assistant_engine  # type: ignore
from ml import forecast_service, forecast_store  # type: ignore

app = FastAPI(title="Sanchay Inventory API", version="2.0")
logger = logging.getLogger(__name__)

PUBLIC_API_PATHS = {
    "/api/auth/signup",
    "/api/auth/login",
    "/api/auth/refresh",
    "/api/auth/logout",
    "/api/scan-item",
    "/api/video-frame",
    "/api/video-feed",
}
ANALYST_API_PREFIXES = ("/api/ml/",)
ANALYST_API_PATHS = {
    "/api/inventory",
    "/api/inventory/chart-data",
    "/api/inventory/search",
    "/api/kpis",
    "/api/alerts",
    "/api/returns",
}


@app.middleware("http")
async def authenticate_api_requests(request: Request, call_next):
    path = request.url.path
    if (
        request.method == "OPTIONS"
        or not path.startswith("/api/")
        or path in PUBLIC_API_PATHS
    ):
        return await call_next(request)

    authorization = request.headers.get("authorization", "")
    scheme, _, token = authorization.partition(" ")
    user = auth_store.verify_access_token(token) if scheme.lower() == "bearer" else None
    if user is None:
        return Response(
            content='{"detail":"Sign in to continue."}',
            status_code=401,
            media_type="application/json",
            headers={"WWW-Authenticate": "Bearer"},
        )
    worker_restricted = (
        path in ANALYST_API_PATHS
        or path.startswith(ANALYST_API_PREFIXES)
        or (
            path.startswith("/api/inventory/")
            and path not in {"/api/inventory/scan", "/api/inventory/warehouse-stats"}
        )
    )
    if user["role"] == "WORKER" and worker_restricted:
        return Response(
            content='{"detail":"This feature is only available to owners and analysts."}',
            status_code=403,
            media_type="application/json",
        )
    request.state.user = user
    return await call_next(request)


app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ==========================================
# LOAD DATA FROM CSV (bypasses MongoDB SSL issues on Python 3.14)
# ==========================================
CSV_PATH = os.path.join(os.path.dirname(__file__), "inventory_control_tower_master.csv")

_data_cache: list[dict] = []
_latest_inventory_metadata_cache: dict[
    tuple[str, str], tuple[pd.Timestamp, dict]
] | None = None
_business_opening_balances_cache: list[dict] | None = None
_model_latest_cache: dict[tuple[str, str], pd.Series] = {}
_model_latest_cache_frame_id: int | None = None
_ml_training_task: asyncio.Task | None = None

def load_data() -> list[dict]:
    global _data_cache
    if _data_cache:
        return _data_cache
    with open(CSV_PATH, newline='', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        _data_cache = []
        for i, row in enumerate(reader):
            if i >= 10000:
                break
            # Convert numeric fields
            for key in row:
                try:
                    if '.' in row[key]:
                        row[key] = float(row[key])
                    else:
                        row[key] = int(row[key])
                except (ValueError, TypeError):
                    pass
            _data_cache.append(row)

    return _data_cache

def _legacy_latest_inventory_metadata() -> dict[tuple[str, str], tuple[pd.Timestamp, dict]]:
    global _latest_inventory_metadata_cache
    if _latest_inventory_metadata_cache is not None:
        return _latest_inventory_metadata_cache
    if not _data_cache:
        load_data()
    latest: dict[tuple[str, str], tuple[pd.Timestamp, dict]] = {}
    for row in _data_cache:
        sku_id = str(row.get("SKU_ID") or row.get("Product_ID") or "").strip()
        zone_id = str(row.get("Warehouse_ID") or "MAIN").strip()
        if not sku_id:
            continue
        row_date = pd.to_datetime(row.get("Date"), dayfirst=True, errors="coerce")
        if pd.isna(row_date):
            row_date = pd.Timestamp.min
        key = (sku_id, zone_id)
        if key not in latest or row_date >= latest[key][0]:
            latest[key] = (row_date, row)
    _latest_inventory_metadata_cache = latest
    return latest

def _legacy_model_latest() -> dict[tuple[str, str], pd.Series]:
    global _model_latest_cache, _model_latest_cache_frame_id
    frame = ml_model._df
    if frame is None:
        return {}
    frame_id = id(frame)
    if _model_latest_cache_frame_id != frame_id:
        latest = (
            frame.sort_values("Date")
            .groupby(["Product_ID", "Warehouse_ID"])
            .last()
            .reset_index()
        )
        _model_latest_cache = {
            (str(row["Product_ID"]), str(row["Warehouse_ID"])): row
            for _, row in latest.iterrows()
        }
        _model_latest_cache_frame_id = frame_id
    return _model_latest_cache

async def _train_legacy_model() -> None:
    try:
        await asyncio.to_thread(ml_model.train_model)
    except Exception:
        logger.exception("Legacy demand model training failed.")

# Pre-load on startup
@app.on_event("startup")
async def startup():
    global _ml_training_task
    auth_store.validate_configuration()
    event_ledger.initialize_ledger()
    auth_store.initialize_auth()
    load_data()
    print(f"Loaded {len(_data_cache)} records from CSV")
    event_pipeline.initialize_pipeline()
    market_intelligence.initialize_market_data(event_ledger.DATABASE_PATH)
    wms_dispatch.initialize_wms(event_ledger.DATABASE_PATH)
    alerts_engine.initialize_alerts(event_ledger.DATABASE_PATH)
    forecast_store.initialize(event_ledger.DATABASE_PATH)
    event_pipeline.set_event_loop()
    _ml_training_task = asyncio.create_task(_train_legacy_model())

# ==========================================
# PYDANTIC MODELS
# ==========================================
class SupplyChainFeatures(BaseModel):
    inventory_levels: int
    supplier_lead_times: int
    units_sold: int
    forecasted_demand: int

class ScanItem(BaseModel):
    part_id: str
    assigned_location: str
    physical_location: str
    status: str
    detected_shape: Optional[str] = "UNKNOWN"

class DemandPredictRequest(BaseModel):
    product_id: str
    warehouse_id: str
    promotion: int = 0
    lead_time: int = 14

class ForecastRunRequest(BaseModel):
    horizon_days: int = Field(default=7, ge=1, le=90)
    sku_ids: list[str] | None = Field(default=None, max_length=500)
    as_of_timestamp: datetime | None = None
    default_lead_time_days: float = Field(default=7.0, gt=0, le=365)
    budget_cap: float | None = Field(default=None, ge=0)

class ForecastCovariateRequest(BaseModel):
    target_date: date
    feature_name: Literal[
        "temperature_c", "precipitation_mm", "heatwave_alert", "rain_alert",
        "festival_flag", "harvest_flag", "wedding_window", "salary_cycle",
        "diesel_index", "freight_index", "mandi_price_delta",
        "search_trend_index", "peer_velocity", "demand_multiplier",
    ]
    feature_value: float
    published_at: datetime | None = None
    source: str = Field(min_length=1, max_length=80)
    sku_id: str = Field(default="*", min_length=1, max_length=100)
    location_id: str = Field(default="*", min_length=1, max_length=100)

class ManualScanAction(BaseModel):
    product_id: str
    mode: Literal["add", "remove", "return"]
    quantity: int = 1
    batch_id: str | None = None
    zone_id: str | None = None
    device_id: str | None = None
    idempotency_key: str | None = None

class WorkerCommand(BaseModel):
    text: str
    language: Literal["en", "hi", "hinglish"] = "en"
    idempotency_key: str | None = None

class EventIngestRequest(BaseModel):
    event_type: Literal[
        "SCAN_IN",
        "SCAN_OUT",
        "BILL_CAPTURED",
        "TRUCK_DISPATCHED",
        "VOICE_SALE",
        "VOICE_ADJUSTMENT",
        "COUNTERFEIT_FLAG",
        "INVENTORY_DAMAGED",
        "LOT_PICK_ALLOCATED",
        "DISPATCH",
        "EXPIRY_QUARANTINED",
    ]
    source: Literal["CAMERA_SCAN", "BILL_OCR", "GATE_QR", "VOICE_STT", "API"]
    idempotency_key: str = Field(min_length=1, max_length=200)
    payload: dict
    confidence_score: float = Field(default=1.0, ge=0.0, le=1.0)

class EventConfirmationRequest(BaseModel):
    confirmed: bool

class ImportBatchRequest(BaseModel):
    import_batch_id: str = Field(min_length=8, max_length=80)
    source: Literal["CSV_IMPORT", "TALLY_XML"]
    items: list[dict] = Field(min_length=1, max_length=5000)

class DocumentClassifyRequest(BaseModel):
    ocr_text: str = Field(min_length=10, max_length=40000)

class ExpiryScanRequest(BaseModel):
    barcode: str = Field(default="", max_length=4000)
    ocr_text: str = Field(default="", max_length=40000)
    expiry_date: str | None = None
    expiry_source: str = Field(default="", max_length=40)
    expiry_confidence: float | None = Field(default=None, ge=0, le=1)
    manufacture_date: str | None = None
    batch_code: str = Field(default="", max_length=120)
    product_name: str = Field(default="", max_length=200)
    storage_class: Literal["DAIRY", "FROZEN", "PRODUCE", "PHARMA_COLD", "DRY_GOODS"] | None = None
    shelf_life_days: int | None = Field(default=None, ge=1, le=3650)
    temperature_c: float | None = Field(default=None, ge=-80, le=100)

class DispatchPlanRequest(BaseModel):
    items: list[dict] = Field(min_length=1, max_length=200)
    destination: str = Field(min_length=1, max_length=200)
    route_name: str | None = Field(default=None, max_length=200)
    transit_days_p50: float | None = Field(default=None, ge=0, le=365)
    transit_days_p90: float | None = Field(default=None, ge=0, le=365)
    distance_km: float | None = Field(default=None, ge=0, le=50000)
    delay_probability: float | None = Field(default=None, ge=0, le=1)
    min_shelf_life_days: int = Field(default=0, ge=0, le=3650)
    reference_date: str | None = None
    buyer_avg_daily_take_units: float | None = Field(default=None, ge=0)
    avg_daily_sales_units: float | None = Field(default=None, ge=0)
    unit_cost_inr: float | None = Field(default=None, ge=0)
    shelf_life_days_total: int | None = Field(default=None, ge=1, le=3650)
    strict_buyer_contract: bool = False
    manager_override: bool = False
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=200)

class ShopCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    shop_type: Literal["SHOP", "GODOWN", "WAREHOUSE"] = "SHOP"
    city: str = Field(default="", max_length=100)
    zone_id: str = Field(default="", max_length=60)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)

class CustomAlertRequest(BaseModel):
    title: str = Field(min_length=1, max_length=180)
    detail: str = Field(default="", max_length=500)
    alert_type: str = Field(default="custom", max_length=40)
    severity: Literal["critical", "warning", "low"] = "warning"
    source: Literal["TEXT", "VOICE"] = "TEXT"

class OrderStatusUpdateRequest(BaseModel):
    status: Literal["DISPATCHED", "PARTIAL_DISPATCH", "OUT_FOR_DELIVERY", "DELIVERED"]

class AssistantAskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    language: str = Field(default="auto", max_length=20)
    history: list[dict] = Field(default_factory=list, max_length=12)

class PitchWarehouseRequest(BaseModel):
    current_lat: float | None = Field(default=None, ge=-90, le=90)
    current_lng: float | None = Field(default=None, ge=-180, le=180)

class ShopUpdateRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    shop_type: Optional[Literal["SHOP", "GODOWN", "WAREHOUSE"]] = None
    city: Optional[str] = Field(default=None, max_length=100)
    zone_id: Optional[str] = Field(default=None, max_length=60)

class WmsTruckCreateRequest(BaseModel):
    vehicle_number: str = Field(min_length=3, max_length=40)
    driver_name: str = Field(min_length=2, max_length=100)
    driver_phone: str = Field(default="", max_length=30)
    capacity_tons: float = Field(gt=0, le=100)
    volume_cbm: float = Field(default=32.0, gt=0, le=200)
    avg_speed_kmph: float = Field(default=48.0, gt=10, le=120)

class WmsTruckStatusRequest(BaseModel):
    status: Literal["Available", "On-Trip", "Maintenance"]

class WmsBillOutRequest(BaseModel):
    customer_name: str = Field(min_length=1, max_length=160)
    delivery_address: str = Field(min_length=1, max_length=300)
    delivery_lat: float | None = Field(default=None, ge=-90, le=90)
    delivery_lng: float | None = Field(default=None, ge=-180, le=180)
    strategy: Literal["balanced", "fefo_first", "proximity_first"] = "balanced"
    reference_date: str | None = None
    items: list[dict] = Field(min_length=1, max_length=100)
    commit: bool = False
    idempotency_key: str | None = None

class UnitPresetsRequest(BaseModel):
    base_unit: str = Field(min_length=1, max_length=30)
    factors: dict[str, float]

class BusinessLocationRequest(BaseModel):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    location_label: str = Field(default="", max_length=120)

class SignupRequest(BaseModel):
    full_name: str = Field(min_length=2, max_length=100)
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=8, max_length=128)
    preferred_language: Literal["en", "hi", "hinglish"] = "en"

class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=128)

class RefreshRequest(BaseModel):
    refresh_token: str

class LanguageRequest(BaseModel):
    preferred_language: Literal["en", "hi", "hinglish"]

class BusinessProfileRequest(BaseModel):
    business_category: Literal[
        "KIRANA_GROCERY",
        "WHOLESALE_MANDI_GRAIN",
        "MEDICAL_PHARMA",
        "ELECTRONICS_PARTS",
        "CLOTHING_TEXTILE",
        "HARDWARE_BUILDING",
        "OTHER",
    ]
    other_category: str | None = Field(default=None, max_length=80)
    business_type: Literal["RETAILER", "WHOLESALER", "DISTRIBUTOR", "MANUFACTURER"]
    business_size: Literal["SMALL", "MEDIUM", "BIG"]
    team_size_bucket: Literal["JUST_ME", "SMALL_TEAM", "GROWING", "LARGE"]

class StaffInviteRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)


def _auth_response(user: dict) -> dict:
    profile = auth_store.get_profile(user.get("business_id"))
    return {
        "user": auth_store.public_user(user),
        "profile": profile,
        "adaptive_config": _business_adaptation(profile) if profile else None,
        **auth_store.issue_tokens(user),
    }


def _business_adaptation(profile: dict) -> dict:
    category_units = {
        "KIRANA_GROCERY": {"unit": "bag", "label": "Bori"},
        "WHOLESALE_MANDI_GRAIN": {"unit": "bag", "label": "Bori"},
        "MEDICAL_PHARMA": {"unit": "strip", "label": "Strip"},
        "ELECTRONICS_PARTS": {"unit": "piece", "label": "Piece"},
        "CLOTHING_TEXTILE": {"unit": "piece", "label": "Piece"},
        "HARDWARE_BUILDING": {"unit": "box", "label": "Box"},
    }
    category = profile["business_category"]
    preset = category_units.get(category, {"unit": "piece", "label": "Piece"})
    try:
        unit_presets = json.loads(profile.get("unit_presets_json") or "{}")
    except (TypeError, json.JSONDecodeError):
        unit_presets = {}
    multi_zone = (
        profile["business_size"] in {"MEDIUM", "BIG"}
        or profile["business_type"] in {"WHOLESALER", "DISTRIBUTOR"}
        or profile["team_size_bucket"] in {"GROWING", "LARGE"}
    )
    return {
        "home_mode": "worker",
        "warehouse_zones": "multi" if multi_zone else "single",
        "analyst_mode": multi_zone,
        "purchase_order": "whatsapp_draft",
        "category": category,
        "unit": preset["unit"],
        "unit_label": preset["label"],
        "unit_presets": unit_presets,
        "shelf_life_days": 7 if category == "KIRANA_GROCERY" else None,
        "spoilage_cost_rate": 0.1 if category == "KIRANA_GROCERY" else 0.0,
        "external_data": (
            ["mandi_prices", "weather", "festival_calendar"]
            if category in {"KIRANA_GROCERY", "WHOLESALE_MANDI_GRAIN"}
            else ["expiry_checks", "counterfeit_checks"]
            if category == "MEDICAL_PHARMA"
            else ["weather", "festival_calendar"]
        ),
    }


@app.post("/api/auth/signup")
def signup(request: SignupRequest):
    full_name = request.full_name.strip()
    if len(full_name) < 2:
        raise HTTPException(status_code=422, detail="Enter your name.")
    email = request.email.strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise HTTPException(status_code=422, detail="Enter a valid email address.")
    invited_user = auth_store.find_user_by_email(email)
    if invited_user:
        if invited_user["role"] != "WORKER" or invited_user["password_hash"] is not None:
            raise HTTPException(status_code=409, detail="An account with that email already exists.")
        try:
            user = auth_store.activate_invited_worker(
                email,
                full_name,
                request.password,
                request.preferred_language,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
        if user is None:
            raise HTTPException(status_code=409, detail="This staff invitation is no longer available.")
        user = auth_store.find_user_by_email(email)
        if user is None:
            raise HTTPException(status_code=500, detail="Activated worker account could not be loaded.")
        return _auth_response(user)

    try:
        user = auth_store.create_user(
            full_name=full_name,
            email=email,
            password=request.password,
            preferred_language=request.preferred_language,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=409, detail="An account with that email already exists.")
    return _auth_response(auth_store.find_user_by_id(user["user_id"]))


@app.post("/api/auth/login")
def login(request: LoginRequest):
    user = auth_store.find_user_by_email(request.email.strip())
    if user is None or not auth_store.verify_password(request.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Email or password is incorrect.")
    return _auth_response(user)


@app.post("/api/auth/refresh")
def refresh_auth_tokens(request: RefreshRequest):
    tokens = auth_store.rotate_refresh_token(request.refresh_token)
    if tokens is None:
        raise HTTPException(status_code=401, detail="Refresh token is invalid or expired.")
    return tokens


@app.post("/api/auth/logout")
def logout(body: RefreshRequest):
    token_claims = auth_store.verify_refresh_token(body.refresh_token)
    if token_claims is None:
        raise HTTPException(status_code=400, detail="Refresh token is invalid or expired.")
    auth_store.revoke_refresh_token(body.refresh_token)
    return {"status": "signed_out"}


@app.get("/api/auth/me")
def get_current_account(request: Request):
    user = request.state.user
    profile = auth_store.get_profile(user.get("business_id"))
    return {
        "user": user,
        "profile": profile,
        "adaptive_config": _business_adaptation(profile) if profile else None,
        "onboarding_complete": profile is not None,
    }


@app.patch("/api/auth/language")
def update_language(request: Request, body: LanguageRequest):
    user = request.state.user
    auth_store.set_preferred_language(user["user_id"], body.preferred_language)
    return {"preferred_language": body.preferred_language}


@app.post("/api/onboarding/profile")
def save_business_profile(request: Request, body: BusinessProfileRequest):
    user = request.state.user
    if user["role"] != "OWNER":
        raise HTTPException(status_code=403, detail="Only the business owner can change setup.")
    if body.business_category == "OTHER":
        category = body.other_category.strip() if body.other_category else ""
        if not category:
            raise HTTPException(status_code=422, detail="Enter your business category.")
    else:
        category = body.business_category

    profile_request = {
        "business_name": "My Sanchay Business",
        "business_category": category,
        "business_type": body.business_type,
        "business_size": body.business_size,
        "team_size_bucket": body.team_size_bucket,
    }
    try:
        profile = auth_store.save_profile(user["user_id"], profile_request)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return {
        "profile": profile,
        "adaptive_config": _business_adaptation(profile),
    }


@app.put("/api/business/unit-presets")
def update_business_unit_presets(request: Request, body: UnitPresetsRequest):
    user = request.state.user
    if user["role"] != "OWNER":
        raise HTTPException(status_code=403, detail="Only the owner can change unit presets.")
    business_id = user.get("business_id")
    if not business_id:
        raise HTTPException(status_code=409, detail="Complete business setup first.")
    factors = {
        unit.strip().casefold(): float(factor)
        for unit, factor in body.factors.items()
        if unit.strip()
    }
    if any(not np.isfinite(factor) or factor <= 0 for factor in factors.values()):
        raise HTTPException(status_code=422, detail="Unit conversion factors must be positive finite numbers.")
    base_unit = body.base_unit.strip().casefold()
    factors[base_unit] = 1.0
    preset = {"base_unit": base_unit, "factors": factors}
    try:
        auth_store.update_unit_presets(business_id, preset)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return {"unit_presets": preset}


@app.put("/api/business/location")
def update_business_location(request: Request, body: BusinessLocationRequest):
    user = request.state.user
    if user["role"] != "OWNER":
        raise HTTPException(status_code=403, detail="Only the owner can set the business location.")
    business_id = user.get("business_id")
    if not business_id:
        raise HTTPException(status_code=409, detail="Complete business setup first.")
    try:
        profile = auth_store.update_business_location(
            business_id,
            latitude=body.latitude,
            longitude=body.longitude,
            location_label=body.location_label,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return {
        "location": {
            "latitude": profile["latitude"],
            "longitude": profile["longitude"],
            "location_label": profile["location_label"],
        }
    }


@app.post("/api/staff/invite")
def invite_staff(request: Request, body: StaffInviteRequest):
    owner = request.state.user
    if owner["role"] != "OWNER":
        raise HTTPException(status_code=403, detail="Only the owner can invite staff.")
    if not owner.get("business_id"):
        raise HTTPException(status_code=409, detail="Complete business setup before inviting staff.")
    email = body.email.strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise HTTPException(status_code=422, detail="Enter a valid email address.")
    if auth_store.find_user_by_email(email):
        raise HTTPException(status_code=409, detail="This email already has an account.")
    try:
        invited = auth_store.create_user(
            email=email,
            role="WORKER",
            business_id=owner["business_id"],
            preferred_language=owner["preferred_language"],
        )
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=409, detail="This email already has an account.")
    return {
        "status": "invited",
        "user": invited,
        "message": "Ask this worker to create an account using the invited email address.",
    }


# ==========================================
# VISION ENGINE STATE (in-memory)
# ==========================================
scan_log: list[dict] = []
return_log: list[dict] = []  # Tracks returned products
last_engine_heartbeat: float = 0
latest_frame: bytes = b""  # Latest JPEG frame from engine.py


def _business_opening_balances() -> list[dict]:
    global _business_opening_balances_cache
    if _business_opening_balances_cache is None:
        _business_opening_balances_cache = [
            {
                "sku_id": sku_id,
                "zone_id": zone_id,
                "quantity": row.get("Inventory_Level", 0),
                "aliases": [
                    row.get("SKU_ID"),
                    row.get("Product_ID"),
                    row.get("Product_Name"),
                    row.get("Product ID"),
                ],
            }
            for (sku_id, zone_id), (_, row) in _legacy_latest_inventory_metadata().items()
        ]
    return _business_opening_balances_cache


def _ensure_business_projection(request: Request) -> dict | None:
    user = request.state.user
    business_id = user.get("business_id")
    if not business_id:
        return None
    if auth_store.get_profile(business_id) is None:
        raise HTTPException(status_code=409, detail="Complete business setup before recording inventory.")
    return event_pipeline.get_business_state(business_id)


def _projected_inventory_rows(request: Request) -> list[dict] | None:
    state = _ensure_business_projection(request)
    if state is None:
        return None
    latest_meta = _legacy_latest_inventory_metadata()
    result = []
    for balance in state["balances"]:
        metadata = latest_meta.get(
            (balance["sku_id"], balance["zone_id"]),
            (pd.Timestamp.min, {}),
        )[1]
        item = dict(metadata)
        item.update({
            "SKU_ID": balance["sku_id"],
            "Product_ID": str(metadata.get("Product_ID") or balance["sku_id"]),
            "Warehouse_ID": balance["zone_id"],
            "Inventory_Level": balance["available_qty"],
            "Quarantined_Inventory": balance["quarantined_qty"],
        })
        result.append(item)
    return result


# ==========================================
# SUPPLY CHAIN ENDPOINTS
# ==========================================
@app.get("/api/inventory")
def get_inventory_status(request: Request, limit: int = 50):
    try:
        data = _projected_inventory_rows(request)
        if data is None:
            data = load_data()
        data = data[:limit]
        return {"count": len(data), "data": data}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/inventory/warehouse-stats")
def get_warehouse_stats(request: Request):
    """Returns the top products from business-scoped inventory projections."""
    try:
        data = _projected_inventory_rows(request)
        if data is None:
            df = pd.DataFrame(load_data())
            latest = df.sort_values('Date').drop_duplicates(
                subset=['SKU_ID', 'Warehouse_ID'], keep='last'
            )
        else:
            latest = pd.DataFrame(data)
        
        result = {}
        if not latest.empty:
            for wh_id, group in latest.groupby('Warehouse_ID'):
                # Top 3 products by Units_Sold (most active) in this warehouse
                top = group.nlargest(3, 'Units_Sold')
                items = []
                for _, row in top.iterrows():
                    items.append({
                        "id": str(row.get('SKU_ID', '')),
                        "name": str(row.get('Product_ID', row.get('SKU_ID', ''))),
                        "stock": float(row.get('Inventory_Level', 0) or 0),
                        "safetyStock": float(row.get('Reorder_Point', 0) or 0),
                    })
                # Map WH_1 -> "WH 1" for the frontend zone keys
                zone_key = str(wh_id).replace('_', ' ')
                result[zone_key] = items
        
        state = event_pipeline.get_business_state(request.state.user["business_id"]) \
            if request.state.user.get("business_id") else {"zones": []}
        zone_states = list(state["zones"])
        business_size = "SMALL"
        business_id = request.state.user.get("business_id")
        profile = auth_store.get_profile(business_id) if business_id else None
        if profile:
            business_size = profile.get("business_size", "SMALL")
        configured_bays = {"SMALL": 0, "MEDIUM": 1, "BIG": 2}.get(business_size, 0)
        existing_zone_ids = {zone["zone_id"] for zone in zone_states}
        for bay_number in range(1, configured_bays + 1):
            zone_id = f"WH_1_BAY_{bay_number}"
            if zone_id not in existing_zone_ids:
                zone_states.append({
                    "zone_id": zone_id,
                    "occupancy_ratio": 0,
                    "color_state": "GREEN",
                    "has_quarantine": False,
                    "capacity_qty": 1000,
                })
            result.setdefault(zone_id.replace("_", " "), [])
        return {
            "warehouses": result,
            "zone_states": zone_states,
            "business_size": business_size,
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/kpis")
def get_dashboard_kpis(request: Request):
    """KPIs computed from the business projection when signed in."""
    try:
        data = _projected_inventory_rows(request)
        if data is None:
            data = load_data()
        total_records = len(data)
        stockout_count = sum(
            1 for row in data
            if (
                float(row.get("Inventory_Level", 0) or 0) <= 0
                if request.state.user.get("business_id")
                else row.get("Stockout_Flag") == 1
            )
        )
        inv_levels = [row.get("Inventory_Level", 0) for row in data if isinstance(row.get("Inventory_Level"), (int, float))]
        avg_inv = round(sum(inv_levels) / len(inv_levels), 2) if inv_levels else 0  # type: ignore
        business_id = request.state.user.get("business_id")
        skus = {
            str(row.get("SKU_ID") or row.get("Product_ID") or "")
            for row in data
            if row.get("SKU_ID") or row.get("Product_ID")
        }
        stock_value = None
        valued_skus = 0
        import_units_moved = 0.0
        expiry_risk_count = 0
        if business_id:
            costs = event_pipeline.latest_unit_costs(business_id)
            stock_value = 0.0
            for row in data:
                sku_id = str(row.get("SKU_ID") or row.get("Product_ID") or "")
                if sku_id not in costs:
                    continue
                stock_value += float(row.get("Inventory_Level", 0) or 0) * costs[sku_id]
            valued_skus = len(skus.intersection(costs))
            import_units_moved = sum(
                movement["inbound"] + movement["outbound"]
                for movement in event_pipeline.import_movement_history(business_id)
            )
            expiry_risk_count = len(
                get_expiry_alerts(request, horizon_days=30).get("lots", [])
            )

        return {
            "total_items_tracked": total_records,
            "stockout_events": stockout_count,
            "average_inventory_level": avg_inv,
            "returns_today": len(return_log),
            "active_skus": len(skus),
            "total_stock_value": round(stock_value, 2) if valued_skus else None,
            "valued_skus": valued_skus,
            "units_moved": round(import_units_moved, 2),
            "expiry_risk_count": expiry_risk_count,
        }
    except HTTPException:
        raise
    except Exception as e:
         raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/predict-stockout")
def predict_stockout_risk(features: SupplyChainFeatures):
    """
    DUMMY ML ENDPOINT FOR THE NEW DATASET:
    Calculates a fake risk based on Lead Times and Inventory vs Demand.
    Swap this for your PyTorch/XGBoost model when it's ready.
    """
    risk_factor = (features.forecasted_demand - features.inventory_levels) * features.supplier_lead_times
    
    if risk_factor > 100:
        risk_class = "High Risk of Stockout"
        action = "Initiate Emergency Reorder"
    elif risk_factor > 0:
        risk_class = "Moderate Risk"
        action = "Monitor Closely"
    else:
        risk_class = "Low Risk / Overstocked"
        action = "Delay Next Order"

    return {
        "status": "success",
        "prediction": {
            "risk_classification": risk_class,
            "confidence_score": round(random.uniform(0.75, 0.98), 2),  # type: ignore
            "suggested_action": action
        }
    }

@app.get("/api/inventory/search")
def search_inventory(request: Request, q: str = ""):
    """Fuzzy search across all inventory columns."""
    if not q.strip():
        return {"count": 0, "data": []}
    query = q.strip().lower()
    data = _projected_inventory_rows(request)
    if data is None:
        data = load_data()
    results = []
    for row in data:
        for val in row.values():
            if query in str(val).lower():
                results.append(row)
                break
    return {"count": len(results), "data": results[:100]}

@app.post("/api/inventory/scan")
def update_inventory_csv(action: ManualScanAction, request: Request):
    """Record a scan once and return the resulting business projection."""
    if action.quantity < 1:
        raise HTTPException(status_code=422, detail="Quantity must be at least one.")
    user = request.state.user
    business_id = user.get("business_id")
    if not business_id:
        raise HTTPException(status_code=409, detail="Complete business setup before scanning inventory.")
    event_type = "SCAN_OUT" if action.mode == "remove" else "SCAN_IN"
    try:
        receipt = event_pipeline.ingest_event(
            business_id=business_id,
            actor_user_id=user["user_id"],
            idempotency_key=action.idempotency_key or str(uuid.uuid4()),
            event_type=event_type,
            source="CAMERA_SCAN",
            payload={
                "sku_code": action.product_id,
                "batch_id": action.batch_id,
                "zone_id": action.zone_id,
                "device_id": action.device_id,
                "direction": "out" if event_type == "SCAN_OUT" else "in",
                "quantity": action.quantity,
                "captured_at": datetime.now(timezone.utc).isoformat(),
            },
        )
    except event_pipeline.LedgerLockedError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    state = event_pipeline.get_business_state(business_id)
    sku_id = (
        receipt.get("affected_skus", [{}])[0].get("sku_id")
        or action.product_id
    )
    normalized_item = (
        receipt.get("payload", {}).get("normalized_items", [{}])[0]
    )
    warehouse_id = normalized_item.get("zone_id") or action.zone_id or "MAIN"
    applied_quantity = float(
        normalized_item.get("applied_quantity", normalized_item.get("quantity", action.quantity))
    )
    balance = next(
        (
            item for item in state["balances"]
            if item["sku_id"] == sku_id
            and item["zone_id"] == warehouse_id
        ),
        None,
    )
    return {
        **receipt,
        "new_level": balance["available_qty"] if balance else 0,
        "product_id": action.product_id,
        "sku_id": sku_id,
        "warehouse_id": warehouse_id,
        "mode": action.mode,
        "quantity": applied_quantity,
    }


def _persist_inventory_cache() -> None:
    try:
        with open(CSV_PATH, "w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=_data_cache[0].keys())
            writer.writeheader()
            writer.writerows(_data_cache)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to write CSV: {exc}")


def _matching_inventory_rows(product_id: str) -> list[tuple[int, dict]]:
    query = product_id.strip().casefold()
    return [
        (index, row)
        for index, row in enumerate(_data_cache)
        if query
        and query
        in {
            str(row.get("Product_ID", "")).strip().casefold(),
            str(row.get("SKU_ID", "")).strip().casefold(),
            str(row.get("Product_Name", "")).strip().casefold(),
            str(row.get("Product ID", "")).strip().casefold(),
        }
    ]


def apply_inventory_change(
    product_id: str,
    mode: Literal["add", "remove", "return", "damage"],
    quantity: int,
    source: str,
) -> dict:
    global _data_cache
    if not _data_cache:
        load_data()

    matches = _matching_inventory_rows(product_id)
    if not matches:
        raise HTTPException(status_code=404, detail="Product ID not found in dataset.")

    def row_date(match: tuple[int, dict]) -> tuple[pd.Timestamp, int]:
        index, row = match
        parsed_date = pd.to_datetime(row.get("Date"), dayfirst=True, errors="coerce")
        if pd.isna(parsed_date):
            parsed_date = pd.Timestamp.min
        return parsed_date, index

    _, row = max(matches, key=row_date)
    previous_level = int(row.get("Inventory_Level", 0))
    if mode in {"remove", "damage"}:
        new_level = max(0, previous_level - quantity)
    else:
        new_level = previous_level + quantity
    changed_quantity = abs(previous_level - new_level)
    row["Inventory_Level"] = new_level

    try:
        _persist_inventory_cache()
        if source == "voice":
            if mode == "remove":
                event_type = "VOICE_SALE"
            elif mode == "damage":
                event_type = "INVENTORY_DAMAGED"
            else:
                event_type = "VOICE_ADJUSTMENT"
        else:
            event_type = "SCAN_OUT" if mode == "remove" else "SCAN_IN"
        event = event_ledger.append_event(
            event_type,
            {
                "product_id": str(row.get("Product_ID", "")),
                "sku_id": str(row.get("SKU_ID", "")),
                "warehouse_id": str(row.get("Warehouse_ID", "")),
                "mode": mode,
                "quantity": quantity,
                "changed_quantity": changed_quantity,
                "unit_cost": float(row.get("Unit_Cost", 0) or 0),
                "unit_price": float(row.get("Unit_Price", 0) or 0),
                "previous_level": previous_level,
                "new_level": new_level,
            },
            source,
        )
    except Exception:
        row["Inventory_Level"] = previous_level
        _persist_inventory_cache()
        raise

    if mode == "return":
        return_log.append({
            "product_id": str(row.get("Product_ID", "")),
            "sku_id": str(row.get("SKU_ID", "")),
            "warehouse_id": str(row.get("Warehouse_ID", "")),
            "timestamp": pd.Timestamp.now().isoformat(),
            "previous_level": previous_level,
            "new_level": new_level,
        })

    return {
        "status": "returned" if mode == "return" else "success",
        "event_id": event["event_id"],
        "new_level": new_level,
        "warehouse_id": str(row.get("Warehouse_ID", "")),
        "product_name": str(row.get("Product_Name") or row.get("Product_ID", "Unknown")),
        "product_id": str(row.get("Product_ID", "")),
        "sku_id": str(row.get("SKU_ID", "")),
        "quantity": quantity,
        "mode": mode,
    }


@app.get("/api/events")
def get_events(
    request: Request,
    limit: int = 50,
    source: str | None = None,
    include_payload: bool = True,
):
    if limit < 1 or limit > 500:
        raise HTTPException(status_code=422, detail="Limit must be between 1 and 500.")
    business_id = request.state.user.get("business_id")
    if not business_id:
        return {"data": []}
    if source and source not in event_pipeline.EVENT_SOURCES:
        raise HTTPException(status_code=422, detail="Unsupported event source filter.")
    return {
        "data": event_pipeline.list_business_events(
            business_id,
            limit=limit,
            source=source,
            include_payload=include_payload,
        )
    }


def _refresh_forecast_after_import(business_id: str, event_id: str) -> None:
    try:
        result = forecast_service.run_forecast(
            business_id=business_id,
            horizon_days=7,
        )
    except ValueError as exc:
        logger.info("Forecast refresh skipped for import event %s: %s", event_id, exc)
        event_pipeline.publish_business_delta(
            business_id,
            {
                "event_id": event_id,
                "forecast_refresh_error": str(exc),
            },
        )
        return
    event_pipeline.publish_business_delta(
        business_id,
        {
            "event_id": event_id,
            "forecast_refreshed": True,
            "forecast_run_id": result["run_id"],
        },
    )


@app.post("/api/import")
def import_business_data(
    body: ImportBatchRequest,
    request: Request,
    background_tasks: BackgroundTasks,
):
    user = request.state.user
    if user["role"] not in {"OWNER", "ANALYST"}:
        raise HTTPException(status_code=403, detail="Only owners or analysts can import business data.")
    business_id = user.get("business_id")
    if not business_id or auth_store.get_profile(business_id) is None:
        raise HTTPException(status_code=409, detail="Complete business setup before importing data.")
    normalized_rows = []
    for row_number, row in enumerate(body.items, start=1):
        if not isinstance(row, dict):
            raise HTTPException(status_code=422, detail=f"Import row {row_number} must be an object.")
        sku = str(
            row.get("sku_code") or row.get("sku_id") or row.get("product_id")
            or row.get("item") or row.get("name") or ""
        ).strip()
        try:
            quantity = float(row.get("quantity"))
        except (TypeError, ValueError):
            raise HTTPException(status_code=422, detail=f"Import row {row_number} has an invalid quantity.")
        direction = str(row.get("direction") or "").casefold()
        if not sku:
            raise HTTPException(status_code=422, detail=f"Import row {row_number} has no product name.")
        if not np.isfinite(quantity) or quantity <= 0:
            raise HTTPException(status_code=422, detail=f"Import row {row_number} quantity must be greater than zero.")
        if direction not in {"in", "out"}:
            raise HTTPException(status_code=422, detail=f"Import row {row_number} needs an IN or OUT direction.")
        for date_key in ("business_date", "expiry_date"):
            date_value = row.get(date_key)
            if date_value:
                try:
                    date.fromisoformat(str(date_value)[:10])
                except ValueError:
                    raise HTTPException(status_code=422, detail=f"Import row {row_number} has an invalid {date_key}.")
        normalized_rows.append({
            **row,
            "sku_code": sku,
            "item": sku,
            "name": sku,
            "quantity": quantity,
            "direction": direction,
        })

    normalized_rows = [
        row for _, row in sorted(
            enumerate(normalized_rows),
            key=lambda indexed: (
                str(indexed[1].get("business_date") or ""),
                indexed[0],
            ),
        )
    ]
    try:
        receipt = event_pipeline.ingest_event(
            business_id=business_id,
            actor_user_id=user["user_id"],
            idempotency_key=f"import:{body.import_batch_id}",
            event_type="DATA_IMPORT",
            source=body.source,
            payload={
                "import_batch_id": body.import_batch_id,
                "importBatchId": body.import_batch_id,
                "items": normalized_rows,
            },
        )
    except event_pipeline.LedgerLockedError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    forecast_refresh_scheduled = bool(
        receipt.get("projection_applied")
        and any(row["direction"] == "out" for row in normalized_rows)
    )
    if forecast_refresh_scheduled:
        background_tasks.add_task(
            _refresh_forecast_after_import,
            business_id,
            receipt["event_id"],
        )
    today = date.today()
    expiring_soon = 0
    for row in normalized_rows:
        expiry_value = row.get("expiry_date")
        if not expiry_value:
            continue
        expiry_date = date.fromisoformat(str(expiry_value)[:10])
        if 0 <= (expiry_date - today).days <= 30:
            expiring_soon += 1
    return {
        "import_batch_id": body.import_batch_id,
        "importBatchId": body.import_batch_id,
        "event_id": receipt["event_id"],
        "source": body.source,
        "rows_total": len(normalized_rows),
        "rows_in": sum(row["direction"] == "in" for row in normalized_rows),
        "rows_out": sum(row["direction"] == "out" for row in normalized_rows),
        "expiring_soon": expiring_soon,
        "undo_available": receipt["undo_available"],
        "undo_expires_at": receipt["undo_expires_at"],
        "forecast_refresh_scheduled": forecast_refresh_scheduled,
        "warnings": receipt["warnings"],
    }


@app.get("/api/import/history")
def get_import_history(request: Request):
    business_id = request.state.user.get("business_id")
    if not business_id:
        raise HTTPException(status_code=409, detail="Complete business setup first.")
    return {"data": event_pipeline.list_import_batches(business_id)}


@app.get("/api/import/movements")
def get_import_movements(request: Request):
    business_id = request.state.user.get("business_id")
    if not business_id:
        raise HTTPException(status_code=409, detail="Complete business setup first.")
    return {"data": event_pipeline.import_movement_history(business_id)}


@app.post("/api/import/{import_batch_id}/undo")
def undo_import_batch(
    import_batch_id: str,
    request: Request,
    background_tasks: BackgroundTasks,
):
    business_id = request.state.user.get("business_id")
    if not business_id:
        raise HTTPException(status_code=409, detail="Complete business setup first.")
    try:
        receipt = event_pipeline.undo_import_batch(business_id, import_batch_id)
        background_tasks.add_task(
            _refresh_forecast_after_import,
            business_id,
            receipt.get("event_id", import_batch_id),
        )
        return receipt
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except TimeoutError as exc:
        raise HTTPException(status_code=410, detail=str(exc))
    except (event_pipeline.LedgerLockedError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@app.post("/api/documents/classify")
def classify_scanned_document(body: DocumentClassifyRequest, request: Request):
    business_id = request.state.user.get("business_id")
    classification_context = {
        "known_suppliers": [],
        "known_customers": [],
        "last_purchase_costs": {},
        "business_name": None,
    }
    if business_id:
        profile = auth_store.get_profile(business_id)
        if profile:
            classification_context["business_name"] = profile.get("business_name")
        with closing(sqlite3.connect(event_ledger.DATABASE_PATH)) as connection, connection:
            connection.row_factory = sqlite3.Row
            suppliers = connection.execute(
                """
                SELECT supplier_name, phone FROM suppliers
                WHERE business_id = ?
                """,
                (business_id,),
            ).fetchall()
            shipments = connection.execute(
                """
                SELECT payload_json FROM events
                WHERE business_id = ? AND event_type = 'TRUCK_DISPATCHED'
                  AND status IN ('APPLIED', 'PENDING_CONFIRMATION')
                ORDER BY created_at DESC LIMIT 1000
                """,
                (business_id,),
            ).fetchall()
            rates = connection.execute(
                """
                SELECT h.sku_id, h.unit_cost, h.created_at
                FROM supplier_rate_history h
                JOIN suppliers s ON s.supplier_id = h.supplier_id
                WHERE s.business_id = ?
                ORDER BY h.created_at DESC
                """,
                (business_id,),
            ).fetchall()
            aliases = connection.execute(
                """
                SELECT alias_norm, sku_id FROM sku_aliases
                WHERE business_id = ?
                """,
                (business_id,),
            ).fetchall()
        classification_context["known_suppliers"] = [
            {"name": row["supplier_name"], "phone": row["phone"]}
            for row in suppliers
        ]
        customers = {}
        for row in shipments:
            try:
                payload = json.loads(row["payload_json"])
            except (TypeError, json.JSONDecodeError):
                continue
            name = payload.get("customer_name") or payload.get("destination")
            if name:
                customers[str(name).casefold()] = {"name": str(name)}
        classification_context["known_customers"] = list(customers.values())
        costs = {}
        for row in rates:
            costs.setdefault(str(row["sku_id"]), float(row["unit_cost"]))
        for row in aliases:
            if row["sku_id"] in costs:
                costs[str(row["alias_norm"])] = costs[row["sku_id"]]
        classification_context["last_purchase_costs"] = costs
    try:
        return document_intake.classify_document(
            body.ocr_text,
            **classification_context,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@app.post("/api/expiry/scan-extract")
def extract_scanned_expiry(body: ExpiryScanRequest, request: Request):
    profile = auth_store.get_profile(request.state.user.get("business_id"))
    try:
        return expiry_engine.extract_expiry(
            barcode=body.barcode,
            ocr_text=body.ocr_text,
            expiry_date=body.expiry_date,
            expiry_source=body.expiry_source,
            expiry_confidence=body.expiry_confidence,
            manufacture_date=body.manufacture_date,
            batch_code=body.batch_code,
            category=profile.get("business_category", "") if profile else "",
            product_name=body.product_name,
            storage_class=body.storage_class or "",
            shelf_life_days=body.shelf_life_days,
            temperature_c=body.temperature_c,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


class InventoryLotUpdateRequest(BaseModel):
    sku_id: Optional[str] = Field(default=None, min_length=1, max_length=120)
    batch_code: Optional[str] = Field(default=None, min_length=1, max_length=120)
    qty_remaining: Optional[float] = Field(default=None, ge=0)
    quarantined_qty: Optional[float] = Field(default=None, ge=0)
    zone_id: Optional[str] = Field(default=None, min_length=1, max_length=60)
    rack_id: Optional[str] = Field(default=None, min_length=1, max_length=60)
    bin_code: Optional[str] = Field(default=None, min_length=1, max_length=80)
    expiry_date: Optional[str] = None
    manufacture_date: Optional[str] = None


@app.put("/api/inventory/lots/{lot_id}")
def update_inventory_lot(lot_id: str, body: InventoryLotUpdateRequest, request: Request):
    user = request.state.user
    business_id = user.get("business_id")
    if not business_id:
        raise HTTPException(status_code=409, detail="Complete business setup first.")
    now_iso = datetime.now(timezone.utc).isoformat()
    with closing(sqlite3.connect(event_ledger.DATABASE_PATH)) as connection, connection:
        connection.row_factory = sqlite3.Row
        existing = connection.execute(
            "SELECT * FROM inventory_lots WHERE business_id = ? AND lot_id = ?",
            (business_id, lot_id),
        ).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Batch not found.")

        old_sku = existing["sku_id"]
        old_batch = existing["batch_code"]
        old_zone = existing["zone_id"]
        old_qty = float(existing["qty_remaining"] or 0)
        old_quarantined = float(existing["quarantined_qty"] or 0)

        new_sku = (body.sku_id if body.sku_id is not None else old_sku).strip()
        new_batch = (body.batch_code if body.batch_code is not None else old_batch).strip()
        new_zone = (body.zone_id if body.zone_id is not None else old_zone).strip()
        new_rack = (body.rack_id if body.rack_id is not None else existing["rack_id"]).strip()
        new_bin = (body.bin_code if body.bin_code is not None else existing["bin_code"]).strip()
        new_qty = float(body.qty_remaining if body.qty_remaining is not None else old_qty)
        new_quarantined = float(
            body.quarantined_qty if body.quarantined_qty is not None else old_quarantined
        )
        new_expiry = (
            (body.expiry_date.strip() or None)
            if body.expiry_date is not None
            else existing["expiry_date"]
        )
        new_mfg = (
            (body.manufacture_date.strip() or None)
            if body.manufacture_date is not None
            else existing["manufacture_date"]
        )
        new_effective_expiry = new_expiry

        try:
            connection.execute(
                """
                UPDATE inventory_lots
                SET sku_id = ?, batch_code = ?, zone_id = ?, rack_id = ?, bin_code = ?,
                    qty_remaining = ?, quarantined_qty = ?, manufacture_date = ?,
                    expiry_date = ?, effective_expiry_at = ?, updated_at = ?
                WHERE business_id = ? AND lot_id = ?
                """,
                (
                    new_sku, new_batch, new_zone, new_rack, new_bin,
                    new_qty, new_quarantined, new_mfg,
                    new_expiry, new_effective_expiry, now_iso,
                    business_id, lot_id,
                ),
            )
        except sqlite3.IntegrityError:
            raise HTTPException(
                status_code=409,
                detail="Another batch already exists with that SKU, batch code, zone, rack, and bin.",
            )

        # Adjust balance & batch projection tables by the delta
        for sku_id, zone_id, batch_id, dq, dquar in (
            (old_sku, old_zone, old_batch, -old_qty, -old_quarantined),
            (new_sku, new_zone, new_batch, new_qty, new_quarantined),
        ):
            connection.execute(
                """
                INSERT INTO inventory_balances
                    (business_id, sku_id, zone_id, available_qty, quarantined_qty, updated_at)
                VALUES (?, ?, ?, MAX(0, ?), MAX(0, ?), ?)
                ON CONFLICT(business_id, sku_id, zone_id) DO UPDATE SET
                    available_qty = MAX(0, available_qty + ?),
                    quarantined_qty = MAX(0, quarantined_qty + ?),
                    updated_at = excluded.updated_at
                """,
                (business_id, sku_id, zone_id, dq, dquar, now_iso, dq, dquar),
            )
            connection.execute(
                """
                INSERT INTO inventory_batches
                    (business_id, sku_id, batch_id, zone_id, available_qty, quarantined_qty, status, updated_at)
                VALUES (?, ?, ?, ?, MAX(0, ?), MAX(0, ?), 'AVAILABLE', ?)
                ON CONFLICT(business_id, sku_id, batch_id, zone_id) DO UPDATE SET
                    available_qty = MAX(0, available_qty + ?),
                    quarantined_qty = MAX(0, quarantined_qty + ?),
                    updated_at = excluded.updated_at
                """,
                (business_id, sku_id, batch_id, zone_id, dq, dquar, now_iso, dq, dquar),
            )

        updated = connection.execute(
            "SELECT * FROM inventory_lots WHERE business_id = ? AND lot_id = ?",
            (business_id, lot_id),
        ).fetchone()
    lot_dict = dict(updated)
    return {"lot": {**lot_dict, **expiry_engine.classify_expiry(lot_dict)}}


@app.delete("/api/inventory/lots/{lot_id}")
def delete_inventory_lot(lot_id: str, request: Request):
    user = request.state.user
    business_id = user.get("business_id")
    if not business_id:
        raise HTTPException(status_code=409, detail="Complete business setup first.")
    now_iso = datetime.now(timezone.utc).isoformat()
    with closing(sqlite3.connect(event_ledger.DATABASE_PATH)) as connection, connection:
        connection.row_factory = sqlite3.Row
        existing = connection.execute(
            "SELECT * FROM inventory_lots WHERE business_id = ? AND lot_id = ?",
            (business_id, lot_id),
        ).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Batch not found.")

        old_sku = existing["sku_id"]
        old_batch = existing["batch_code"]
        old_zone = existing["zone_id"]
        old_qty = float(existing["qty_remaining"] or 0)
        old_quarantined = float(existing["quarantined_qty"] or 0)

        connection.execute(
            "DELETE FROM inventory_lots WHERE business_id = ? AND lot_id = ?",
            (business_id, lot_id),
        )
        connection.execute(
            """
            UPDATE inventory_balances
            SET available_qty = MAX(0, available_qty - ?),
                quarantined_qty = MAX(0, quarantined_qty - ?),
                updated_at = ?
            WHERE business_id = ? AND sku_id = ? AND zone_id = ?
            """,
            (old_qty, old_quarantined, now_iso, business_id, old_sku, old_zone),
        )
        connection.execute(
            """
            UPDATE inventory_batches
            SET available_qty = MAX(0, available_qty - ?),
                quarantined_qty = MAX(0, quarantined_qty - ?),
                updated_at = ?
            WHERE business_id = ? AND sku_id = ? AND batch_id = ? AND zone_id = ?
            """,
            (old_qty, old_quarantined, now_iso, business_id, old_sku, old_batch, old_zone),
        )
        connection.execute(
            """
            DELETE FROM inventory_batches
            WHERE business_id = ? AND sku_id = ? AND batch_id = ? AND zone_id = ?
              AND available_qty <= 0 AND quarantined_qty <= 0
            """,
            (business_id, old_sku, old_batch, old_zone),
        )
    return {"deleted": True, "lot_id": lot_id, "sku_id": old_sku, "batch_code": old_batch}


@app.get("/api/expiry/alerts")
def get_expiry_alerts(
    request: Request,
    horizon_days: int = 30,
    business_id: str | None = None,
    include_unknown: bool = False,
    include_all: bool = False,
):
    user_business_id = request.state.user.get("business_id")
    if not user_business_id:
        raise HTTPException(status_code=409, detail="Complete business setup first.")
    if business_id and business_id != user_business_id:
        raise HTTPException(status_code=403, detail="You can only view your business lots.")
    if horizon_days < 0 or horizon_days > 3650:
        raise HTTPException(status_code=422, detail="horizon_days must be between 0 and 3650.")
    expiry_date_sql = "date(COALESCE(NULLIF(effective_expiry_at, ''), NULLIF(expiry_date, '')))"
    query = """
        SELECT * FROM inventory_lots
        WHERE business_id = ? AND (qty_remaining > 0 OR quarantined_qty > 0)
    """
    params: tuple = (user_business_id,)
    if not include_all:
        expiry_cutoff = (date.today() + timedelta(days=horizon_days)).isoformat()
        query += f" AND ({expiry_date_sql} <= ?"
        params += (expiry_cutoff,)
        if include_unknown:
            query += f" OR {expiry_date_sql} IS NULL"
        query += ")"
    query += """
        ORDER BY COALESCE(effective_expiry_at, expiry_date), zone_id, rack_id, bin_code
    """
    with closing(sqlite3.connect(event_ledger.DATABASE_PATH)) as connection, connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(query, params).fetchall()
    lots = []
    for row in rows:
        lot = dict(row)
        expiry_state = expiry_engine.classify_expiry(lot)
        days = expiry_state["days_to_expiry"]
        if include_all or (days is not None and (days <= horizon_days or days < 0)) or (
            days is None and include_unknown
        ):
            lots.append({**lot, **expiry_state})
    return {"business_id": user_business_id, "horizon_days": horizon_days, "lots": lots}


@app.get("/api/market/dashboard-feed")
def get_market_dashboard_feed(
    request: Request,
    limit: int = 5,
    business_id: str | None = None,
):
    user_business_id = request.state.user.get("business_id")
    if not user_business_id:
        raise HTTPException(status_code=409, detail="Complete business setup first.")
    if business_id and business_id != user_business_id:
        raise HTTPException(status_code=403, detail="You can only view your business market feed.")
    if limit < 1 or limit > market_intelligence.FEED_MAX_ITEMS:
        raise HTTPException(status_code=422, detail="limit must be between 1 and 5.")
    return market_intelligence.dashboard_feed(
        event_ledger.DATABASE_PATH,
        user_business_id,
        limit,
    )


@app.get("/api/market/map")
def get_market_map(
    request: Request,
    commodity: str = "wheat",
    lat: float | None = None,
    lon: float | None = None,
    radius_km: float | None = None,
    state: str | None = None,
):
    business_id = request.state.user.get("business_id")
    if not business_id:
        raise HTTPException(status_code=409, detail="Complete business setup first.")
    if (lat is None) != (lon is None):
        raise HTTPException(status_code=422, detail="Provide both lat and lon coordinates.")
    if radius_km is not None and (not np.isfinite(radius_km) or radius_km < 0 or radius_km > 20050):
        raise HTTPException(status_code=422, detail="radius_km must be between 0 and 20050.")
    try:
        return market_intelligence.map_data(
            event_ledger.DATABASE_PATH,
            business_id,
            commodity,
            lat,
            lon,
            radius_km,
            state,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@app.get("/api/market/mandi/{mandi_id}/details")
def get_mandi_details(mandi_id: str, request: Request, commodity: str):
    business_id = request.state.user.get("business_id")
    if not business_id:
        raise HTTPException(status_code=409, detail="Complete business setup first.")
    try:
        return market_intelligence.mandi_details(
            event_ledger.DATABASE_PATH,
            business_id,
            mandi_id,
            commodity,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@app.get("/api/shops")
def list_business_shops(request: Request):
    business_id = request.state.user.get("business_id")
    if not business_id:
        raise HTTPException(status_code=409, detail="Complete business setup first.")
    return {"shops": auth_store.list_shops(business_id)}


@app.post("/api/shops")
def create_business_shop(body: ShopCreateRequest, request: Request):
    user = request.state.user
    business_id = user.get("business_id")
    if not business_id:
        raise HTTPException(status_code=409, detail="Complete business setup first.")
    if user["role"] not in {"OWNER", "ANALYST"}:
        raise HTTPException(status_code=403, detail="Only owners and analysts can add shops or godowns.")
    try:
        shop = auth_store.create_shop(
            business_id,
            name=body.name,
            shop_type=body.shop_type,
            city=body.city,
            zone_id=body.zone_id,
            latitude=body.latitude,
            longitude=body.longitude,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return {"shop": shop}


@app.put("/api/shops/{shop_id}")
def update_business_shop(shop_id: str, body: ShopUpdateRequest, request: Request):
    user = request.state.user
    business_id = user.get("business_id")
    if not business_id:
        raise HTTPException(status_code=409, detail="Complete business setup first.")
    if user["role"] not in {"OWNER", "ANALYST"}:
        raise HTTPException(status_code=403, detail="Only owners and analysts can update shops or godowns.")
    try:
        shop = auth_store.update_shop(
            business_id,
            shop_id,
            name=body.name,
            shop_type=body.shop_type,
            city=body.city,
            zone_id=body.zone_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return {"shop": shop}


@app.delete("/api/shops/{shop_id}")
def delete_business_shop(shop_id: str, request: Request):
    user = request.state.user
    business_id = user.get("business_id")
    if not business_id:
        raise HTTPException(status_code=409, detail="Complete business setup first.")
    if user["role"] not in {"OWNER", "ANALYST"}:
        raise HTTPException(status_code=403, detail="Only owners and analysts can delete shops or godowns.")
    try:
        return auth_store.delete_shop(business_id, shop_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.get("/api/wms/godowns")
def get_wms_godowns(request: Request):
    business_id = request.state.user.get("business_id")
    if not business_id:
        raise HTTPException(status_code=409, detail="Complete business setup first.")
    return {"godowns": wms_dispatch.list_godowns(business_id)}


@app.get("/api/wms/trucks")
def get_wms_trucks(request: Request):
    business_id = request.state.user.get("business_id")
    if not business_id:
        raise HTTPException(status_code=409, detail="Complete business setup first.")
    return {"trucks": wms_dispatch.list_trucks(business_id)}


@app.post("/api/wms/trucks")
def create_wms_truck(body: WmsTruckCreateRequest, request: Request):
    user = request.state.user
    business_id = user.get("business_id")
    if not business_id:
        raise HTTPException(status_code=409, detail="Complete business setup first.")
    if user["role"] not in {"OWNER", "ANALYST"}:
        raise HTTPException(status_code=403, detail="Only owners and analysts can add trucks.")
    return {"truck": wms_dispatch.add_truck(business_id, **body.dict())}


@app.patch("/api/wms/trucks/{truck_id}/status")
def patch_wms_truck_status(truck_id: str, body: WmsTruckStatusRequest, request: Request):
    user = request.state.user
    business_id = user.get("business_id")
    if not business_id:
        raise HTTPException(status_code=409, detail="Complete business setup first.")
    if user["role"] not in {"OWNER", "ANALYST"}:
        raise HTTPException(status_code=403, detail="Only owners and analysts can update truck status.")
    try:
        return {"truck": wms_dispatch.update_truck_status(business_id, truck_id, body.status)}
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@app.get("/api/wms/orders")
def get_wms_orders(request: Request, limit: int = 20):
    business_id = request.state.user.get("business_id")
    if not business_id:
        raise HTTPException(status_code=409, detail="Complete business setup first.")
    return {"orders": wms_dispatch.list_dispatch_orders(business_id, limit=min(100, max(1, limit)))}


@app.patch("/api/wms/orders/{order_id}/status")
def patch_wms_order_status(order_id: str, body: OrderStatusUpdateRequest, request: Request):
    business_id = request.state.user.get("business_id")
    if not business_id:
        raise HTTPException(status_code=409, detail="Complete business setup first.")
    try:
        return wms_dispatch.update_dispatch_order_status(business_id, order_id, body.status)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@app.post("/api/wms/pitch-warehouse")
def pitch_warehouse(body: PitchWarehouseRequest, request: Request):
    business_id = request.state.user.get("business_id")
    if not business_id:
        raise HTTPException(status_code=409, detail="Complete business setup first.")
    return wms_dispatch.pitch_warehouse_locations(
        business_id,
        current_lat=body.current_lat,
        current_lng=body.current_lng,
    )


@app.get("/api/alerts/live")
def get_live_business_alerts(request: Request):
    business_id = request.state.user.get("business_id")
    if not business_id:
        raise HTTPException(status_code=409, detail="Complete business setup first.")
    return alerts_engine.get_live_alerts(business_id)


@app.post("/api/alerts/custom")
def create_custom_business_alert(body: CustomAlertRequest, request: Request):
    business_id = request.state.user.get("business_id")
    if not business_id:
        raise HTTPException(status_code=409, detail="Complete business setup first.")
    try:
        alert = alerts_engine.create_custom_alert(
            business_id,
            title=body.title,
            detail=body.detail,
            alert_type=body.alert_type,
            severity=body.severity,
            source=body.source,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return {"alert": alert}


@app.delete("/api/alerts/custom/{alert_id}")
def delete_custom_business_alert(alert_id: str, request: Request):
    business_id = request.state.user.get("business_id")
    if not business_id:
        raise HTTPException(status_code=409, detail="Complete business setup first.")
    try:
        return alerts_engine.delete_custom_alert(business_id, alert_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.get("/api/forecast/growth")
def get_growth_forecast(request: Request, language: str = "en", horizon_days: int = 30):
    business_id = request.state.user.get("business_id")
    if not business_id:
        raise HTTPException(status_code=409, detail="Complete business setup first.")
    return growth_forecaster.compute_business_growth_forecast(
        business_id,
        horizon_days=max(7, min(90, horizon_days)),
        language=language,
    )


@app.post("/api/assistant/ask")
def ask_business_assistant(body: AssistantAskRequest, request: Request):
    business_id = request.state.user.get("business_id")
    if not business_id:
        raise HTTPException(status_code=409, detail="Complete business setup first.")
    try:
        return assistant_engine.answer_question(
            business_id,
            body.question,
            language=body.language,
            history=body.history,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@app.post("/api/wms/bill-out")
def execute_wms_bill_out(body: WmsBillOutRequest, request: Request):
    user = request.state.user
    business_id = user.get("business_id")
    if not business_id:
        raise HTTPException(status_code=409, detail="Complete business setup first.")
    plan = wms_dispatch.plan_bill_out(
        business_id,
        customer_name=body.customer_name,
        delivery_address=body.delivery_address,
        items=body.items,
        delivery_lat=body.delivery_lat,
        delivery_lng=body.delivery_lng,
        strategy=body.strategy,
        reference_date=body.reference_date,
    )
    if not body.commit:
        return {"status": "PREVIEW", **plan}
    if not plan["allocated_batches"]:
        return {"status": "NEEDS_REVIEW", **plan}
    pick_items = [
        {
            "sku_code": b["sku_id"],
            "batch_id": b["batch_no"],
            "lot_id": b["lot_id"],
            "zone_id": b["zone_id"],
            "rack_id": b["rack_id"],
            "bin_code": b["bin_code"],
            "quantity": b["qty_allocated"],
        }
        for b in plan["allocated_batches"]
    ]
    try:
        receipt = event_pipeline.ingest_event(
            business_id=business_id,
            actor_user_id=user["user_id"],
            idempotency_key=body.idempotency_key or str(uuid.uuid4()),
            event_type="DISPATCH",
            source="API",
            payload={
                "buyer": body.customer_name,
                "destination": body.delivery_address,
                "route": ", ".join(r["godown_name"] for r in plan["routes"]),
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "FEFO_compliant": plan["FEFO_compliant"],
                "allocated_batches": plan["allocated_batches"],
                "assigned_trucks": plan["truck_plan"]["trucks"],
                "items": pick_items,
            },
        )
    except event_pipeline.LedgerLockedError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))

    order_meta = wms_dispatch.record_dispatch_order(
        business_id,
        plan,
        event_id=receipt.get("event_id"),
        status="DISPATCHED" if plan["shortfall_qty"] <= 1e-6 else "PARTIAL_DISPATCH",
    )
    return {**plan, **order_meta, "event_id": receipt.get("event_id")}


@app.post("/api/dispatch/plan-pick")
def plan_dispatch_pick(body: DispatchPlanRequest, request: Request):
    user = request.state.user
    business_id = user.get("business_id")
    if not business_id:
        raise HTTPException(status_code=409, detail="Complete business setup first.")
    if body.manager_override and user["role"] != "OWNER":
        raise HTTPException(status_code=403, detail="Only an owner can override expiry pick warnings.")
    transit = expiry_engine.estimate_transit(
        transit_days_p50=body.transit_days_p50,
        transit_days_p90=body.transit_days_p90,
        distance_km=body.distance_km,
        delay_probability=body.delay_probability,
    )
    strict_contract = bool(body.strict_buyer_contract and not body.manager_override)
    pick_plans = []
    pick_items = []
    for requested in body.items:
        sku_code = str(
            requested.get("sku_id") or requested.get("sku_code") or requested.get("name") or ""
        ).strip()
        try:
            quantity = float(requested.get("quantity", requested.get("qty", 0)))
        except (TypeError, ValueError):
            raise HTTPException(status_code=422, detail="Every dispatch item needs a numeric quantity.")
        if not sku_code or quantity <= 0 or not np.isfinite(quantity):
            raise HTTPException(status_code=422, detail="Every dispatch item needs a SKU and positive quantity.")
        normalized_sku = re.sub(r"[^a-z0-9]", "", sku_code.casefold())
        zone_id = str(requested.get("zone_id") or "").strip()
        with closing(sqlite3.connect(event_ledger.DATABASE_PATH)) as connection, connection:
            connection.row_factory = sqlite3.Row
            alias = connection.execute(
                """
                SELECT sku_id FROM sku_aliases
                WHERE business_id = ? AND alias_norm = ?
                """,
                (business_id, normalized_sku),
            ).fetchone()
            sku_id = str(alias["sku_id"]) if alias else sku_code.upper()
            query = """
                SELECT * FROM inventory_lots
                WHERE business_id = ? AND UPPER(sku_id) = UPPER(?)
                  AND quarantined_qty = 0
            """
            parameters: list[object] = [business_id, sku_id]
            if zone_id:
                query += " AND zone_id = ?"
                parameters.append(zone_id)
            lot_rows = connection.execute(query, parameters).fetchall()
            # Lookup latest unit cost from supplier rate history if not supplied
            item_cost = requested.get("unit_cost_inr") or body.unit_cost_inr or 0.0
            if not item_cost:
                rate_row = connection.execute(
                    """
                    SELECT r.unit_cost
                    FROM supplier_rate_history r
                    JOIN suppliers s ON s.supplier_id = r.supplier_id
                    WHERE s.business_id = ? AND UPPER(r.sku_id) = UPPER(?) AND r.unit_cost > 0
                    ORDER BY r.created_at DESC LIMIT 1
                    """,
                    (business_id, sku_id),
                ).fetchone()
                if rate_row:
                    item_cost = float(rate_row["unit_cost"])

        plan = expiry_engine.allocate_dispatch_batches(
            [dict(row) for row in lot_rows],
            quantity,
            reference_date=requested.get("reference_date") or body.reference_date,
            buyer_avg_daily_take_units=(
                requested.get("buyer_avg_daily_take_units")
                if requested.get("buyer_avg_daily_take_units") is not None
                else body.buyer_avg_daily_take_units
            ),
            avg_daily_sales_units=(
                requested.get("avg_daily_sales_units")
                if requested.get("avg_daily_sales_units") is not None
                else body.avg_daily_sales_units
            ),
            unit_cost_inr=float(item_cost or 0.0),
            shelf_life_days_total=(
                requested.get("shelf_life_days_total") or body.shelf_life_days_total
            ),
            route_name=body.route_name,
            buyer_name=body.destination,
            strict_buyer_contract=strict_contract,
            min_shelf_life_days=body.min_shelf_life_days,
            transit_days_p50=transit["transit_days_p50"],
        )
        pick_plans.append({"sku_id": sku_id, "requested_quantity": quantity, **plan})
        for lot in plan["chosen_lots"]:
            pick_items.append({
                "sku_code": lot.get("sku_id") or sku_id,
                "batch_id": lot["batch_code"],
                "lot_id": lot["lot_id"],
                "zone_id": lot["zone_id"],
                "rack_id": lot["rack_id"],
                "bin_code": lot["bin_code"],
                "quantity": lot["quantity"],
            })

    all_allocated = [b for plan in pick_plans for b in plan["allocated_batches"]]
    all_rejected = [r for plan in pick_plans for r in plan["rejected_batches"]]
    all_needs_review = [r for plan in pick_plans for r in plan["needs_review"]]
    all_warnings = [w for plan in pick_plans for w in plan["warnings"]]
    total_shortfall = round(sum(plan["shortfall_qty"] for plan in pick_plans), 4)
    fefo_compliant = bool(pick_plans) and all(plan["FEFO_compliant"] for plan in pick_plans if plan["allocated_batches"])

    if not pick_items:
        return {
            "status": "NEEDS_REVIEW",
            "destination": body.destination,
            "route": body.route_name or body.destination,
            "transit_estimate": transit,
            "plans": pick_plans,
            "allocated_batches": all_allocated,
            "chosen_lots": [],
            "shortfall_qty": total_shortfall,
            "needs_review": all_needs_review,
            "rejected_batches": all_rejected,
            "FEFO_compliant": False,
            "warnings": all_warnings,
            "risk_badge": "RED",
            "event_id": None,
            "undo_available": False,
        }

    dispatch_timestamp = datetime.now(timezone.utc).isoformat()
    try:
        receipt = event_pipeline.ingest_event(
            business_id=business_id,
            actor_user_id=user["user_id"],
            idempotency_key=body.idempotency_key or str(uuid.uuid4()),
            event_type="DISPATCH",
            source="API",
            payload={
                "buyer": body.destination,
                "destination": body.destination,
                "route": body.route_name or body.destination,
                "timestamp": dispatch_timestamp,
                "FEFO_compliant": fefo_compliant,
                "transit_estimate": transit,
                "allocated_batches": all_allocated,
                "rejected_batches": all_rejected,
                "needs_review": all_needs_review,
                "shortfall_qty": total_shortfall,
                "items": pick_items,
            },
        )
    except event_pipeline.LedgerLockedError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))

    chosen_lots = [lot for plan in pick_plans for lot in plan["chosen_lots"]]
    risk_badge = (
        "RED" if any(plan["risk_badge"] == "RED" for plan in pick_plans)
        else "YELLOW" if any(plan["risk_badge"] == "YELLOW" for plan in pick_plans)
        else "GREEN"
    )
    explanation_lines = [
        f"{plan['sku_id']}: {plan['explanation']['line']}"
        for plan in pick_plans
    ]
    return {
        **receipt,
        "status": "PICK_ALLOCATED" if total_shortfall <= 1e-9 else "PARTIAL_DISPATCH",
        "destination": body.destination,
        "buyer": body.destination,
        "route": body.route_name or body.destination,
        "timestamp": dispatch_timestamp,
        "FEFO_compliant": fefo_compliant,
        "transit_estimate": transit,
        "plans": pick_plans,
        "allocated_batches": all_allocated,
        "chosen_lots": chosen_lots,
        "shortfall_qty": total_shortfall,
        "needs_review": all_needs_review,
        "rejected_batches": all_rejected,
        "risk_badge": risk_badge,
        "warnings": all_warnings,
        "explanation": {
            "line": " ".join(explanation_lines),
            "reason_codes": list(dict.fromkeys(
                code for plan in pick_plans for code in plan["explanation"]["reason_codes"]
            )),
            "inputs": {
                **transit,
                "min_shelf_life_days": body.min_shelf_life_days,
                "reference_date": pick_plans[0]["reference_date"] if pick_plans else None,
            },
        },
        "tts_message": " ".join(explanation_lines),
    }


@app.post("/api/events/{event_id}/undo")
def undo_inventory_event(event_id: str, request: Request):
    business_id = request.state.user.get("business_id")
    if not business_id:
        raise HTTPException(status_code=409, detail="Complete business setup first.")
    try:
        return event_pipeline.undo_event(business_id, event_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except TimeoutError as exc:
        raise HTTPException(status_code=410, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@app.post("/api/events/ingest")
def ingest_business_event(body: EventIngestRequest, request: Request):
    user = request.state.user
    business_id = user.get("business_id")
    if not business_id:
        raise HTTPException(status_code=409, detail="Complete business setup before recording events.")
    if user["role"] == "WORKER" and body.event_type == "BILL_CAPTURED":
        raise HTTPException(status_code=403, detail="Only owners can record supplier bills.")
    if auth_store.get_profile(business_id) is None:
        raise HTTPException(status_code=409, detail="Business profile is not available.")
    try:
        result = event_pipeline.ingest_event(
            business_id=business_id,
            actor_user_id=user["user_id"],
            idempotency_key=body.idempotency_key,
            event_type=body.event_type,
            source=body.source,
            payload=body.payload,
            confidence_score=body.confidence_score,
        )
    except event_pipeline.LedgerLockedError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return JSONResponse(result, status_code=200 if result.get("duplicate") else 201)


@app.post("/api/events/close-day")
def close_business_day(request: Request):
    user = request.state.user
    if user["role"] != "OWNER":
        raise HTTPException(status_code=403, detail="Only the business owner can close today's ledger.")
    business_id = user.get("business_id")
    if not business_id:
        raise HTTPException(status_code=409, detail="Complete business setup first.")
    try:
        result = event_pipeline.close_daily_ledger(business_id, user["user_id"])
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return result


@app.post("/api/events/{event_id}/confirm")
def confirm_business_event(
    event_id: str,
    body: EventConfirmationRequest,
    request: Request,
):
    user = request.state.user
    if user["role"] not in {"OWNER", "ANALYST"}:
        raise HTTPException(status_code=403, detail="Only owners or analysts can confirm exceptions.")
    business_id = user.get("business_id")
    if not business_id:
        raise HTTPException(status_code=409, detail="Complete business setup first.")
    try:
        return event_pipeline.confirm_event(
            business_id,
            event_id,
            body.confirmed,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@app.get("/api/events/stream")
def stream_business_events(request: Request):
    business_id = request.state.user.get("business_id")
    if not business_id:
        raise HTTPException(status_code=409, detail="Complete business setup first.")
    return StreamingResponse(
        event_pipeline.event_stream(business_id, request),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/api/events/projections")
def get_event_projections(request: Request):
    business_id = request.state.user.get("business_id")
    if not business_id:
        raise HTTPException(status_code=409, detail="Complete business setup first.")
    state = _ensure_business_projection(request)
    return state


@app.get("/api/worker/summary")
def get_worker_summary(request: Request):
    business_id = request.state.user.get("business_id")
    if business_id:
        state = _ensure_business_projection(request)
        latest_meta = _legacy_latest_inventory_metadata()
        model_latest = _legacy_model_latest()

        low_items = []
        total_stock = 0.0
        out_of_stock = 0
        for balance in state["balances"]:
            stock = float(balance["available_qty"])
            total_stock += stock
            out_of_stock += int(stock <= 0)
            metadata = latest_meta.get(
                (balance["sku_id"], balance["zone_id"]),
                (pd.Timestamp.min, {}),
            )[1]
            product_id = str(metadata.get("Product_ID") or balance["sku_id"])
            model_row = model_latest.get((product_id, balance["zone_id"]))
            reorder_point = (
                float(model_row["Dynamic_ROP"])
                if model_row is not None
                else float(metadata.get("Reorder_Point", 0) or 0)
            )
            if stock < reorder_point:
                low_items.append({
                    "product_id": product_id,
                    "sku_id": balance["sku_id"],
                    "warehouse_id": balance["zone_id"],
                    "stock": stock,
                    "quarantined_stock": balance["quarantined_qty"],
                    "reorder_point": round(reorder_point),
                })
        low_items.sort(key=lambda item: item["stock"] - item["reorder_point"])
        return {
            "item_count": len(state["balances"]),
            "total_stock": round(total_stock, 2),
            "low_item_count": len(low_items),
            "out_of_stock_count": out_of_stock,
            "low_items": low_items[:5],
            "market_signal": {
                "status": "unavailable",
                "message": "Market data is not connected yet.",
            },
            "inventory_source": "event_projection",
            "ledger_closed": state["daily_closure"] is not None,
        }

    if not _data_cache:
        load_data()

    latest_rows: dict[tuple[str, str], dict] = {}
    for row in _data_cache:
        key = (str(row.get("Product_ID", "")), str(row.get("Warehouse_ID", "")))
        previous = latest_rows.get(key)
        row_date = pd.to_datetime(row.get("Date"), dayfirst=True, errors="coerce")
        previous_date = (
            pd.to_datetime(previous.get("Date"), dayfirst=True, errors="coerce")
            if previous
            else pd.NaT
        )
        if previous is None or pd.isna(previous_date) or (
            not pd.isna(row_date) and row_date >= previous_date
        ):
            latest_rows[key] = row

    model_latest = {}
    if ml_model._df is not None:
        for _, row in (
            ml_model._df.sort_values("Date")
            .groupby(["Product_ID", "Warehouse_ID"])
            .last()
            .reset_index()
            .iterrows()
        ):
            model_latest[(str(row["Product_ID"]), str(row["Warehouse_ID"]))] = row

    low_items = []
    out_of_stock = 0
    total_stock = 0
    for (product_id, warehouse_id), row in latest_rows.items():
        stock = int(row.get("Inventory_Level", 0))
        total_stock += stock
        out_of_stock += int(stock <= 0)
        model_row = model_latest.get((product_id, warehouse_id))
        reorder_point = (
            float(model_row["Dynamic_ROP"])
            if model_row is not None
            else float(row.get("Reorder_Point", 0))
        )
        if stock < reorder_point:
            low_items.append({
                "product_id": product_id,
                "sku_id": str(row.get("SKU_ID", "")),
                "warehouse_id": warehouse_id,
                "stock": stock,
                "reorder_point": round(reorder_point),
            })

    low_items.sort(key=lambda item: item["stock"] - item["reorder_point"])
    return {
        "item_count": len(latest_rows),
        "total_stock": total_stock,
        "low_item_count": len(low_items),
        "out_of_stock_count": out_of_stock,
        "low_items": low_items[:5],
        "market_signal": {
            "status": "unavailable",
            "message": "Market data is not connected yet.",
        },
        "ledger_closed": False,
    }


@app.get("/api/worker/forecast")
def get_worker_forecast(request: Request, language: str | None = None):
    user = request.state.user
    business_id = user.get("business_id")
    if not business_id:
        raise HTTPException(status_code=409, detail="Complete business setup first.")
    if language is not None and language not in {"en", "hi", "hinglish"}:
        raise HTTPException(status_code=422, detail="Unsupported language.")
    return forecast_service.latest_worker_cards(
        business_id,
        language=language or user.get("preferred_language", "en"),
    )


@app.get("/api/worker/voice-report")
def get_worker_voice_report(request: Request):
    if not _data_cache:
        load_data()

    summary = get_worker_summary(request)
    now = datetime.now().astimezone()
    start_of_day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    business_id = request.state.user.get("business_id")
    events = (
        event_pipeline.list_business_events(business_id, limit=5000)
        if business_id
        else []
    )
    events = [
        event for event in events
        if datetime.fromisoformat(event["created_at"]) >= start_of_day.astimezone(timezone.utc)
    ]
    active_events = business_reporting.active_events(events)

    latest_rows: dict[tuple[str, str], tuple[pd.Timestamp, dict]] = {}
    for row in _data_cache:
        row_date = pd.to_datetime(row.get("Date"), dayfirst=True, errors="coerce")
        if pd.isna(row_date):
            continue
        key = (str(row.get("Product_ID", "")), str(row.get("Warehouse_ID", "")))
        previous = latest_rows.get(key)
        if previous is None or row_date >= previous[0]:
            latest_rows[key] = (row_date, row)

    inventory_as_of = max(
        (row_date for row_date, _ in latest_rows.values()),
        default=pd.NaT,
    )
    rows_by_product = {
        key: row for key, (_, row) in latest_rows.items()
    }

    def event_inventory_row(payload: dict) -> dict:
        product_id = str(payload.get("product_id", ""))
        sku_id = str(payload.get("sku_id", ""))
        warehouse_id = str(payload.get("warehouse_id") or payload.get("zone_id") or "")
        row = rows_by_product.get((product_id, warehouse_id))
        if row is not None:
            return row
        matches = [
            row for row in _data_cache
            if (
                str(row.get("SKU_ID", "")) == sku_id
                or str(row.get("Product_ID", "")) == product_id
            )
            and str(row.get("Warehouse_ID", "")) == warehouse_id
        ]
        return max(
            matches,
            key=lambda row: pd.to_datetime(
                row.get("Date"), dayfirst=True, errors="coerce"
            ),
            default={},
        )

    daily_totals = business_reporting.aggregate_daily_events(
        active_events,
        event_inventory_row,
    )

    forecasts = []
    for item in summary["low_items"][:3]:
        forecast = ml_model.predict_demand(
            item["product_id"],
            item["warehouse_id"],
        )
        if "error" not in forecast:
            forecasts.append({
                "product_id": item["product_id"],
                "sku_id": item["sku_id"],
                "warehouse_id": item["warehouse_id"],
                "current_stock": item["stock"],
                "reorder_point": item["reorder_point"],
                "predicted_daily_demand": forecast["predicted_daily_demand"],
                "risk_level": forecast["risk_level"],
            })

    can_view_financials = request.state.user["role"] != "WORKER"
    report = {
        "date": now.date().isoformat(),
        "inventory": {
            "snapshot_date": (
                inventory_as_of.date().isoformat()
                if not pd.isna(inventory_as_of)
                else None
            ),
            "total_units": summary["total_stock"],
            "product_location_count": summary["item_count"],
            "low_stock_count": summary["low_item_count"],
            "out_of_stock_count": summary["out_of_stock_count"],
        },
        "sales": {
            "recorded_events": daily_totals["sales_event_count"],
            "recorded_units": daily_totals["sales_units"],
            "financials_available": (
                can_view_financials
                and daily_totals["sales_event_count"] > 0
                and daily_totals["sales_financials_complete"]
            ),
        },
        "damage": {
            "recorded_units": daily_totals["damaged_units"],
            "loss_available": (
                can_view_financials and daily_totals["damage_cost_complete"]
            ),
        },
        "truck_dispatches": {
            "recorded_today": len(daily_totals["truck_dispatches"]),
            "tracking_available": True,
            "manifests": [
                {
                    "truck": payload.get("truck_plate") or payload.get("gate_qr") or "Truck",
                    "items": [
                        {
                            "sku_id": item["sku_id"],
                            "quantity": item.get("applied_quantity", item["quantity"]),
                        }
                        for item in payload.get("normalized_items", [])
                    ],
                }
                for payload in daily_totals["truck_dispatches"]
            ],
        },
        "forecasts": forecasts,
    }
    if can_view_financials:
        report["sales"]["revenue"] = daily_totals["revenue"]
        report["sales"]["gross_profit"] = daily_totals["gross_profit"]
        report["sales"]["net_profit_available"] = False
        report["damage"]["estimated_cost_loss"] = daily_totals["damaged_cost"]
    return report


@app.post("/api/worker/command")
def run_worker_command(command: WorkerCommand, request: Request):
    text = command.text.strip()
    if not text:
        raise HTTPException(status_code=422, detail="Please say or type a command.")

    if re.search(r"\b(low|short|empty|stockout|khatam|kam|bach|baki)\b", text, re.I):
        summary = get_worker_summary(request)
        return {
            "kind": "answer",
            "message": (
                f"{summary['low_item_count']} items are running low. "
                f"{summary['out_of_stock_count']} are out of stock."
            ),
            "summary": summary,
        }

    sale_match = re.search(
        r"\b(\d+)\s+(.+?)\s+(?:bik\s+gaya|bik\s+gaye|bik\s+gayi|sold|sale\s+ho\s+gaya)\b",
        text,
        re.I,
    )
    damage_match = re.search(
        r"\b(\d+)\s+(.+?)\s+(?:damaged|broken|expired|kharab|kharaab|toot\s+gaya)\b",
        text,
        re.I,
    )
    received_match = re.search(
        r"\b(\d+)\s+(.+?)\s+(?:aaya|aaye|aayi|mila|mili|received|arrived)\b",
        text,
        re.I,
    )
    match = sale_match or damage_match or received_match
    if match is None:
        raise HTTPException(
            status_code=400,
            detail="Try a stock command like 'remove 2 SKU_5' or ask which items are low.",
        )

    quantity = float(match.group(1))
    if quantity < 1 or quantity > 10000:
        raise HTTPException(status_code=422, detail="Quantity must be between 1 and 10,000.")

    unit_match = re.search(
        r"\b(bori|boris|bag|bags|peti|box|boxes|pack|packs|kg|kilogram|strip|strips|piece|pieces|unit|units)\b",
        match.group(2),
        re.I,
    )
    unit = unit_match.group(1).casefold() if unit_match else ""
    product_phrase = re.sub(
        r"\b(bori|boris|bag|bags|peti|box|boxes|pack|packs|kg|kilogram|strip|strips|piece|pieces|unit|units)\b",
        " ",
        match.group(2),
        flags=re.I,
    )
    product_phrase = re.sub(r"\s+", " ", product_phrase).strip()
    if not product_phrase:
        raise HTTPException(status_code=422, detail="Include the product or SKU in the voice command.")
    user = request.state.user
    business_id = user.get("business_id")
    if not business_id:
        raise HTTPException(status_code=409, detail="Complete business setup before recording a voice action.")
    event_type = (
        "VOICE_SALE" if sale_match
        else "INVENTORY_DAMAGED" if damage_match
        else "VOICE_ADJUSTMENT"
    )
    mode: Literal["add", "remove", "return", "damage"] = (
        "remove" if sale_match else "damage" if damage_match else "add"
    )
    try:
        result = event_pipeline.ingest_event(
            business_id=business_id,
            actor_user_id=user["user_id"],
            idempotency_key=command.idempotency_key or str(uuid.uuid4()),
            event_type=event_type,
            source="VOICE_STT",
            payload={
                "transcript": text,
                "language": command.language,
                "intent": event_type,
                "entities": {
                    "item": product_phrase,
                    "qty": quantity,
                    "unit": unit,
                    "direction": "out" if mode in {"remove", "damage"} else "in",
                },
            },
        )
    except event_pipeline.LedgerLockedError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    state = event_pipeline.get_business_state(business_id)
    item = result.get("payload", {}).get("normalized_items", [{}])[0]
    sku_id = item.get("sku_id") or product_phrase
    zone_id = item.get("zone_id")
    applied_quantity = float(item.get("applied_quantity", quantity))
    balance = next(
        (
            inventory for inventory in state["balances"]
            if inventory["sku_id"] == sku_id and inventory["zone_id"] == zone_id
        ),
        None,
    )
    return {
        "kind": "action",
        "message": (
            (
                "No stock changed; this action is waiting for owner confirmation."
                if not result.get("projection_applied", True)
                else (
                    f"{'Removed' if mode == 'remove' else 'Logged as damaged' if mode == 'damage' else 'Added'} "
                    f"{applied_quantity:g} of {sku_id}. "
                    f"{'Requested quantity was not fully available. ' if applied_quantity < quantity else ''}"
                    f"New stock: {balance['available_qty'] if balance else 0}."
                )
            )
        ),
        **result,
        "product_id": product_phrase,
        "sku_id": sku_id,
        "warehouse_id": zone_id,
        "new_level": balance["available_qty"] if balance else 0,
        "quantity": applied_quantity,
        "requested_quantity": quantity,
        "mode": mode,
    }

@app.get("/api/returns")
def get_returns():
    """Returns the return log with count and recent entries."""
    return {"count": len(return_log), "data": return_log[-50:]}

@app.get("/api/alerts")
def get_alerts():
    """Returns stock alerts (low stock / high stock) from the ML dataset."""
    alerts = []
    try:
        if ml_model._df is not None:
            df = ml_model._df
            # Get latest row per SKU+Warehouse
            latest = df.sort_values('Date').groupby(['Product_ID', 'Warehouse_ID']).last().reset_index()

            # Low stock alerts: inventory below dynamic reorder point
            low_stock = latest[latest['Inventory_Level'] < latest['Dynamic_ROP']].sort_values('Inventory_Level')
            for _, row in low_stock.head(5).iterrows():
                alerts.append({
                    "id": f"LS-{row['Product_ID']}-{row['Warehouse_ID']}",
                    "type": "low_stock",
                    "severity": "critical",
                    "title": f"{row['Product_ID']} @ {row['Warehouse_ID']}",
                    "detail": f"Stock: {int(row['Inventory_Level'])} units — below reorder point ({round(float(row['Dynamic_ROP']), 0)}). High demand item, reorder immediately.",
                    "tag": "Low Stock",
                })

            # High stock alerts: inventory way above demand (overstock)
            latest['Overstock_Ratio'] = latest['Inventory_Level'] / (latest['Units_Sold'].clip(lower=1))
            high_stock = latest[latest['Overstock_Ratio'] > 50].sort_values('Overstock_Ratio', ascending=False)
            for _, row in high_stock.head(5).iterrows():
                alerts.append({
                    "id": f"HS-{row['Product_ID']}-{row['Warehouse_ID']}",
                    "type": "high_stock",
                    "severity": "warning",
                    "title": f"{row['Product_ID']} @ {row['Warehouse_ID']}",
                    "detail": f"Stock: {int(row['Inventory_Level'])} units — {round(float(row['Overstock_Ratio']), 0)}× daily sales. Capital stuck, consider promotion.",
                    "tag": "Overstock",
                })
    except Exception as e:
        print(f"Alert generation error: {e}")

    return {"alerts": alerts}

@app.get("/api/ml/selling-insights")
def get_selling_insights():
    result = ml_model.get_selling_insights() if hasattr(ml_model, 'get_selling_insights') else {"fast_movers": [], "slow_movers": []}
    return result

@app.get("/api/scan-log")
def get_scan_log():
    global scan_log
    return {"log": scan_log}


@app.get("/api/inventory/chart-data")
def get_chart_data():
    """Pre-aggregated data for all 6 inventory charts."""
    if ml_model._df is None:
        raise HTTPException(status_code=503, detail="ML model not trained yet")
    df = ml_model._df

    # 1. Inventory Level vs Reorder Point (latest per SKU, top 10 by demand)
    latest = df.sort_values('Date').groupby('Product_ID').last().reset_index()
    top_products = latest.sort_values('Units_Sold', ascending=False).head(10)
    inv_vs_rop = [
        {"product_id": row['Product_ID'], "inventory": int(row['Inventory_Level']),
         "reorder_point": round(float(row['Dynamic_ROP']), 0)}
        for _, row in top_products.iterrows()
    ]

    # 2. Units Sold over time (daily aggregate)
    daily = df.groupby(df['Date'].dt.strftime('%Y-%m-%d')).agg(
        total_sold=('Units_Sold', 'sum'),
        avg_inventory=('Inventory_Level', 'mean'),
    ).reset_index().rename(columns={'Date': 'date'})
    daily = daily.tail(30)  # last 30 days
    time_series = [
        {"date": row['date'], "sold": int(row['total_sold']),
         "avg_inv": round(float(row['avg_inventory']), 0)}
        for _, row in daily.iterrows()
    ]

    # 3. Stock Health Donut
    low = int((latest['Inventory_Level'] < latest['Dynamic_ROP']).sum())
    healthy = int(((latest['Inventory_Level'] >= latest['Dynamic_ROP']) &
                   (latest['Inventory_Level'] <= latest['Dynamic_ROP'] * 3)).sum())
    over = int((latest['Inventory_Level'] > latest['Dynamic_ROP'] * 3).sum())
    stockout = int((latest['Inventory_Level'] <= 0).sum())
    stock_health = [
        {"name": "Low Stock", "value": low, "color": "#ef4444"},
        {"name": "Healthy", "value": healthy, "color": "#22c55e"},
        {"name": "Overstocked", "value": over, "color": "#f59e0b"},
        {"name": "Stockout", "value": stockout, "color": "#dc2626"},
    ]

    # 4. Top 10 Revenue SKUs
    latest['Revenue'] = latest['Units_Sold'] * latest['Unit_Cost']
    top_rev = latest.sort_values('Revenue', ascending=False).head(10)
    revenue = [
        {"product_id": row['Product_ID'], "revenue": round(float(row['Revenue']), 2),
         "units": int(row['Units_Sold'])}
        for _, row in top_rev.iterrows()
    ]

    # 5. Warehouse Comparison (with revenue)
    df['_Revenue'] = df['Units_Sold'] * df['Unit_Cost']
    wh_stats = df.groupby('Warehouse_ID').agg(
        avg_inv=('Inventory_Level', 'mean'),
        total_sold=('Units_Sold', 'sum'),
        total_revenue=('_Revenue', 'sum'),
        stockouts=('Stockout_Flag', 'sum'),
        avg_lead=('Supplier_Lead_Time_Days', 'mean'),
        fill_rate=('Inventory_Level', lambda x: (x > 0).mean() * 100),
    ).reset_index()
    warehouse = [
        {"warehouse": row['Warehouse_ID'],
         "avg_inventory": round(float(row['avg_inv']), 0),
         "total_sold": int(row['total_sold']),
         "revenue": round(float(row['total_revenue']), 0),
         "stockouts": int(row['stockouts']),
         "avg_lead_time": round(float(row['avg_lead']), 1),
         "fill_rate": round(float(row['fill_rate']), 1)}
        for _, row in wh_stats.iterrows()
    ]

    # 6. Heatmap — top products PER warehouse so every warehouse always has data
    heatmap = []
    for wh_id, wh_group in latest.groupby('Warehouse_ID'):
        top_in_wh = wh_group.sort_values('Units_Sold', ascending=False).head(10)
        for _, row in top_in_wh.iterrows():
            heatmap.append({
                "product_id": row['Product_ID'],
                "warehouse": row['Warehouse_ID'],
                "level": round(float(row.get('Units_Sold', row.get('Inventory_Level', 0))), 0)
            })

    return {
        "inv_vs_rop": inv_vs_rop,
        "time_series": time_series,
        "stock_health": stock_health,
        "revenue": revenue,
        "warehouse": warehouse,
        "heatmap": heatmap,
    }


# ==========================================
# VISION ENGINE ENDPOINTS
# ==========================================
@app.post("/api/scan-item")
def receive_scan(item: ScanItem):
    """Receives a scanned part from engine.py and logs it."""
    global last_engine_heartbeat
    last_engine_heartbeat = time.time()
    
    # Try to find the actual Product Name from our dataset
    product_name_display = item.part_id
    for row in _data_cache:
        pid = str(row.get('Product_ID', '')).strip().lower()
        sid = str(row.get('SKU_ID', '')).strip().lower()
        if item.part_id.lower() in [pid, sid]:
            name = str(row.get('Product_Name', ''))
            product_name_display = f"{name} ({item.part_id})"
            break

    entry = {
        "item": product_name_display,
        "part_id": item.part_id,
        "assigned_location": item.assigned_location,
        "physical_location": item.physical_location,
        "status": item.status,
        "detected_shape": item.detected_shape,
        "timestamp": time.strftime("%H:%M:%S"),
    }
    scan_log.insert(0, entry)  # newest first

    # Keep log capped at 100 entries
    if len(scan_log) > 100:
        scan_log.pop()

    return {"status": "ok", "total_scans": len(scan_log)}

@app.get("/api/scan-log")
def get_scan_log():
    """Returns all scanned items for the frontend Vision page."""
    return {"count": len(scan_log), "data": scan_log}

@app.get("/api/engine-status")
def get_engine_status():
    """Returns whether the vision engine has posted recently."""
    now = time.time()
    is_online = (now - last_engine_heartbeat) < 10  # consider online if heartbeat within 10s
    return {
        "online": is_online,
        "total_scans": len(scan_log),
        "last_heartbeat": last_engine_heartbeat
    }

# ==========================================
# VIDEO STREAMING ENDPOINTS
# ==========================================
@app.post("/api/video-frame")
async def receive_frame(request: Request):
    """Receives a JPEG frame from engine.py."""
    global latest_frame, last_engine_heartbeat
    latest_frame = await request.body()
    last_engine_heartbeat = time.time()
    return {"status": "ok"}

@app.get("/api/video-feed")
async def video_feed():
    """Serves an MJPEG stream for the browser."""
    async def frame_generator():
        while True:
            if latest_frame:
                yield (b"--frame\r\n"
                       b"Content-Type: image/jpeg\r\n\r\n" + latest_frame + b"\r\n")
            await asyncio.sleep(0.05)  # ~20 FPS
    return StreamingResponse(frame_generator(), media_type="multipart/x-mixed-replace; boundary=frame")

# ==========================================
# ML MODEL ENDPOINTS
# ==========================================
@app.get("/api/ml/summary")
def get_ml_summary():
    """Returns model accuracy, cost comparison, and feature importance."""
    if ml_model._summary is None:
        raise HTTPException(status_code=503, detail="ML model not trained yet")
    return ml_model._summary

@app.post("/api/ml/predict-demand")
def predict_demand(req: DemandPredictRequest):
    """Predict demand for a given Product + Warehouse combo."""
    result = ml_model.predict_demand(
        product_id=req.product_id,
        warehouse_id=req.warehouse_id,
        promotion=req.promotion,
        lead_time=req.lead_time,
    )
    if "error" in result:
        raise HTTPException(status_code=400, detail=result["error"])
    return result

@app.get("/api/ml/top-risk")
def get_top_risk(limit: int = 10):
    """Returns top N SKU+Warehouse combos most at risk of stockout."""
    return {"data": ml_model.get_risk_rankings(top_n=limit)}

@app.get("/api/ml/available-inputs")
def get_available_inputs():
    """Returns available Product_IDs and Warehouse_IDs for the frontend."""
    return ml_model.get_available_products()


@app.post("/api/ml/forecast/run")
def run_research_forecast(body: ForecastRunRequest, request: Request):
    user = request.state.user
    if user["role"] not in {"OWNER", "ANALYST"}:
        raise HTTPException(status_code=403, detail="Research forecasting is only available to owners and analysts.")
    business_id = user.get("business_id")
    if not business_id:
        raise HTTPException(status_code=409, detail="Complete business setup first.")
    as_of = body.as_of_timestamp
    if as_of is not None:
        normalized_as_of = (
            as_of.replace(tzinfo=timezone.utc)
            if as_of.tzinfo is None
            else as_of.astimezone(timezone.utc)
        )
        if normalized_as_of > datetime.now(timezone.utc):
            raise HTTPException(status_code=422, detail="as_of_timestamp cannot be in the future.")
    try:
        return forecast_service.run_forecast(
            business_id=business_id,
            horizon_days=body.horizon_days,
            requested_skus=body.sku_ids,
            as_of_timestamp=as_of,
            default_lead_time_days=body.default_lead_time_days,
            budget_cap=body.budget_cap,
            language=user.get("preferred_language", "en"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@app.post("/api/ml/forecast/covariates")
def store_forecast_covariate(body: ForecastCovariateRequest, request: Request):
    business_id = request.state.user.get("business_id")
    if not business_id:
        raise HTTPException(status_code=409, detail="Complete business setup first.")
    if not np.isfinite(body.feature_value):
        raise HTTPException(status_code=422, detail="feature_value must be finite.")
    if body.feature_name == "demand_multiplier" and not 0.25 <= body.feature_value <= 4:
        raise HTTPException(status_code=422, detail="demand_multiplier must be between 0.25 and 4.")
    published_at = body.published_at or datetime.now(timezone.utc)
    if published_at.tzinfo is None:
        published_at = published_at.replace(tzinfo=timezone.utc)
    else:
        published_at = published_at.astimezone(timezone.utc)
    if published_at > datetime.now(timezone.utc):
        raise HTTPException(status_code=422, detail="published_at cannot be in the future.")
    forecast_store.store_covariate_vintage(
        database_path=event_ledger.DATABASE_PATH,
        business_id=business_id,
        sku_id=body.sku_id,
        location_id=body.location_id,
        target_date=body.target_date.isoformat(),
        published_at=published_at.isoformat(),
        feature_name=body.feature_name,
        feature_value=body.feature_value,
        source=body.source,
    )
    return {
        "status": "stored",
        "target_date": body.target_date.isoformat(),
        "published_at": published_at.isoformat(),
    }


@app.get("/api/ml/forecast/{sku_id}")
def get_research_forecast(
    sku_id: str,
    request: Request,
    include_diagnostics: bool = False,
):
    user = request.state.user
    if include_diagnostics and user["role"] not in {"OWNER", "ANALYST"}:
        raise HTTPException(status_code=403, detail="Forecast diagnostics are only available in analyst mode.")
    business_id = user.get("business_id")
    if not business_id:
        raise HTTPException(status_code=409, detail="Complete business setup first.")
    profile = auth_store.get_profile(business_id)
    if profile is None:
        raise HTTPException(status_code=409, detail="Business profile is not available.")
    try:
        unit_presets = json.loads(profile.get("unit_presets_json") or "{}")
    except (TypeError, json.JSONDecodeError):
        unit_presets = {}
    result = forecast_service.get_forecast(
        business_id,
        sku_id,
        include_diagnostics=include_diagnostics,
        unit=str(unit_presets.get("base_unit") or "units"),
        language=user.get("preferred_language", "en"),
    )
    if result is None:
        raise HTTPException(status_code=404, detail="No forecast is available for this SKU yet.")
    return result


@app.get("/api/ml/backtest/leaderboard")
def get_forecast_backtest_leaderboard(request: Request, limit: int = 20):
    if limit < 1 or limit > 100:
        raise HTTPException(status_code=422, detail="Limit must be between 1 and 100.")
    business_id = request.state.user.get("business_id")
    if not business_id:
        raise HTTPException(status_code=409, detail="Complete business setup first.")
    return forecast_store.leaderboard(
        event_ledger.DATABASE_PATH,
        business_id,
        limit,
    )
