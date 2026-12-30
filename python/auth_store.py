"""SQLite persistence and signed tokens for local Sanchay authentication."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import base64
import binascii
from contextlib import contextmanager
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import uuid
from typing import Iterator


DATABASE_PATH = os.path.join(os.path.dirname(__file__), "sanchay_events.sqlite3")
ACCESS_TOKEN_MINUTES = 30
REFRESH_TOKEN_DAYS = 30


@contextmanager
def _connect(database_path: str = DATABASE_PATH) -> Iterator[sqlite3.Connection]:
    connection = sqlite3.connect(database_path, timeout=10)
    connection.row_factory = sqlite3.Row
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def initialize_auth(database_path: str = DATABASE_PATH) -> None:
    with _connect(database_path) as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id TEXT PRIMARY KEY,
                full_name TEXT NOT NULL DEFAULT '',
                phone TEXT UNIQUE,
                email TEXT UNIQUE COLLATE NOCASE,
                password_hash TEXT,
                role TEXT NOT NULL CHECK (role IN ('OWNER', 'WORKER', 'ANALYST')),
                business_id TEXT,
                preferred_language TEXT NOT NULL DEFAULT 'en'
                    CHECK (preferred_language IN ('en', 'hi', 'hinglish')),
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS business_profiles (
                business_id TEXT PRIMARY KEY,
                business_name TEXT NOT NULL,
                business_category TEXT NOT NULL,
                business_type TEXT NOT NULL
                    CHECK (business_type IN ('RETAILER', 'WHOLESALER', 'DISTRIBUTOR', 'MANUFACTURER')),
                business_size TEXT NOT NULL
                    CHECK (business_size IN ('SMALL', 'MEDIUM', 'BIG')),
                team_size_bucket TEXT NOT NULL,
                unit_presets_json TEXT NOT NULL DEFAULT '{}',
                location_label TEXT NOT NULL DEFAULT '',
                latitude REAL,
                longitude REAL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS refresh_tokens (
                token_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(user_id),
                token_hash TEXT NOT NULL UNIQUE,
                expires_at TEXT NOT NULL,
                revoked INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS shops (
                shop_id TEXT PRIMARY KEY,
                business_id TEXT NOT NULL,
                name TEXT NOT NULL,
                shop_type TEXT NOT NULL DEFAULT 'SHOP'
                    CHECK (shop_type IN ('SHOP', 'GODOWN', 'WAREHOUSE')),
                city TEXT NOT NULL DEFAULT '',
                zone_id TEXT NOT NULL DEFAULT '',
                latitude REAL,
                longitude REAL,
                created_at TEXT NOT NULL
            );

            """
        )
        user_columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(users)")
        }
        if "full_name" not in user_columns:
            connection.execute(
                "ALTER TABLE users ADD COLUMN full_name TEXT NOT NULL DEFAULT ''"
            )
        profile_columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(business_profiles)")
        }
        if "unit_presets_json" not in profile_columns:
            connection.execute(
                "ALTER TABLE business_profiles ADD COLUMN unit_presets_json TEXT NOT NULL DEFAULT '{}'"
            )
        for column, definition in (
            ("location_label", "TEXT NOT NULL DEFAULT ''"),
            ("latitude", "REAL"),
            ("longitude", "REAL"),
        ):
            if column not in profile_columns:
                connection.execute(
                    f"ALTER TABLE business_profiles ADD COLUMN {column} {definition}"
                )
        shop_columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(shops)")
        }
        for col, defn in (("latitude", "REAL"), ("longitude", "REAL")):
            if col not in shop_columns:
                connection.execute(f"ALTER TABLE shops ADD COLUMN {col} {defn}")
        for profile in connection.execute(
            "SELECT business_id, business_category, unit_presets_json FROM business_profiles"
        ):
            try:
                presets = json.loads(profile["unit_presets_json"] or "{}")
            except (TypeError, json.JSONDecodeError):
                presets = {}
            if not isinstance(presets, dict) or not presets.get("factors"):
                base_unit = {
                    "KIRANA_GROCERY": "bori",
                    "WHOLESALE_MANDI_GRAIN": "bori",
                    "MEDICAL_PHARMA": "strip",
                    "ELECTRONICS_PARTS": "piece",
                    "CLOTHING_TEXTILE": "piece",
                    "HARDWARE_BUILDING": "box",
                }.get(profile["business_category"], "piece")
                connection.execute(
                    "UPDATE business_profiles SET unit_presets_json = ? WHERE business_id = ?",
                    (
                        json.dumps({"base_unit": base_unit, "factors": {base_unit: 1.0}}),
                        profile["business_id"],
                    ),
                )
        legacy_otp_table = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'otp_codes'"
        ).fetchone()
        if legacy_otp_table:
            connection.execute("DROP TABLE otp_codes")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _timestamp(value: datetime) -> str:
    return value.isoformat()


def _secret() -> bytes:
    secret = os.environ.get("SANCHAY_JWT_SECRET")
    if not is_demo_mode():
        if not secret or len(secret) < 32:
            raise RuntimeError(
                "Set SANCHAY_JWT_SECRET to at least 32 characters outside local demo mode."
            )
        return secret.encode("utf-8")
    return (secret or "local-development-secret-do-not-use-in-production").encode("utf-8")


def is_demo_mode() -> bool:
    return os.environ.get("SANCHAY_ENV", "development").lower() in {
        "development",
        "local",
        "demo",
        "test",
    }


def validate_configuration() -> None:
    _secret()


def hash_password(password: str) -> str:
    if len(password) < 8:
        raise ValueError("Password must contain at least 8 characters.")
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1)
    return f"scrypt${_b64encode(salt)}${_b64encode(digest)}"


def verify_password(password: str, encoded: str | None) -> bool:
    if not encoded:
        return False
    try:
        algorithm, salt_text, digest_text = encoded.split("$", 2)
        if algorithm != "scrypt":
            return False
        salt = _b64decode(salt_text)
        expected = _b64decode(digest_text)
        actual = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


def create_user(
    *,
    full_name: str = "",
    phone: str | None = None,
    email: str | None = None,
    password: str | None = None,
    role: str = "OWNER",
    business_id: str | None = None,
    preferred_language: str = "en",
    database_path: str = DATABASE_PATH,
) -> dict:
    initialize_auth(database_path)
    user = {
        "user_id": str(uuid.uuid4()),
        "full_name": full_name.strip(),
        "phone": phone,
        "email": email.lower() if email else None,
        "password_hash": hash_password(password) if password else None,
        "role": role,
        "business_id": business_id,
        "preferred_language": preferred_language,
        "created_at": _timestamp(_now()),
    }
    with _connect(database_path) as connection:
        connection.execute(
            """
            INSERT INTO users
                (user_id, full_name, phone, email, password_hash, role, business_id, preferred_language, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user["user_id"], user["full_name"], user["phone"], user["email"],
                user["password_hash"], user["role"], user["business_id"],
                user["preferred_language"], user["created_at"],
            ),
        )
    return public_user(user)


def public_user(user: dict | sqlite3.Row) -> dict:
    return {
        "user_id": user["user_id"],
        "full_name": user["full_name"],
        "phone": user["phone"],
        "email": user["email"],
        "role": user["role"],
        "business_id": user["business_id"],
        "preferred_language": user["preferred_language"],
    }


def find_user_by_email(email: str, database_path: str = DATABASE_PATH) -> dict | None:
    initialize_auth(database_path)
    with _connect(database_path) as connection:
        row = connection.execute(
            "SELECT * FROM users WHERE email = ? COLLATE NOCASE", (email.lower(),)
        ).fetchone()
    return dict(row) if row else None


def find_user_by_id(user_id: str, database_path: str = DATABASE_PATH) -> dict | None:
    initialize_auth(database_path)
    with _connect(database_path) as connection:
        row = connection.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
    return dict(row) if row else None


def set_preferred_language(
    user_id: str,
    language: str,
    database_path: str = DATABASE_PATH,
) -> None:
    initialize_auth(database_path)
    with _connect(database_path) as connection:
        connection.execute(
            "UPDATE users SET preferred_language = ? WHERE user_id = ?",
            (language, user_id),
        )

def activate_invited_worker(
    email: str,
    full_name: str,
    password: str,
    preferred_language: str = "en",
    database_path: str = DATABASE_PATH,
) -> dict | None:
    initialize_auth(database_path)
    password_hash = hash_password(password)
    with _connect(database_path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        cursor = connection.execute(
            """
            UPDATE users
            SET full_name = ?, password_hash = ?, preferred_language = ?
            WHERE email = ? COLLATE NOCASE
              AND role = 'WORKER'
              AND password_hash IS NULL
            """,
            (full_name.strip(), password_hash, preferred_language, email.lower()),
        )
        if cursor.rowcount != 1:
            return None
        row = connection.execute(
            "SELECT * FROM users WHERE email = ? COLLATE NOCASE", (email.lower(),)
        ).fetchone()
    return public_user(row) if row else None


def get_profile(business_id: str | None, database_path: str = DATABASE_PATH) -> dict | None:
    if not business_id:
        return None
    initialize_auth(database_path)
    with _connect(database_path) as connection:
        row = connection.execute(
            "SELECT * FROM business_profiles WHERE business_id = ?", (business_id,)
        ).fetchone()
    return dict(row) if row else None


def save_profile(
    user_id: str,
    profile: dict,
    database_path: str = DATABASE_PATH,
) -> dict:
    initialize_auth(database_path)
    with _connect(database_path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        user = connection.execute(
            "SELECT * FROM users WHERE user_id = ?", (user_id,)
        ).fetchone()
        if user is None:
            raise LookupError("User not found.")
        business_id = user["business_id"] or str(uuid.uuid4())
        now = _timestamp(_now())
        unit_presets = profile.get("unit_presets")
        if unit_presets is None:
            existing_profile = connection.execute(
                "SELECT unit_presets_json FROM business_profiles WHERE business_id = ?",
                (business_id,),
            ).fetchone()
            default_unit = {
                "KIRANA_GROCERY": "bori",
                "WHOLESALE_MANDI_GRAIN": "bori",
                "MEDICAL_PHARMA": "strip",
                "ELECTRONICS_PARTS": "piece",
                "CLOTHING_TEXTILE": "piece",
                "HARDWARE_BUILDING": "box",
            }.get(profile["business_category"], "piece")
            try:
                unit_presets = (
                    json.loads(existing_profile["unit_presets_json"])
                    if existing_profile
                    else {}
                )
            except (TypeError, json.JSONDecodeError):
                unit_presets = {}
            if (
                not isinstance(unit_presets, dict)
                or not isinstance(unit_presets.get("factors"), dict)
                or not unit_presets["factors"]
            ):
                unit_presets = {"base_unit": default_unit, "factors": {default_unit: 1.0}}
        connection.execute(
            """
            INSERT INTO business_profiles
                (business_id, business_name, business_category, business_type,
                 business_size, team_size_bucket, unit_presets_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(business_id) DO UPDATE SET
                business_name = excluded.business_name,
                business_category = excluded.business_category,
                business_type = excluded.business_type,
                business_size = excluded.business_size,
                team_size_bucket = excluded.team_size_bucket,
                unit_presets_json = excluded.unit_presets_json
            """,
            (
                business_id, profile["business_name"], profile["business_category"],
                profile["business_type"], profile["business_size"],
                profile["team_size_bucket"], json.dumps(unit_presets), now,
            ),
        )
        connection.execute(
            "UPDATE users SET business_id = ? WHERE user_id = ?",
            (business_id, user_id),
        )
        profile_row = connection.execute(
            "SELECT * FROM business_profiles WHERE business_id = ?", (business_id,)
        ).fetchone()
    return dict(profile_row)


def update_unit_presets(
    business_id: str,
    unit_presets: dict,
    database_path: str = DATABASE_PATH,
) -> None:
    initialize_auth(database_path)
    with _connect(database_path) as connection:
        cursor = connection.execute(
            "UPDATE business_profiles SET unit_presets_json = ? WHERE business_id = ?",
            (json.dumps(unit_presets), business_id),
        )
        if cursor.rowcount != 1:
            raise LookupError("Business profile not found.")


def update_business_location(
    business_id: str,
    *,
    latitude: float,
    longitude: float,
    location_label: str = "",
    database_path: str = DATABASE_PATH,
) -> dict:
    initialize_auth(database_path)
    with _connect(database_path) as connection:
        cursor = connection.execute(
            """
            UPDATE business_profiles
            SET latitude = ?, longitude = ?, location_label = ?
            WHERE business_id = ?
            """,
            (latitude, longitude, location_label.strip(), business_id),
        )
        if cursor.rowcount != 1:
            raise LookupError("Business profile not found.")
        row = connection.execute(
            "SELECT * FROM business_profiles WHERE business_id = ?",
            (business_id,),
        ).fetchone()
    return dict(row)


def issue_tokens(user: dict, database_path: str = DATABASE_PATH) -> dict:
    now = _now()
    access_expiry = now + timedelta(minutes=ACCESS_TOKEN_MINUTES)
    refresh_expiry = now + timedelta(days=REFRESH_TOKEN_DAYS)
    access_token = _encode_token({
        "sub": user["user_id"],
        "role": user["role"],
        "business_id": user["business_id"],
        "type": "access",
        "iat": int(now.timestamp()),
        "exp": int(access_expiry.timestamp()),
    })
    refresh_id = str(uuid.uuid4())
    refresh_token = _encode_token({
        "sub": user["user_id"],
        "jti": refresh_id,
        "type": "refresh",
        "iat": int(now.timestamp()),
        "exp": int(refresh_expiry.timestamp()),
    })
    token_hash = hashlib.sha256(refresh_token.encode("utf-8")).hexdigest()
    with _connect(database_path) as connection:
        connection.execute(
            """
            INSERT INTO refresh_tokens (token_id, user_id, token_hash, expires_at)
            VALUES (?, ?, ?, ?)
            """,
            (refresh_id, user["user_id"], token_hash, _timestamp(refresh_expiry)),
        )
    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "expires_in": ACCESS_TOKEN_MINUTES * 60,
    }


def verify_access_token(token: str, database_path: str = DATABASE_PATH) -> dict | None:
    claims = _decode_token(token)
    if claims is None or claims.get("type") != "access":
        return None
    user = find_user_by_id(claims.get("sub", ""), database_path)
    if user is None:
        return None
    return public_user(user)


def rotate_refresh_token(token: str, database_path: str = DATABASE_PATH) -> dict | None:
    claims = _decode_token(token)
    if claims is None or claims.get("type") != "refresh":
        return None
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    with _connect(database_path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        record = connection.execute(
            """
            SELECT * FROM refresh_tokens
            WHERE token_id = ? AND token_hash = ? AND revoked = 0
            """,
            (claims.get("jti"), token_hash),
        ).fetchone()
        if record is None or datetime.fromisoformat(record["expires_at"]) <= _now():
            return None
        connection.execute(
            "UPDATE refresh_tokens SET revoked = 1 WHERE token_id = ?",
            (record["token_id"],),
        )
        user_row = connection.execute(
            "SELECT * FROM users WHERE user_id = ?", (record["user_id"],)
        ).fetchone()
    if user_row is None:
        return None
    return issue_tokens(dict(user_row), database_path)


def verify_refresh_token(token: str, database_path: str = DATABASE_PATH) -> dict | None:
    claims = _decode_token(token)
    if claims is None or claims.get("type") != "refresh":
        return None
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    initialize_auth(database_path)
    with _connect(database_path) as connection:
        record = connection.execute(
            """
            SELECT token_id FROM refresh_tokens
            WHERE token_id = ? AND token_hash = ? AND revoked = 0 AND expires_at > ?
            """,
            (claims.get("jti"), token_hash, _timestamp(_now())),
        ).fetchone()
    return claims if record else None


def revoke_refresh_token(token: str, database_path: str = DATABASE_PATH) -> None:
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    initialize_auth(database_path)
    with _connect(database_path) as connection:
        connection.execute(
            "UPDATE refresh_tokens SET revoked = 1 WHERE token_hash = ?", (token_hash,)
        )


def _encode_token(claims: dict) -> str:
    header = _b64encode(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    payload = _b64encode(json.dumps(claims, separators=(",", ":")).encode())
    message = f"{header}.{payload}".encode("ascii")
    signature = hmac.new(_secret(), message, hashlib.sha256).digest()
    return f"{header}.{payload}.{_b64encode(signature)}"


def _decode_token(token: str) -> dict | None:
    try:
        header_part, payload_part, signature_part = token.split(".")
        message = f"{header_part}.{payload_part}".encode("ascii")
        expected = hmac.new(_secret(), message, hashlib.sha256).digest()
        if not hmac.compare_digest(expected, _b64decode(signature_part)):
            return None
        header = json.loads(_b64decode(header_part))
        claims = json.loads(_b64decode(payload_part))
        if header.get("alg") != "HS256" or int(claims.get("exp", 0)) <= int(_now().timestamp()):
            return None
        return claims
    except (ValueError, TypeError, json.JSONDecodeError, RuntimeError, binascii.Error):
        return None


def _b64encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _b64decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def list_shops(business_id: str, database_path: str = DATABASE_PATH) -> list[dict]:
    initialize_auth(database_path)
    with _connect(database_path) as connection:
        rows = connection.execute(
            """
            SELECT shop_id, business_id, name, shop_type, city, zone_id, latitude, longitude, created_at
            FROM shops
            WHERE business_id = ?
            ORDER BY created_at ASC
            """,
            (business_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def create_shop(
    business_id: str,
    *,
    name: str,
    shop_type: str = "SHOP",
    city: str = "",
    zone_id: str = "",
    latitude: float | None = None,
    longitude: float | None = None,
    database_path: str = DATABASE_PATH,
) -> dict:
    initialize_auth(database_path)
    clean_name = name.strip()
    if not clean_name:
        raise ValueError("Shop or godown name is required.")
    clean_type = shop_type.strip().upper()
    if clean_type not in {"SHOP", "GODOWN", "WAREHOUSE"}:
        raise ValueError("shop_type must be SHOP, GODOWN, or WAREHOUSE.")
    shop_id = str(uuid.uuid4())
    created_at = _timestamp(_now())
    with _connect(database_path) as connection:
        connection.execute(
            """
            INSERT INTO shops (shop_id, business_id, name, shop_type, city, zone_id, latitude, longitude, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (shop_id, business_id, clean_name, clean_type, city.strip(), zone_id.strip(), latitude, longitude, created_at),
        )
        row = connection.execute(
            "SELECT * FROM shops WHERE shop_id = ?", (shop_id,)
        ).fetchone()
    return dict(row)


def update_shop(
    business_id: str,
    shop_id: str,
    *,
    name: str | None = None,
    shop_type: str | None = None,
    city: str | None = None,
    zone_id: str | None = None,
    database_path: str = DATABASE_PATH,
) -> dict:
    initialize_auth(database_path)
    with _connect(database_path) as connection:
        existing = connection.execute(
            "SELECT * FROM shops WHERE business_id = ? AND shop_id = ?",
            (business_id, shop_id),
        ).fetchone()
        if not existing:
            raise LookupError("Shop or godown not found.")
        new_name = (name if name is not None else existing["name"]).strip()
        if not new_name:
            raise ValueError("Shop or godown name is required.")
        new_type = (shop_type if shop_type is not None else existing["shop_type"]).strip().upper()
        if new_type not in {"SHOP", "GODOWN", "WAREHOUSE"}:
            raise ValueError("shop_type must be SHOP, GODOWN, or WAREHOUSE.")
        new_city = (city if city is not None else existing["city"]).strip()
        new_zone = (zone_id if zone_id is not None else existing["zone_id"]).strip()
        connection.execute(
            """
            UPDATE shops
            SET name = ?, shop_type = ?, city = ?, zone_id = ?
            WHERE business_id = ? AND shop_id = ?
            """,
            (new_name, new_type, new_city, new_zone, business_id, shop_id),
        )
        row = connection.execute(
            "SELECT * FROM shops WHERE shop_id = ?", (shop_id,)
        ).fetchone()
    return dict(row)


def delete_shop(
    business_id: str,
    shop_id: str,
    database_path: str = DATABASE_PATH,
) -> dict:
    initialize_auth(database_path)
    with _connect(database_path) as connection:
        existing = connection.execute(
            "SELECT * FROM shops WHERE business_id = ? AND shop_id = ?",
            (business_id, shop_id),
        ).fetchone()
        if not existing:
            raise LookupError("Shop or godown not found.")
        connection.execute(
            "DELETE FROM shops WHERE business_id = ? AND shop_id = ?",
            (business_id, shop_id),
        )
    return {"deleted": True, "shop_id": shop_id, "name": existing["name"]}
