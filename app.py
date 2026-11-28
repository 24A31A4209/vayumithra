"""VayuMithra — Your Intelligent Clean-Air Companion (Flask Backend)."""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests
from flask import Flask, jsonify, render_template, request
from flask_cors import CORS

# ---------------------------------------------------------------------------
# Environment loading (works with or without python-dotenv installed)
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
ENV_PATH = BASE_DIR / ".env"

# Vercel serverless functions cannot write to the deployed project directory.
# Use its writable temporary directory for the demo deployment. This SQLite
# file is ephemeral and may reset between cold starts; use hosted PostgreSQL
# for durable cross-deployment/user data.
_default_db_path = (
    Path("/tmp") / "vayumithra.db"
    if os.environ.get("VERCEL")
    else BASE_DIR / "breathewise.db"
)
DB_PATH = Path(os.environ.get("DATABASE_PATH", str(_default_db_path)))


def _load_env_file(path: Path) -> None:
    try:
        from dotenv import load_dotenv  # type: ignore

        load_dotenv(dotenv_path=path, override=False)
        return
    except ImportError:
        pass

    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


_load_env_file(ENV_PATH)

app = Flask(__name__, template_folder="templates", static_folder="static")
CORS(app)

OPEN_METEO_GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
OPEN_METEO_AQ_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
NOMINATIM_REVERSE_URL = "https://nominatim.openstreetmap.org/reverse"
REQUEST_TIMEOUT_SEC = 10

DEFAULT_EMISSION_FACTORS = {
    "car": 0.192,  # kg CO2e / km (average passenger car)
    "bus": 0.089,  # kg CO2e / km (urban public bus per passenger)
    "metro": 0.035,  # kg CO2e / km (urban metro / electric rail per passenger)
    "two_wheeler": 0.084,  # kg CO2e / km (petrol scooter / motorcycle)
    "cycling": 0.0,
    "walking": 0.0,
    "combined_reduction_pct": 35.0,  # % distance saved by combining separate car errands
}

ACTION_CATALOG = {
    "used_public_transport": {
        "label": "Used public transport",
        "default_co2_kg": 1.5,
        "category": "Clean Mobility",
        "impact_note": "Avoided solo tailpipe emissions for a typical urban commute.",
    },
    "avoided_car_trip": {
        "label": "Avoided unnecessary vehicle trip",
        "default_co2_kg": 2.3,
        "category": "Clean Mobility",
        "impact_note": "Replaced a short motorized trip with walking, cycling, or staying local.",
    },
    "combined_errands": {
        "label": "Combined errands into one trip",
        "default_co2_kg": 1.2,
        "category": "Trip Efficiency",
        "impact_note": "Reduced cold-start engine trips and total distance driven.",
    },
    "avoided_waste_burning": {
        "label": "Avoided burning waste / leaves",
        "default_co2_kg": 0.5,
        "category": "Smoke Prevention",
        "impact_note": "Prevented toxic local PM2.5 and smoke release near homes.",
    },
    "reduced_indoor_sources": {
        "label": "Reduced indoor pollution sources",
        "default_co2_kg": 0.0,
        "category": "Indoor Protection",
        "impact_note": "Avoided indoor incense/candles/smoke and used exhaust or damp cleaning.",
    },
    "cleaner_commute": {
        "label": "Used cleaner commuting alternative",
        "default_co2_kg": 1.4,
        "category": "Clean Mobility",
        "impact_note": "Chose metro, carpool, cycling, or off-peak cleaner-route travel.",
    },
    "indoor_air_protection": {
        "label": "Used indoor air protection measures",
        "default_co2_kg": 0.0,
        "category": "Family Health",
        "impact_note": "Protected household exposure via timed ventilation or HEPA filtration.",
    },
}

DEMO_CITIES = [
    {
        "id": "demo-delhi",
        "name": "New Delhi",
        "admin1": "Delhi",
        "country": "India",
        "latitude": 28.6139,
        "longitude": 77.2090,
        "base_aqi": 248,
        "pm2_5": 146.4,
        "pm10": 218.0,
        "ozone": 38.0,
        "nitrogen_dioxide": 64.5,
        "carbon_monoxide": 1420.0,
        "sulphur_dioxide": 18.4,
        "profile_note": "Simulated severe winter smog & morning temperature inversion scenario",
    },
    {
        "id": "demo-lahore",
        "name": "Lahore",
        "admin1": "Punjab",
        "country": "Pakistan",
        "latitude": 31.5204,
        "longitude": 74.3587,
        "base_aqi": 274,
        "pm2_5": 168.0,
        "pm10": 242.5,
        "ozone": 34.0,
        "nitrogen_dioxide": 58.2,
        "carbon_monoxide": 1580.0,
        "sulphur_dioxide": 21.0,
        "profile_note": "Simulated high winter particulate haze scenario",
    },
    {
        "id": "demo-bengaluru",
        "name": "Bengaluru",
        "admin1": "Karnataka",
        "country": "India",
        "latitude": 12.9716,
        "longitude": 77.5946,
        "base_aqi": 78,
        "pm2_5": 24.8,
        "pm10": 46.2,
        "ozone": 52.0,
        "nitrogen_dioxide": 27.4,
        "carbon_monoxide": 520.0,
        "sulphur_dioxide": 7.8,
        "profile_note": "Simulated moderate urban traffic scenario",
    },
    {
        "id": "demo-london",
        "name": "London",
        "admin1": "England",
        "country": "United Kingdom",
        "latitude": 51.5072,
        "longitude": -0.1276,
        "base_aqi": 42,
        "pm2_5": 9.8,
        "pm10": 17.5,
        "ozone": 48.0,
        "nitrogen_dioxide": 22.1,
        "carbon_monoxide": 280.0,
        "sulphur_dioxide": 3.2,
        "profile_note": "Simulated good-to-moderate urban background scenario",
    },
]


# ---------------------------------------------------------------------------
# SQLite persistence & non-destructive migration
# ---------------------------------------------------------------------------
def get_db() -> sqlite3.Connection:
    # Ensure the database parent exists (especially for custom DATABASE_PATH).
    # On Vercel, DB_PATH defaults to /tmp/vayumithra.db, which is writable.
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with get_db() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS preferences (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                city_name TEXT DEFAULT '',
                city_admin TEXT DEFAULT '',
                city_country TEXT DEFAULT '',
                latitude REAL,
                longitude REAL,
                lifestyle TEXT DEFAULT 'working professional',
                main_activity TEXT DEFAULT 'commute',
                transport TEXT DEFAULT 'Public Bus / Metro',
                duration_minutes INTEGER DEFAULT 30,
                indoor_concerns TEXT DEFAULT '',
                last_routine_json TEXT DEFAULT '',
                onboarding_completed INTEGER DEFAULT 0,
                home_type TEXT DEFAULT 'apartment',
                cooking_method TEXT DEFAULT 'lpg',
                has_purifier TEXT DEFAULT 'no',
                ventilation_type TEXT DEFAULT 'cross',
                completed_plan_ids_json TEXT DEFAULT '[]',
                completed_plan_date TEXT DEFAULT '',
                updated_at TEXT
            )
            """
        )

        # Safe incremental migration for existing breathewise.db files
        existing_cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(preferences)").fetchall()
        }
        migrations = {
            "onboarding_completed": "INTEGER DEFAULT 0",
            "home_type": "TEXT DEFAULT 'apartment'",
            "cooking_method": "TEXT DEFAULT 'lpg'",
            "has_purifier": "TEXT DEFAULT 'no'",
            "ventilation_type": "TEXT DEFAULT 'cross'",
            "completed_plan_ids_json": "TEXT DEFAULT '[]'",
            "completed_plan_date": "TEXT DEFAULT ''",
        }
        for col, col_def in migrations.items():
            if col not in existing_cols:
                conn.execute(f"ALTER TABLE preferences ADD COLUMN {col} {col_def}")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS impact_actions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                action_type TEXT NOT NULL,
                action_label TEXT NOT NULL,
                notes TEXT DEFAULT '',
                co2_saved_kg REAL DEFAULT 0.0,
                created_at TEXT NOT NULL
            )
            """
        )
        # Never pre-populate a default city like New Delhi on fresh installs
        conn.execute(
            """
            INSERT OR IGNORE INTO preferences (
                id, city_name, city_admin, city_country, latitude, longitude,
                lifestyle, main_activity, transport, duration_minutes, indoor_concerns,
                onboarding_completed, updated_at
            ) VALUES (
                1, '', '', '', NULL, NULL,
                'working professional', 'commute', 'Public Bus / Metro', 30, '',
                0, ?
            )
            """,
            (datetime.now(timezone.utc).isoformat(),),
        )


init_db()


# ---------------------------------------------------------------------------
# AQI standards (US AQI + Official CPCB National AQI sub-index helper)
# ---------------------------------------------------------------------------
def classify_us_aqi(aqi: float | int | None) -> dict[str, Any]:
    if aqi is None:
        return {
            "category": "Unavailable",
            "level": "unknown",
            "color": "#64748b",
            "bg": "#f1f5f9",
            "summary": "Model-based US AQI data is currently unavailable for this location.",
            "guidance": (
                "Check local observations if haze or smoke is visible, and use cautious indoor "
                "source control if anyone in your household is sensitive."
            ),
        }
    val = float(aqi)
    if val <= 50:
        return {
            "category": "Good",
            "level": "good",
            "color": "#15803d",
            "bg": "#ecfdf5",
            "summary": "Air quality is estimated as satisfactory with minimal general health risk.",
            "guidance": (
                "Suitable for normal outdoor activities and brief cross-ventilation, while staying "
                "mindful of localized roadside exhaust."
            ),
        }
    if val <= 100:
        return {
            "category": "Moderate",
            "level": "moderate",
            "color": "#0369a1",
            "bg": "#e0f2fe",
            "summary": "Acceptable overall, though unusually sensitive individuals may experience mild irritation.",
            "guidance": (
                "Most people can proceed normally. Children, older adults, and people with asthma "
                "should avoid prolonged exertion directly beside heavy traffic."
            ),
        }
    if val <= 150:
        return {
            "category": "Unhealthy for Sensitive Groups",
            "level": "sensitive",
            "color": "#b45309",
            "bg": "#fef3c7",
            "summary": "Children, older adults, and people with respiratory or heart conditions face higher risk.",
            "guidance": (
                "Reduce prolonged or vigorous outdoor exertion for sensitive family members. "
                "Prefer lower-pollution windows if the hourly forecast shows a dip."
            ),
        }
    if val <= 200:
        return {
            "category": "Unhealthy",
            "level": "unhealthy",
            "color": "#b91c1c",
            "bg": "#fee2e2",
            "summary": "Everyone may begin experiencing airway irritation, coughing, or fatigue outdoors.",
            "guidance": (
                "Move workouts indoors, shorten outdoor time for children and seniors, wear a "
                "well-fitted N95/FFP2 mask for unavoidable commutes, and reduce indoor smoke sources."
            ),
        }
    if val <= 300:
        return {
            "category": "Very Unhealthy",
            "level": "very_unhealthy",
            "color": "#7e22ce",
            "bg": "#f3e8ff",
            "summary": "Health alert: elevated risk of respiratory and cardiovascular strain across the public.",
            "guidance": (
                "Avoid unnecessary outdoor exertion. Keep children and vulnerable adults in an indoor "
                "space with HEPA filtration if available, and wear a fitted N95 mask outdoors."
            ),
        }
    return {
        "category": "Hazardous",
        "level": "hazardous",
        "color": "#881337",
        "bg": "#ffe4e6",
        "summary": "Severe pollution conditions: serious health impacts are possible across all groups.",
        "guidance": (
            "Remain indoors in the cleanest available room, use HEPA filtration without indoor burning, "
            "and seek medical care promptly if breathing distress occurs."
        ),
    }


# Official India CPCB National AQI breakpoints (concentration in ug/m3 for PM2.5, PM10, NO2, O3, SO2; mg/m3 for CO)
_CPCB_BREAKPOINTS: dict[str, list[tuple[float, float, int, int]]] = {
    "pm2_5": [
        (0, 30, 0, 50),
        (30, 60, 51, 100),
        (60, 90, 101, 200),
        (90, 120, 201, 300),
        (120, 250, 301, 400),
        (250, 500, 401, 500),
    ],
    "pm10": [
        (0, 50, 0, 50),
        (50, 100, 51, 100),
        (100, 250, 101, 200),
        (250, 350, 201, 300),
        (350, 430, 301, 400),
        (430, 600, 401, 500),
    ],
    "nitrogen_dioxide": [
        (0, 40, 0, 50),
        (40, 80, 51, 100),
        (80, 180, 101, 200),
        (180, 280, 201, 300),
        (280, 400, 301, 400),
        (400, 800, 401, 500),
    ],
    "ozone": [
        (0, 50, 0, 50),
        (50, 100, 51, 100),
        (100, 168, 101, 200),
        (168, 208, 201, 300),
        (208, 748, 301, 400),
        (748, 1000, 401, 500),
    ],
    "sulphur_dioxide": [
        (0, 40, 0, 50),
        (40, 80, 51, 100),
        (80, 380, 101, 200),
        (380, 800, 201, 300),
        (800, 1600, 301, 400),
        (1600, 2400, 401, 500),
    ],
}


def _cpcb_subindex(pollutant: str, conc: float | None) -> int | None:
    if conc is None or pollutant not in _CPCB_BREAKPOINTS:
        return None
    val = max(0.0, float(conc))
    for bp_lo, bp_hi, i_lo, i_hi in _CPCB_BREAKPOINTS[pollutant]:
        if val <= bp_hi:
            span = max(1e-6, bp_hi - bp_lo)
            return round(((i_hi - i_lo) / span) * (val - bp_lo) + i_lo)
    return 500


def compute_indicative_cpcb_aqi(current: dict[str, Any]) -> dict[str, Any]:
    """Compute an indicative CPCB NAQI sub-index estimate using official breakpoints.

    Note: Official CPCB NAQI requires 24-hour averages (8-hour for O3/CO) from at least
    3 pollutants including PM2.5 or PM10. Because Open-Meteo provides model-based current/hourly
    concentrations rather than 24h regulatory station averages, this is clearly marked as an
    indicative CPCB-breakpoint estimate.
    """
    sub_indices: dict[str, int] = {}
    for key in ("pm2_5", "pm10", "nitrogen_dioxide", "ozone", "sulphur_dioxide"):
        sub = _cpcb_subindex(key, current.get(key))
        if sub is not None:
            sub_indices[key] = sub

    has_pm = "pm2_5" in sub_indices or "pm10" in sub_indices
    if len(sub_indices) < 3 or not has_pm:
        return {
            "value": None,
            "category": "Insufficient Data",
            "prominent_pollutant": None,
            "sub_indices": sub_indices,
            "note": "Official CPCB methodology requires at least 3 pollutants including PM2.5 or PM10.",
        }

    prominent_key = max(sub_indices, key=lambda k: sub_indices[k])
    val = sub_indices[prominent_key]
    if val <= 50:
        cat = "Good"
    elif val <= 100:
        cat = "Satisfactory"
    elif val <= 200:
        cat = "Moderately Polluted"
    elif val <= 300:
        cat = "Poor"
    elif val <= 400:
        cat = "Very Poor"
    else:
        cat = "Severe"

    labels = {
        "pm2_5": "PM2.5",
        "pm10": "PM10",
        "nitrogen_dioxide": "NO2",
        "ozone": "O3",
        "sulphur_dioxide": "SO2",
    }
    return {
        "value": val,
        "category": cat,
        "prominent_pollutant": labels.get(prominent_key, prominent_key),
        "sub_indices": sub_indices,
        "note": (
            "Indicative estimate computed with official CPCB NAQI breakpoints on current Open-Meteo "
            "model concentrations (not a 24-hour regulatory monitoring-station average)."
        ),
    }


def analyze_hourly_trend(hourly: list[dict[str, Any]], is_demo: bool = False) -> dict[str, Any]:
    """Analyze hourly forecast points for peak periods, lower-pollution dips, and diurnal pattern."""
    valid = [h for h in hourly if h.get("us_aqi") is not None]
    if len(valid) < 3:
        return {
            "available": False,
            "summary": "Insufficient hourly forecast points to determine a reliable intraday trend.",
            "best_window": None,
            "peak_window": None,
            "pattern": "unavailable",
        }

    # Focus daytime outdoor windows (06:00 - 21:00) where parseable
    daytime: list[dict[str, Any]] = []
    for pt in valid:
        try:
            hr = datetime.fromisoformat(pt["time"]).hour
        except (TypeError, ValueError):
            hr = 12
        if 6 <= hr <= 21:
            daytime.append(pt)

    pool = daytime if len(daytime) >= 3 else valid
    lowest = min(pool, key=lambda p: p["us_aqi"])
    highest = max(pool, key=lambda p: p["us_aqi"])

    # Also evaluate best 2-hour consecutive daytime block
    best_block = None
    if len(pool) >= 2:
        best_avg = float("inf")
        for i in range(len(pool) - 1):
            avg_val = (pool[i]["us_aqi"] + pool[i + 1]["us_aqi"]) / 2.0
            if avg_val < best_avg:
                best_avg = avg_val
                best_block = {
                    "start_label": pool[i]["label"],
                    "end_label": pool[i + 1]["label"],
                    "avg_aqi": round(avg_val),
                    "min_aqi": min(pool[i]["us_aqi"], pool[i + 1]["us_aqi"]),
                    "max_aqi": max(pool[i]["us_aqi"], pool[i + 1]["us_aqi"]),
                }

    spread = highest["us_aqi"] - lowest["us_aqi"]
    first_aqi = valid[0]["us_aqi"]
    last_aqi = valid[-1]["us_aqi"]
    net_change = last_aqi - first_aqi

    if spread < 15:
        pattern = "steady"
        pattern_text = (
            f"Projected air quality stays relatively steady across the day (between US AQI {lowest['us_aqi']} "
            f"and {highest['us_aqi']}), without a major clean-air break."
        )
    elif net_change >= 25:
        pattern = "worsening"
        pattern_text = (
            f"Pollution is projected to build later in the forecast, rising from US AQI {first_aqi} toward "
            f"{highest['us_aqi']} around {highest['label']}."
        )
    elif net_change <= -25:
        pattern = "improving"
        pattern_text = (
            f"Forecast shows gradual dispersion, easing from elevated levels near {highest['label']} "
            f"(US AQI {highest['us_aqi']}) toward {lowest['us_aqi']} around {lowest['label']}."
        )
    else:
        pattern = "diurnal"
        pattern_text = (
            f"Air quality fluctuates noticeably—peaking around {highest['label']} (US AQI {highest['us_aqi']}) "
            f"and dipping relatively lower near {lowest['label']} (US AQI {lowest['us_aqi']})."
        )

    # Only recommend a cleaner window if data actually shows a meaningful dip AND isn't hazardous everywhere
    has_cleaner_dip = spread >= 15 and lowest["us_aqi"] <= 150
    qualifier = " (Demo Sample Forecast)" if is_demo else " (Open-Meteo / CAMS Hourly Forecast)"
    if has_cleaner_dip and best_block:
        window_note = (
            f"Relatively lower-pollution window: {best_block['start_label']}–{best_block['end_label']} "
            f"(projected ~{best_block['avg_aqi']} US AQI). Note: lower does not mean zero risk—keep sensitive exposure moderate."
        )
    elif lowest["us_aqi"] > 150:
        window_note = (
            f"No low-risk outdoor window appears in the forecast (even the lowest point near {lowest['label']} is "
            f"US AQI {lowest['us_aqi']}). Prioritize indoor alternatives."
        )
    else:
        window_note = (
            f"Air quality remains fairly uniform (lowest ~{lowest['us_aqi']} US AQI near {lowest['label']})."
        )

    return {
        "available": True,
        "summary": f"{pattern_text} {window_note}{qualifier}",
        "pattern": pattern,
        "spread": spread,
        "has_cleaner_dip": has_cleaner_dip,
        "best_window": best_block,
        "lowest_point": {"label": lowest["label"], "us_aqi": lowest["us_aqi"], "time": lowest["time"]},
        "peak_window": {"label": highest["label"], "us_aqi": highest["us_aqi"], "time": highest["time"]},
    }


def build_demo_air_quality(
    city_name: str = "New Delhi",
    lat: float | None = None,
    lon: float | None = None,
) -> dict[str, Any]:
    """Generate clearly labeled sample winter-smog air quality data for Demo Mode."""
    matched = DEMO_CITIES[0]
    lower_name = (city_name or "").strip().lower()
    for item in DEMO_CITIES:
        if item["name"].lower() == lower_name:
            matched = item
            break

    base_aqi = matched["base_aqi"]
    multipliers = [
        1.14, 1.18, 1.15, 1.10, 1.04, 0.96, 0.86, 0.78,
        0.74, 0.76, 0.84, 0.94, 1.05, 1.12, 1.16, 1.18,
        1.15, 1.10, 1.06, 1.04, 1.03, 1.05, 1.09, 1.13,
    ]
    now = datetime.now().replace(minute=0, second=0, microsecond=0)
    hourly_points = []
    for idx in range(24):
        ts = now + timedelta(hours=idx)
        hour_factor = multipliers[ts.hour % 24]
        hourly_points.append(
            {
                "time": ts.strftime("%Y-%m-%dT%H:00"),
                "label": ts.strftime("%I %p").lstrip("0"),
                "us_aqi": round(base_aqi * hour_factor),
                "pm2_5": round(matched["pm2_5"] * hour_factor, 1),
                "pm10": round(matched["pm10"] * hour_factor, 1),
                "ozone": round(matched["ozone"] * (1.35 - 0.35 * hour_factor), 1),
                "nitrogen_dioxide": round(matched["nitrogen_dioxide"] * hour_factor, 1),
            }
        )

    current_point = hourly_points[0]
    current_obj = {
        "us_aqi": current_point["us_aqi"],
        "european_aqi": round(current_point["us_aqi"] * 0.65),
        "pm2_5": current_point["pm2_5"],
        "pm10": current_point["pm10"],
        "ozone": current_point["ozone"],
        "nitrogen_dioxide": current_point["nitrogen_dioxide"],
        "carbon_monoxide": matched.get("carbon_monoxide"),
        "sulphur_dioxide": matched.get("sulphur_dioxide"),
        "time": current_point["time"],
    }
    classification = classify_us_aqi(current_obj["us_aqi"])
    cpcb = compute_indicative_cpcb_aqi(current_obj)
    trend = analyze_hourly_trend(hourly_points, is_demo=True)

    return {
        "is_demo": True,
        "data_type": "demo_simulated",
        "data_type_label": "Demo Sample Data (Simulated — Not Real-Time)",
        "city": {
            "name": city_name or matched["name"],
            "admin1": matched["admin1"],
            "country": matched["country"],
            "latitude": lat if lat is not None else matched["latitude"],
            "longitude": lon if lon is not None else matched["longitude"],
        },
        "data_source": "VayuMithra Demo Sample Dataset (Simulated Winter Smog Profile)",
        "provider_attribution": "Simulated sample scenario for offline/demo exploration (not live Open-Meteo/CAMS data).",
        "last_updated": current_point["time"],
        "is_stale": False,
        "timezone": "Local (Demo)",
        "current": current_obj,
        "classification": classification,
        "cpcb_indicative": cpcb,
        "trend_analysis": trend,
        "hourly": hourly_points,
        "demo_note": matched["profile_note"],
    }


def _safe_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return round(float(value), 1)
    except (TypeError, ValueError):
        return None


def _safe_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Routes: Pages, Status, Preferences & Geolocation
# ---------------------------------------------------------------------------
@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/status", methods=["GET"])
def api_status():
    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
    with get_db() as conn:
        pref_row = conn.execute("SELECT * FROM preferences WHERE id = 1").fetchone()
    prefs = dict(pref_row) if pref_row else {}
    today_str = datetime.now().strftime("%Y-%m-%d")
    if prefs.get("completed_plan_date") != today_str:
        prefs["completed_plan_ids"] = []
    else:
        try:
            prefs["completed_plan_ids"] = json.loads(prefs.get("completed_plan_ids_json") or "[]")
        except json.JSONDecodeError:
            prefs["completed_plan_ids"] = []

    return jsonify(
        {
            "status": "ok",
            "app_name": "VayuMithra",
            "tagline": "Your Intelligent Clean-Air Companion",
            "gemini_configured": bool(gemini_key),
            "gemini_model": os.environ.get("GEMINI_MODEL", "gemini-2.5-flash"),
            "demo_cities": DEMO_CITIES,
            "default_emission_factors": DEFAULT_EMISSION_FACTORS,
            "action_catalog": ACTION_CATALOG,
            "preferences": prefs,
        }
    )


@app.route("/api/preferences", methods=["POST"])
def api_save_preferences():
    data = request.get_json(silent=True) or {}
    with get_db() as conn:
        row = conn.execute("SELECT * FROM preferences WHERE id = 1").fetchone()
        current = dict(row) if row else {}

        city_name = (data.get("city_name") if "city_name" in data else current.get("city_name") or "").strip()
        city_admin = (data.get("city_admin") if "city_admin" in data else current.get("city_admin") or "").strip()
        city_country = (data.get("city_country") if "city_country" in data else current.get("city_country") or "").strip()

        lat = data.get("latitude", current.get("latitude"))
        lon = data.get("longitude", current.get("longitude"))
        if lat is not None and lon is not None:
            try:
                lat = float(lat)
                lon = float(lon)
                if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                    return jsonify({"error": "Coordinates out of valid geographic range."}), 400
            except (TypeError, ValueError):
                return jsonify({"error": "Invalid coordinate values."}), 400

        lifestyle = (data.get("lifestyle") or current.get("lifestyle") or "working professional").strip()
        main_activity = (data.get("main_activity") or current.get("main_activity") or "commute").strip()
        transport = (data.get("transport") or current.get("transport") or "Public Bus / Metro").strip()
        indoor_concerns = (
            data.get("indoor_concerns")
            if "indoor_concerns" in data
            else (current.get("indoor_concerns") or "")
        ).strip()

        try:
            duration = int(data.get("duration_minutes", current.get("duration_minutes") or 30))
        except (TypeError, ValueError):
            duration = 30
        duration = max(5, min(720, duration))

        onboarding_completed = int(
            bool(data.get("onboarding_completed", current.get("onboarding_completed", 0)))
        )

        home_type = (data.get("home_type") or current.get("home_type") or "apartment").strip()
        cooking_method = (data.get("cooking_method") or current.get("cooking_method") or "lpg").strip()
        has_purifier = (data.get("has_purifier") or current.get("has_purifier") or "no").strip()
        ventilation_type = (data.get("ventilation_type") or current.get("ventilation_type") or "cross").strip()

        completed_ids = data.get("completed_plan_ids")
        today_str = datetime.now().strftime("%Y-%m-%d")
        if isinstance(completed_ids, list):
            completed_json = json.dumps([str(x) for x in completed_ids[:20]])
            completed_date = today_str
        else:
            completed_json = current.get("completed_plan_ids_json") or "[]"
            completed_date = current.get("completed_plan_date") or ""

        conn.execute(
            """
            UPDATE preferences
            SET city_name = ?, city_admin = ?, city_country = ?, latitude = ?, longitude = ?,
                lifestyle = ?, main_activity = ?, transport = ?, duration_minutes = ?,
                indoor_concerns = ?, onboarding_completed = ?, home_type = ?,
                cooking_method = ?, has_purifier = ?, ventilation_type = ?,
                completed_plan_ids_json = ?, completed_plan_date = ?, updated_at = ?
            WHERE id = 1
            """,
            (
                city_name,
                city_admin,
                city_country,
                lat,
                lon,
                lifestyle,
                main_activity,
                transport,
                duration,
                indoor_concerns,
                onboarding_completed,
                home_type,
                cooking_method,
                has_purifier,
                ventilation_type,
                completed_json,
                completed_date,
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        updated = dict(conn.execute("SELECT * FROM preferences WHERE id = 1").fetchone())

    return jsonify({"status": "saved", "preferences": updated})


@app.route("/api/reverse-geocode", methods=["GET"])
def api_reverse_geocode():
    try:
        lat = float(request.args.get("lat", ""))
        lon = float(request.args.get("lon", ""))
    except ValueError:
        return jsonify({"error": "Valid lat and lon parameters are required."}), 400

    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return jsonify({"error": "Coordinates out of valid range."}), 400

    try:
        resp = requests.get(
            NOMINATIM_REVERSE_URL,
            params={"lat": lat, "lon": lon, "format": "jsonv2", "zoom": 10},
            headers={"User-Agent": "VayuMithra-CleanAirCompanion/1.0"},
            timeout=6,
        )
        resp.raise_for_status()
        payload = resp.json()
        addr = payload.get("address") or {}
        name = (
            addr.get("city")
            or addr.get("town")
            or addr.get("village")
            or addr.get("suburb")
            or addr.get("county")
            or f"Location ({lat:.2f}, {lon:.2f})"
        )
        return jsonify(
            {
                "name": name,
                "admin1": addr.get("state") or "",
                "country": addr.get("country") or "",
                "latitude": lat,
                "longitude": lon,
            }
        )
    except requests.RequestException:
        # Graceful coordinate fallback if reverse-geocoding service is unreachable
        return jsonify(
            {
                "name": f"My Location ({lat:.2f}, {lon:.2f})",
                "admin1": "",
                "country": "",
                "latitude": lat,
                "longitude": lon,
            }
        )


# ---------------------------------------------------------------------------
# Routes: Geocoding & Air Quality (Open-Meteo + Demo Mode)
# ---------------------------------------------------------------------------
@app.route("/api/geocode", methods=["GET"])
def api_geocode():
    query = (request.args.get("q") or "").strip()
    demo_only = request.args.get("demo", "").lower() == "true"

    if len(query) < 2:
        return jsonify({"error": "Please enter at least 2 characters for a city name."}), 400

    if demo_only:
        q_lower = query.lower()
        matches = [
            c
            for c in DEMO_CITIES
            if q_lower in c["name"].lower() or q_lower in c["country"].lower()
        ]
        if not matches:
            matches = [
                {
                    "id": f"demo-custom-{q_lower}",
                    "name": query.title(),
                    "admin1": "Sample Region",
                    "country": "Demo Mode",
                    "latitude": 28.6139,
                    "longitude": 77.2090,
                }
            ]
        return jsonify(
            {
                "is_demo": True,
                "data_source": "VayuMithra Demo City Directory (Sample Coordinates)",
                "results": matches,
            }
        )

    try:
        resp = requests.get(
            OPEN_METEO_GEOCODE_URL,
            params={"name": query, "count": 6, "language": "en", "format": "json"},
            timeout=REQUEST_TIMEOUT_SEC,
        )
        resp.raise_for_status()
        payload = resp.json()
    except requests.RequestException as exc:
        return (
            jsonify(
                {
                    "error": (
                        f"Could not reach Open-Meteo Geocoding API ({exc.__class__.__name__}). "
                        "You can switch to Demo Mode to explore with sample locations."
                    ),
                    "demo_available": True,
                }
            ),
            502,
        )

    raw_results = payload.get("results") or []
    results = []
    for item in raw_results:
        results.append(
            {
                "id": item.get("id"),
                "name": item.get("name"),
                "admin1": item.get("admin1") or "",
                "country": item.get("country") or "",
                "latitude": item.get("latitude"),
                "longitude": item.get("longitude"),
                "population": item.get("population"),
            }
        )

    return jsonify(
        {
            "is_demo": False,
            "data_source": "Open-Meteo Geocoding API",
            "results": results,
        }
    )


@app.route("/api/air-quality", methods=["GET"])
def api_air_quality():
    demo_mode = request.args.get("demo", "").lower() == "true"
    city_name = (request.args.get("city") or "").strip()
    admin1 = (request.args.get("admin1") or "").strip()
    country = (request.args.get("country") or "").strip()

    try:
        lat = float(request.args.get("lat", ""))
        lon = float(request.args.get("lon", ""))
    except ValueError:
        if demo_mode:
            return jsonify(build_demo_air_quality(city_name=city_name or "New Delhi"))
        return jsonify({"error": "Valid latitude and longitude coordinates are required."}), 400

    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return jsonify({"error": "Coordinates out of valid geographic range."}), 400

    if not city_name:
        city_name = f"Location ({lat:.2f}, {lon:.2f})"

    if demo_mode:
        demo_data = build_demo_air_quality(city_name=city_name, lat=lat, lon=lon)
        if admin1:
            demo_data["city"]["admin1"] = admin1
        if country:
            demo_data["city"]["country"] = country
        return jsonify(demo_data)

    try:
        resp = requests.get(
            OPEN_METEO_AQ_URL,
            params={
                "latitude": lat,
                "longitude": lon,
                "current": "us_aqi,european_aqi,pm2_5,pm10,ozone,nitrogen_dioxide,carbon_monoxide,sulphur_dioxide",
                "hourly": "us_aqi,pm2_5,pm10,ozone,nitrogen_dioxide",
                "timezone": "auto",
                "forecast_days": 2,
            },
            timeout=REQUEST_TIMEOUT_SEC,
        )
        resp.raise_for_status()
        payload = resp.json()
    except requests.RequestException as exc:
        return (
            jsonify(
                {
                    "error": (
                        f"Unable to reach Open-Meteo Air Quality API ({exc.__class__.__name__}). "
                        "Live model estimates are unavailable right now; enable Demo Mode to explore with clearly labeled sample data."
                    ),
                    "demo_available": True,
                }
            ),
            502,
        )

    current = payload.get("current") or {}
    hourly = payload.get("hourly") or {}
    times = hourly.get("time") or []
    us_aqi_arr = hourly.get("us_aqi") or []
    pm25_arr = hourly.get("pm2_5") or []
    pm10_arr = hourly.get("pm10") or []
    o3_arr = hourly.get("ozone") or []
    no2_arr = hourly.get("nitrogen_dioxide") or []

    start_idx = 0
    current_time_str = current.get("time") or ""
    current_hour_prefix = current_time_str[:13]
    if current_hour_prefix and times:
        for idx, t in enumerate(times):
            if t.startswith(current_hour_prefix):
                start_idx = idx
                break

    hourly_points = []
    for idx in range(start_idx, min(start_idx + 24, len(times))):
        t_str = times[idx]
        try:
            dt = datetime.fromisoformat(t_str)
            label = dt.strftime("%I %p").lstrip("0")
        except ValueError:
            label = t_str[-5:]
        hourly_points.append(
            {
                "time": t_str,
                "label": label,
                "us_aqi": _safe_int(us_aqi_arr[idx]) if idx < len(us_aqi_arr) else None,
                "pm2_5": _safe_float(pm25_arr[idx]) if idx < len(pm25_arr) else None,
                "pm10": _safe_float(pm10_arr[idx]) if idx < len(pm10_arr) else None,
                "ozone": _safe_float(o3_arr[idx]) if idx < len(o3_arr) else None,
                "nitrogen_dioxide": _safe_float(no2_arr[idx]) if idx < len(no2_arr) else None,
            }
        )

    current_obj = {
        "us_aqi": _safe_int(current.get("us_aqi")),
        "european_aqi": _safe_int(current.get("european_aqi")),
        "pm2_5": _safe_float(current.get("pm2_5")),
        "pm10": _safe_float(current.get("pm10")),
        "ozone": _safe_float(current.get("ozone")),
        "nitrogen_dioxide": _safe_float(current.get("nitrogen_dioxide")),
        "carbon_monoxide": _safe_float(current.get("carbon_monoxide")),
        "sulphur_dioxide": _safe_float(current.get("sulphur_dioxide")),
        "time": current_time_str,
    }
    classification = classify_us_aqi(current_obj["us_aqi"])
    cpcb = compute_indicative_cpcb_aqi(current_obj)
    trend = analyze_hourly_trend(hourly_points, is_demo=False)

    # Check data freshness transparently using returned source timestamp (never substitute system clock)
    is_stale = False
    if current_time_str:
        try:
            obs_dt = datetime.fromisoformat(current_time_str)
            utc_offset_sec = payload.get("utc_offset_seconds") or 0
            now_in_loc = datetime.now(timezone.utc) + timedelta(seconds=int(utc_offset_sec))
            obs_naive = obs_dt.replace(tzinfo=None)
            now_naive = now_in_loc.replace(tzinfo=None)
            if abs((now_naive - obs_naive).total_seconds()) > 3 * 3600:
                is_stale = True
        except (TypeError, ValueError):
            pass

    # Save selected location in SQLite preferences
    with get_db() as conn:
        conn.execute(
            """
            UPDATE preferences
            SET city_name = ?, city_admin = ?, city_country = ?, latitude = ?, longitude = ?, updated_at = ?
            WHERE id = 1
            """,
            (city_name, admin1, country, lat, lon, datetime.now(timezone.utc).isoformat()),
        )

    return jsonify(
        {
            "is_demo": False,
            "data_type": "model_estimate",
            "data_type_label": "Model-Based Current Estimate & Forecast",
            "city": {
                "name": city_name,
                "admin1": admin1,
                "country": country,
                "latitude": payload.get("latitude", lat),
                "longitude": payload.get("longitude", lon),
            },
            "data_source": "Open-Meteo Air Quality API (CAMS Atmospheric Model)",
            "provider_attribution": (
                "Air-quality data provided by Open-Meteo using Copernicus Atmosphere Monitoring Service (CAMS) "
                "numerical atmospheric models—these are gridded model estimates, not direct ground-sensor readings."
            ),
            "last_updated": current_time_str or "Timestamp not provided by source",
            "is_stale": is_stale,
            "timezone": payload.get("timezone") or "auto",
            "current": current_obj,
            "classification": classification,
            "cpcb_indicative": cpcb,
            "trend_analysis": trend,
            "hourly": hourly_points,
        }
    )


# ---------------------------------------------------------------------------
# Routes: Intelligent Recommendation Engine ("Your Plan for Today")
# ---------------------------------------------------------------------------
@app.route("/api/routine", methods=["POST"])
def api_routine():
    data = request.get_json(silent=True) or {}
    city = (data.get("city") or "").strip()
    lifestyle = (data.get("lifestyle") or "working professional").strip().lower()
    main_activity = (data.get("main_activity") or "commute").strip().lower()
    transport = (data.get("transport") or "Public Bus / Metro").strip()
    indoor_concerns = (data.get("indoor_concerns") or "").strip()
    is_demo = bool(data.get("is_demo"))

    try:
        duration = int(data.get("duration_minutes", 30))
    except (TypeError, ValueError):
        return jsonify({"error": "Outdoor activity duration must be a valid number of minutes."}), 400

    if not city:
        return jsonify({"error": "Please select or enter a city first."}), 400
    if not (5 <= duration <= 720):
        return jsonify({"error": "Outdoor duration should be between 5 and 720 minutes."}), 400

    valid_lifestyles = {"student", "working professional", "parent", "senior citizen", "other"}
    if lifestyle not in valid_lifestyles:
        lifestyle = "other"

    valid_activities = {"commute", "school", "office", "exercise", "shopping", "home"}
    if main_activity not in valid_activities:
        main_activity = "commute"

    aq_payload = data.get("air_quality") or {}
    current = aq_payload.get("current") or {}
    current_aqi = _safe_int(current.get("us_aqi"))
    hourly = aq_payload.get("hourly") or []
    trend = aq_payload.get("trend_analysis") or analyze_hourly_trend(hourly, is_demo=is_demo)

    valid_hours = [h for h in hourly if h.get("us_aqi") is not None]
    best_win = trend.get("best_window")
    peak_win = trend.get("peak_window")
    lowest_pt = trend.get("lowest_point")
    has_cleaner_dip = bool(trend.get("has_cleaner_dip"))

    forecast_basis = "Demo Sample Forecast" if is_demo else "Hourly Forecast Data"
    aq_basis = "Demo Sample Data" if is_demo else "Air-Quality Data"

    # Build 4 structured, explainable recommendations for "Your Plan for Today"
    plan_items: list[dict[str, str]] = []

    # 1. Outdoor Timing & Activity Pacing
    if valid_hours and lowest_pt and peak_win:
        if has_cleaner_dip and best_win:
            what_1 = (
                f"Schedule your {duration}-minute {main_activity} window between {best_win['start_label']} and "
                f"{best_win['end_label']}, and avoid peak hours around {peak_win['label']}."
            )
            why_1 = (
                f"The hourly trend projects a relatively lower pollution dip (~{best_win['avg_aqi']} US AQI) during "
                f"{best_win['start_label']}–{best_win['end_label']}, compared to {peak_win['us_aqi']} US AQI around {peak_win['label']}."
            )
            when_1 = f"{best_win['start_label']} – {best_win['end_label']} today"
            benefit_1 = "Reduces cumulative particulate inhalation without canceling essential daytime movement."
            basis_1 = forecast_basis
        elif lowest_pt["us_aqi"] > 150:
            what_1 = (
                f"Move non-essential {main_activity} indoors today and keep unavoidable time outside shorter than {duration} minutes."
            )
            why_1 = (
                f"All forecast hours remain elevated (even the lowest point near {lowest_pt['label']} is US AQI "
                f"{lowest_pt['us_aqi']}). No low-risk outdoor window is supported by the forecast."
            )
            when_1 = "All day — especially during morning and evening spikes"
            benefit_1 = "Protects airways and heart health from high PM2.5 and particle loading."
            basis_1 = forecast_basis
        else:
            what_1 = (
                f"Proceed with moderate-paced {main_activity} (~{duration} min) away from heavy traffic corridors."
            )
            why_1 = (
                f"Hourly forecast stays relatively steady (between {lowest_pt['us_aqi']} and {peak_win['us_aqi']} US AQI) "
                "without sharp spikes."
            )
            when_1 = "Daytime hours, avoiding congested rush-hour junctions"
            benefit_1 = "Limits localized tailpipe exposure while maintaining daily activity."
            basis_1 = forecast_basis
    else:
        what_1 = (
            f"Keep outdoor {main_activity} brief and avoid early-morning (06:00–09:00) and evening rush hours."
        )
        why_1 = (
            "Hourly forecast data is currently unavailable for this location, so precautionary urban timing is advised."
        )
        when_1 = "Midday hours if air appears visually clear"
        benefit_1 = "Reduces exposure during typical temperature-inversion and traffic peaks."
        basis_1 = "General Guidance"

    plan_items.append(
        {
            "id": "plan-timing",
            "title": "Time Your Outdoor Activity",
            "what": what_1,
            "why": why_1,
            "when": when_1,
            "benefit": benefit_1,
            "basis": basis_1,
            "action_type": "cleaner_commute",
        }
    )

    # 2. Commute & Sustainable Mobility Recommendation
    t_lower = transport.lower()
    high_aqi = current_aqi is not None and current_aqi > 150
    mod_aqi = current_aqi is not None and 101 <= current_aqi <= 150

    if "walk" in t_lower or "cycl" in t_lower or "bike" in t_lower or "two-wheeler" in t_lower or "scooter" in t_lower:
        if high_aqi:
            what_2 = (
                f"Switch from {transport} to enclosed public transit (metro or bus) today, or wear a snug N95/FFP2 mask at a gentle pace."
            )
            why_2 = (
                f"Current US AQI is {current_aqi}; open-air exertion increases breathing volume and draws fine particles deeper into the lungs."
            )
            when_2 = "Morning and evening commute trips"
            benefit_2 = "Substantially lowers fine-particle intake while keeping tailpipe emissions low."
            basis_2 = aq_basis
        elif mod_aqi:
            what_2 = f"Take quieter backstreets for your {transport} trip and carry an N95/FFP2 mask for congested intersections."
            why_2 = f"At US AQI {current_aqi}, roadside exhaust adds concentrated PM2.5 and NO2 spikes."
            when_2 = "During peak commuter hours"
            benefit_2 = "Cuts direct roadside exhaust exposure while preserving zero/low-emission travel."
            basis_2 = aq_basis
        else:
            what_2 = f"Continue using {transport} on low-traffic side streets."
            why_2 = (
                f"Current AQI ({current_aqi}) supports active travel, and side streets reduce direct vehicle exhaust."
                if current_aqi is not None
                else "Active travel avoids tailpipe emissions; quieter routes reduce roadside exhaust."
            )
            when_2 = "Daily commute & errands"
            benefit_2 = "Supports fitness and avoids ~0.19 kg CO2e per km compared to a solo car trip."
            basis_2 = aq_basis if current_aqi is not None else "General Guidance"
    elif "car" in t_lower:
        what_2 = (
            "Combine errands into one trip, keep cabin windows closed in heavy traffic, and switch AC to recirculate mode."
        )
        why_2 = (
            "Recirculate mode prevents traffic NO2 and PM2.5 from pulling into the cabin, while combining trips reduces cold-start emissions."
        )
        when_2 = "Whenever driving through congested intersections or elevated smog"
        benefit_2 = "Lowers in-cabin pollutant exposure and reduces fuel use by avoiding duplicate trips."
        basis_2 = aq_basis if current_aqi is not None else "General Guidance"
    elif "bus" in t_lower or "metro" in t_lower or "train" in t_lower or "transit" in t_lower:
        what_2 = (
            f"Keep using {transport}; wait away from idling exhaust pipes and wear a fitted N95 mask if AQI exceeds 150."
        )
        why_2 = (
            f"Public transit lowers per-person urban emissions, and stepping back from bus lanes cuts short-range diesel particulate exposure."
        )
        when_2 = "At roadside transit stops during peak traffic"
        benefit_2 = "Avoids ~50–80% of solo car CO2e per km while managing personal exposure."
        basis_2 = aq_basis if current_aqi is not None else "General Guidance"
    else:
        what_2 = "Work or study indoors during traffic peaks and bundle any necessary outdoor errands into one midday trip."
        why_2 = "Minimizes roadside exposure and reduces extra vehicle trips."
        when_2 = "Throughout work or study hours"
        benefit_2 = "Keeps exposure low and prevents avoidable commuter emissions."
        basis_2 = "General Guidance"

    plan_items.append(
        {
            "id": "plan-commute",
            "title": "Safer, Lower-Emission Travel",
            "what": what_2,
            "why": why_2,
            "when": when_2,
            "benefit": benefit_2,
            "basis": basis_2,
            "action_type": "used_public_transport" if ("bus" in t_lower or "metro" in t_lower or high_aqi) else "combined_errands",
        }
    )

    # 3. Indoor Source Control & Ventilation Balance
    if current_aqi is not None and current_aqi > 100:
        what_3 = (
            "Limit outdoor window opening during high-AQI hours, run your kitchen exhaust while cooking, and avoid burning incense or candles."
        )
        why_3 = (
            f"At US AQI {current_aqi}, open windows let outdoor PM2.5 infiltrate, while cooking and indoor burning can trap smoke inside."
        )
        when_3 = "During meal prep and evening smog buildup"
        benefit_3 = "Prevents indoor PM2.5 from rising higher than outdoor levels."
        basis_3 = aq_basis
    else:
        what_3 = (
            "Use brief 15–20 minute cross-ventilation during cleaner hours and keep kitchen exhaust fans on while cooking."
        )
        why_3 = (
            "Even when outdoor air is moderate/good, cooking fumes and stale indoor CO2 accumulate if rooms stay sealed continuously."
        )
        when_3 = "Midday or whenever outdoor AQI is below 100"
        benefit_3 = "Refreshes indoor air safely without trapping cooking pollutants."
        basis_3 = aq_basis if current_aqi is not None else "General Guidance"

    plan_items.append(
        {
            "id": "plan-indoor",
            "title": "Balance Indoor Source Control & Ventilation",
            "what": what_3,
            "why": why_3,
            "when": when_3,
            "benefit": benefit_3,
            "basis": basis_3,
            "action_type": "reduced_indoor_sources",
        }
    )

    # 4. Lifestyle / Household Protection Recommendation
    lifestyle_map = {
        "parent": (
            "Protect Children & Create a Clean-Air Bedroom",
            "Keep children's vigorous outdoor play indoors when AQI > 150, wash hands/faces after returning home, and run HEPA filtration in sleeping areas if available.",
            "Children breathe faster relative to body weight and are more sensitive to fine particulate matter.",
            "After school/outdoor return and 1–2 hours before bedtime",
            "Reduces overnight respiratory irritation for kids and caregivers.",
        ),
        "senior citizen": (
            "Swap Early Walks for Gentle Indoor Movement",
            "Avoid early-morning winter walks near roads, choose indoor stretching or hallway walks, and keep prescribed inhalers or medications accessible.",
            "Morning temperature inversions trap dense smog near ground level, which can strain older airways and cardiovascular health.",
            "Early morning (06:00–09:00) and late evening",
            "Maintains daily mobility safely without high-particulate exposure.",
        ),
        "student": (
            "Shift Sports & Campus Travel Around Forecast Dips",
            "Move high-intensity sports indoors if AQI > 150, travel with friends via shared transit, and wear an N95 mask on open-air commutes during haze.",
            "Heavy breathing during outdoor sports multiplies pollutant intake compared to resting indoors.",
            "Afternoon sports or evening campus return",
            "Protects stamina and lung comfort during busy study days.",
        ),
        "working professional": (
            "Batch Errands & Protect Your Workday Breathing",
            "Combine errands onto your primary commute, take indoor stretch breaks instead of roadside coffee walks when AQI is elevated, and avoid open-air trash/leaf burning nearby.",
            "Consolidating trips cuts cold-start emissions while reducing peak-hour exposure.",
            "Lunch break and evening commute home",
            "Saves time, cuts weekly CO2e, and limits cumulative smog fatigue.",
        ),
        "other": (
            "Maintain Damp Cleaning & Smoke-Free Surroundings",
            "Use damp mopping instead of dry sweeping to trap settled dust, and avoid burning household or garden waste.",
            "Dry sweeping resuspends fine dust, while open burning creates immediate localized PM2.5 spikes.",
            "Daily home upkeep",
            "Keeps indoor surfaces dust-free and prevents neighborhood smoke spikes.",
        ),
    }
    l_title, l_what, l_why, l_when, l_benefit = lifestyle_map.get(lifestyle, lifestyle_map["other"])
    if indoor_concerns:
        l_what += f" (Tailored note for your concern: {indoor_concerns}.)"

    plan_items.append(
        {
            "id": "plan-lifestyle",
            "title": l_title,
            "what": l_what,
            "why": l_why,
            "when": l_when,
            "benefit": l_benefit,
            "basis": aq_basis if current_aqi is not None else "General Guidance",
            "action_type": "indoor_air_protection",
        }
    )

    routine_result = {
        "city": city,
        "is_demo": is_demo,
        "current_aqi": current_aqi,
        "profile": {
            "lifestyle": lifestyle,
            "main_activity": main_activity,
            "transport": transport,
            "duration_minutes": duration,
        },
        "plan_items": plan_items,
        # Backward-compatible fields preserved for API continuity
        "outdoor_timing": f"{what_1} ({why_1})",
        "commute_guidance": f"{what_2} ({why_2})",
        "indoor_alternatives": f"{what_3} ({why_3})",
        "schedule": {
            "morning": "Keep windows shut during early winter morning inversions; check hourly trend before leaving and wear a fitted N95 mask if AQI > 150.",
            "afternoon": f"{what_1} {what_3}",
            "evening": f"{l_what} Avoid outdoor burning and run kitchen exhaust during dinner prep.",
        },
        "data_note": (
            "Generated using clearly labeled Demo Sample Data (not real-time)."
            if is_demo
            else (
                "Grounded in Open-Meteo / CAMS model estimates and hourly forecast."
                if valid_hours
                else "Live hourly AQI unavailable; general precautionary guidance applied."
            )
        ),
    }

    with get_db() as conn:
        conn.execute(
            """
            UPDATE preferences
            SET city_name = ?, lifestyle = ?, main_activity = ?, transport = ?,
                duration_minutes = ?, indoor_concerns = ?, last_routine_json = ?, updated_at = ?
            WHERE id = 1
            """,
            (
                city,
                lifestyle,
                main_activity,
                transport,
                duration,
                indoor_concerns,
                json.dumps(routine_result),
                datetime.now(timezone.utc).isoformat(),
            ),
        )

    return jsonify(routine_result)


# ---------------------------------------------------------------------------
# Routes: Personalized Indoor Air Protection Engine
# ---------------------------------------------------------------------------
@app.route("/api/indoor-advice", methods=["POST"])
def api_indoor_advice():
    data = request.get_json(silent=True) or {}
    home_type = (data.get("home_type") or "apartment").strip().lower()
    cooking_method = (data.get("cooking_method") or "lpg").strip().lower()
    has_purifier = (data.get("has_purifier") or "no").strip().lower()
    ventilation_type = (data.get("ventilation_type") or "cross").strip().lower()
    concern = (data.get("indoor_concerns") or "").strip()
    is_demo = bool(data.get("is_demo"))
    current_aqi = _safe_int(data.get("current_aqi"))

    recommendations: list[dict[str, str]] = []

    # 1. Cooking & combustion source control
    if cooking_method in {"solid_fuel", "wood", "biomass", "kerosene"}:
        recommendations.append(
            {
                "title": "Prioritize Clean Cooking & Exhaust Extraction",
                "recommendation": "Solid-fuel or biomass cooking emits very high indoor PM2.5 and carbon monoxide. Transition toward LPG/electric induction where possible, always cook near an open vented chimney/exhaust, and keep children out of the immediate cooking zone.",
                "when": "Every cooking session, regardless of outdoor AQI.",
                "basis": "General Guidance",
            }
        )
    else:
        recommendations.append(
            {
                "title": "Run Exhaust Ventilation While Cooking",
                "recommendation": "Gas and high-heat oil cooking still generate ultrafine particles and NO2. Switch on your range hood or exhaust fan before lighting the stove, cover pots with lids, and keep kitchen doors slightly separated from bedrooms during heavy frying.",
                "when": "Before and for 10–15 minutes after cooking.",
                "basis": "General Guidance",
            }
        )

    # 2. Balanced ventilation (never recommend permanent window sealing without indoor context)
    if current_aqi is not None and current_aqi > 150:
        vent_advice = (
            f"Outdoor US AQI is currently {current_aqi}{' (Demo Sample)' if is_demo else ''}. Keep street-facing windows mostly closed to limit smog infiltration, "
            "but do NOT keep rooms sealed indefinitely while cooking or using gas—use brief targeted exhaust or open windows for 10–15 minutes if indoor smoke builds up or during any midday AQI dip."
        )
        vent_basis = "Demo Sample Data" if is_demo else "Air-Quality Data"
    elif current_aqi is not None and current_aqi <= 100:
        vent_advice = (
            f"Outdoor US AQI is {current_aqi}{' (Demo Sample)' if is_demo else ''}, which allows safe cross-ventilation. "
            "Open opposite windows for 15–30 minutes to flush out indoor cooking fumes, humidity, and CO2."
        )
        vent_basis = "Demo Sample Data" if is_demo else "Air-Quality Data"
    else:
        vent_advice = (
            "Balance outdoor smog protection with indoor air freshness: limit window opening during rush-hour traffic or visible haze, "
            "and schedule brief 15-minute cross-ventilation when outdoor air looks clearest or after heavy cooking."
        )
        vent_basis = "General Guidance"

    if ventilation_type == "limited":
        vent_advice += " Since your home has limited natural airflow, rely on kitchen/bathroom exhaust fans and interior door circulation during cleaner periods."

    recommendations.append(
        {
            "title": "Balanced Ventilation Strategy",
            "recommendation": vent_advice,
            "when": "Midday dips or immediately after indoor moisture/cooking buildup.",
            "basis": vent_basis,
        }
    )

    # 3. HEPA air purifier & placement
    if has_purifier == "yes":
        purifier_rec = (
            "Place your true HEPA purifier in the room where vulnerable family members spend the most continuous hours (usually the bedroom at night), "
            "keep it at least 30 cm away from walls/curtains, close exterior doors/windows while it runs, and replace pre-filters/HEPA cartridges on schedule. Avoid ionizer/ozone modes."
        )
    else:
        purifier_rec = (
            "Without a mechanical HEPA purifier, focus first on eliminating indoor smoke (no incense, candles, coils, or tobacco), "
            "use damp mopping daily, and seal visible window gaps along dusty roads. If considering a purifier later, choose a true HEPA unit (without ozone generators) sized to your bedroom's CADR."
        )

    recommendations.append(
        {
            "title": "Filtration & Purifier Placement",
            "recommendation": purifier_rec,
            "when": "Overnight in bedrooms and during AQI spikes above 100.",
            "basis": "General Guidance",
        }
    )

    # 4. Dust, home type & household specifics
    dust_rec = (
        "Replace dry brooms with damp microfiber dusting and wet mopping so settled PM10 dust is captured rather than kicked back into the air. "
        "Switch harsh aerosol sprays or strong scented cleaners to mild, fragrance-free liquid cleaners."
    )
    if home_type in {"roadside", "ground"}:
        dust_rec += " Because ground-floor or roadside homes receive heavier dust and exhaust infiltration, place damp door mats at entrances and leave outdoor shoes near the door."
    if concern:
        dust_rec += f" Specific focus for your note ('{concern}'): designate one cleanest interior room for resting when outdoor haze spikes."

    recommendations.append(
        {
            "title": "Dust & Chemical Exposure Control",
            "recommendation": dust_rec,
            "when": "Daily or every other day, especially in dry winter months.",
            "basis": "General Guidance",
        }
    )

    # Save indoor preferences in SQLite
    with get_db() as conn:
        conn.execute(
            """
            UPDATE preferences
            SET home_type = ?, cooking_method = ?, has_purifier = ?,
                ventilation_type = ?, indoor_concerns = ?, updated_at = ?
            WHERE id = 1
            """,
            (
                home_type,
                cooking_method,
                has_purifier,
                ventilation_type,
                concern,
                datetime.now(timezone.utc).isoformat(),
            ),
        )

    return jsonify(
        {
            "recommendations": recommendations,
            "evidence_note": (
                "Important: Houseplants alone cannot effectively clean indoor air of fine particles (PM2.5) or winter smog in a normal room. "
                "Source elimination, balanced ventilation, and true HEPA filtration are the primary effective controls."
            ),
        }
    )


# ---------------------------------------------------------------------------
# Routes: Green Choice Impact Calculator
# ---------------------------------------------------------------------------
@app.route("/api/impact/calculate", methods=["POST"])
def api_impact_calculate():
    data = request.get_json(silent=True) or {}
    comparison = (data.get("comparison") or "car_vs_bus").strip()
    valid_comparisons = {
        "car_vs_bus",
        "car_vs_metro",
        "car_vs_cycling",
        "car_vs_walking",
        "car_vs_two_wheeler",
        "single_vs_combined",
    }
    if comparison not in valid_comparisons:
        return jsonify({"error": "Invalid comparison option selected."}), 400

    try:
        distance_km = float(data.get("distance_km", 0))
        trips_per_week = int(data.get("trips_per_week", 0))
    except (TypeError, ValueError):
        return jsonify({"error": "Distance and trips per week must be valid numbers."}), 400

    if not (0.1 <= distance_km <= 5000):
        return jsonify({"error": "Distance must be between 0.1 km and 5,000 km."}), 400
    if not (1 <= trips_per_week <= 100):
        return jsonify({"error": "Trips per week must be between 1 and 100."}), 400

    raw_factors = data.get("emission_factors") or {}
    try:
        car_ef = float(raw_factors.get("car", DEFAULT_EMISSION_FACTORS["car"]))
        bus_ef = float(raw_factors.get("bus", DEFAULT_EMISSION_FACTORS["bus"]))
        metro_ef = float(raw_factors.get("metro", DEFAULT_EMISSION_FACTORS["metro"]))
        two_wheeler_ef = float(raw_factors.get("two_wheeler", DEFAULT_EMISSION_FACTORS["two_wheeler"]))
        cycling_ef = float(raw_factors.get("cycling", DEFAULT_EMISSION_FACTORS["cycling"]))
        walking_ef = float(raw_factors.get("walking", DEFAULT_EMISSION_FACTORS["walking"]))
        combined_pct = float(
            raw_factors.get("combined_reduction_pct", DEFAULT_EMISSION_FACTORS["combined_reduction_pct"])
        )
    except (TypeError, ValueError):
        return jsonify({"error": "All emission factors must be valid numbers."}), 400

    if any(x < 0 or x > 5 for x in (car_ef, bus_ef, metro_ef, two_wheeler_ef, cycling_ef, walking_ef)):
        return jsonify({"error": "Emission factors (kg CO2e/km) must be between 0 and 5."}), 400
    if not (1 <= combined_pct <= 90):
        return jsonify({"error": "Combined errand distance reduction must be between 1% and 90%."}), 400

    baseline_per_trip = distance_km * car_ef
    if comparison == "car_vs_bus":
        alt_label = "Public Bus"
        chosen_per_trip = distance_km * bus_ef
        explanation = (
            f"Compares a solo passenger car ({car_ef:.3f} kg CO2e/km) against a public bus "
            f"({bus_ef:.3f} kg CO2e/km) over {distance_km:.1f} km per trip."
        )
    elif comparison == "car_vs_metro":
        alt_label = "Metro / Urban Rail"
        chosen_per_trip = distance_km * metro_ef
        explanation = (
            f"Compares a solo passenger car ({car_ef:.3f} kg CO2e/km) against electric metro/rail "
            f"({metro_ef:.3f} kg CO2e/km) over {distance_km:.1f} km per trip."
        )
    elif comparison == "car_vs_two_wheeler":
        alt_label = "Two-Wheeler"
        chosen_per_trip = distance_km * two_wheeler_ef
        explanation = (
            f"Compares a passenger car ({car_ef:.3f} kg CO2e/km) against a two-wheeler "
            f"({two_wheeler_ef:.3f} kg CO2e/km) over {distance_km:.1f} km per trip."
        )
    elif comparison == "car_vs_cycling":
        alt_label = "Cycling"
        chosen_per_trip = distance_km * cycling_ef
        explanation = (
            f"Compares a passenger car ({car_ef:.3f} kg CO2e/km) against cycling "
            f"({cycling_ef:.3f} kg CO2e/km) over {distance_km:.1f} km per trip."
        )
    elif comparison == "car_vs_walking":
        alt_label = "Walking"
        chosen_per_trip = distance_km * walking_ef
        explanation = (
            f"Compares a passenger car ({car_ef:.3f} kg CO2e/km) against walking "
            f"({walking_ef:.3f} kg CO2e/km) over {distance_km:.1f} km per trip."
        )
    else:
        alt_label = "Combined Errands (Car)"
        chosen_per_trip = baseline_per_trip * (1.0 - combined_pct / 100.0)
        explanation = (
            f"Assumes combining errands cuts total driving distance by {combined_pct:.0f}% "
            f"at {car_ef:.3f} kg CO2e/km compared to making separate single-purpose car trips."
        )

    saved_per_trip = max(0.0, baseline_per_trip - chosen_per_trip)
    weekly_baseline = baseline_per_trip * trips_per_week
    weekly_chosen = chosen_per_trip * trips_per_week
    weekly_saved = saved_per_trip * trips_per_week
    monthly_saved = weekly_saved * 4.33
    reduction_pct = (weekly_saved / weekly_baseline * 100.0) if weekly_baseline > 0 else 0.0

    return jsonify(
        {
            "is_estimate": True,
            "comparison": comparison,
            "baseline_label": "Solo Car Trip",
            "alternative_label": alt_label,
            "distance_km": round(distance_km, 2),
            "trips_per_week": trips_per_week,
            "per_trip_baseline_kg": round(baseline_per_trip, 2),
            "per_trip_chosen_kg": round(chosen_per_trip, 2),
            "per_trip_saved_kg": round(saved_per_trip, 2),
            "weekly_saved_kg": round(weekly_saved, 2),
            "monthly_saved_kg": round(monthly_saved, 2),
            "weekly_baseline_kg": round(weekly_baseline, 2),
            "weekly_chosen_kg": round(weekly_chosen, 2),
            "reduction_pct": round(reduction_pct, 1),
            "assumptions": {
                "car_kg_per_km": car_ef,
                "bus_kg_per_km": bus_ef,
                "metro_kg_per_km": metro_ef,
                "two_wheeler_kg_per_km": two_wheeler_ef,
                "cycling_kg_per_km": cycling_ef,
                "walking_kg_per_km": walking_ef,
                "combined_reduction_pct": combined_pct,
                "weeks_per_month": 4.33,
                "explanation": explanation,
            },
            "aqi_disclaimer": (
                "Important estimate notice: These CO2e figures estimate long-term greenhouse gas savings from "
                "mobility choices using standard emission factors. Individual trips do NOT cause an immediate measurable drop in local real-time AQI."
            ),
        }
    )


# ---------------------------------------------------------------------------
# Routes: Ask VayuMithra AI Decision-Support Assistant
# ---------------------------------------------------------------------------
def _build_safety_system_prompt(context: dict[str, Any]) -> str:
    city = context.get("city") or "No location selected yet"
    is_demo = bool(context.get("is_demo"))
    aq = context.get("air_quality") or {}
    current = aq.get("current") or {}
    hourly = aq.get("hourly") or []
    trend = aq.get("trend_analysis") or {}
    prefs = context.get("preferences") or {}
    routine = context.get("routine") or {}
    indoor_concerns = context.get("indoor_concerns") or prefs.get("indoor_concerns") or "None specified"

    hourly_preview = [
        f"{h.get('label')}: US AQI {h.get('us_aqi')}"
        for h in hourly[:12]
        if h.get("us_aqi") is not None
    ]

    if is_demo:
        data_status = "DEMO SAMPLE DATA (SIMULATED — NOT REAL-TIME; explicitly label any numbers as Demo Sample Data)"
    elif current.get("us_aqi") is not None:
        data_status = "MODEL-BASED ESTIMATE & FORECAST (Open-Meteo / CAMS — not a direct ground-station sensor)"
    else:
        data_status = "NO AIR QUALITY DATA AVAILABLE — explicitly tell the user AQI data is unavailable and do NOT invent values"

    return f"""You are Ask VayuMithra, an environmental decision-support assistant ("Friend of the Air") helping families and communities make practical daily choices during winter smog and urban air pollution.

STRICT SAFETY & TRUST RULES (NON-NEGOTIABLE):
1. NEVER invent AQI values, pollutant readings, local monitoring station names, or weather conditions (temperature, wind, rain, humidity) not present in the context below.
2. NEVER diagnose diseases, interpret symptoms as a medical diagnosis, prescribe/adjust medications, or guarantee health outcomes.
3. For serious symptoms (chest pain, difficulty breathing, severe wheezing, dizziness, bluish lips/skin), immediately advise seeking urgent medical help.
4. Clearly distinguish data-based observations (from Open-Meteo/CAMS model estimates, hourly forecasts, or Demo Sample Data) from general precautionary advice.
5. State plainly when required location or AQI data is unavailable.
6. Do NOT claim houseplants alone can purify indoor air in a room.
7. Do NOT claim individual transport choices immediately lower local real-time AQI.
8. Never present Open-Meteo/CAMS gridded model estimates as direct local sensor measurements.

RESPONSE STRUCTURE (use clear, concise Markdown headings or bullet labels where appropriate):
1. **Current Situation**: Summarize what is known (and data status: live model estimate, demo data, or unavailable).
2. **Personalized Recommendation**: Clear action tailored to their city, lifestyle, commute, or indoor setup.
3. **Reason**: Why this fits the available data or environmental principles.
4. **Expected Benefit**: Practical exposure or emission reduction benefit.
5. **Practical Next Step**: One immediate step the user can take right now, plus a brief informational/medical disclaimer when health is discussed.

CONTEXT AVAILABLE:
- Selected City: {city}
- Data Status: {data_status}
- Data Source: {aq.get('data_source', 'Unavailable')}
- Source Timestamp: {aq.get('last_updated', 'Unavailable')}
- Current US AQI: {current.get('us_aqi', 'Unavailable')} ({(aq.get('classification') or {}).get('category', 'Unknown')})
- PM2.5: {current.get('pm2_5', 'Unavailable')} ug/m3 | PM10: {current.get('pm10', 'Unavailable')} ug/m3 | O3: {current.get('ozone', 'Unavailable')} ug/m3 | NO2: {current.get('nitrogen_dioxide', 'Unavailable')} ug/m3
- Hourly Trend Summary: {trend.get('summary', 'Unavailable')}
- Next 12h Forecast: {', '.join(hourly_preview) if hourly_preview else 'Unavailable'}
- User Lifestyle: {prefs.get('lifestyle', 'Not specified')}
- Main Activity: {prefs.get('main_activity', 'Not specified')}
- Preferred Transport: {prefs.get('transport', 'Not specified')}
- Planned Outdoor Duration: {prefs.get('duration_minutes', 'Not specified')} minutes
- Home Profile: type={prefs.get('home_type', 'unspecified')}, cooking={prefs.get('cooking_method', 'unspecified')}, purifier={prefs.get('has_purifier', 'unspecified')}
- Indoor Air Concerns: {indoor_concerns}
- Today's Plan Summary: {routine.get('outdoor_timing', 'Not generated yet')}
"""


def _build_offline_ai_reply(question: str, context: dict[str, Any], reason: str) -> str:
    q = question.lower()
    city = context.get("city") or "your area"
    is_demo = bool(context.get("is_demo"))
    aq = context.get("air_quality") or {}
    current = aq.get("current") or {}
    aqi = _safe_int(current.get("us_aqi"))
    pm25 = current.get("pm2_5")
    trend = aq.get("trend_analysis") or {}
    prefs = context.get("preferences") or {}

    severe_terms = ("chest pain", "can't breathe", "cannot breathe", "shortness of breath", "wheezing", "dizzy", "faint", "difficulty breathing")
    if any(term in q for term in severe_terms):
        return (
            "**1. Current Situation**\n"
            "You mentioned potential severe respiratory or cardiovascular symptoms.\n\n"
            "**2. Personalized Recommendation**\n"
            "Please **seek immediate professional medical help** or urgent care right now rather than relying on an air-quality app.\n\n"
            "**3. Practical Next Step**\n"
            "Move to a calm indoor space away from smoke or traffic exhaust while contacting medical care.\n\n"
            "*Informational notice: VayuMithra does not diagnose medical conditions or prescribe treatment.*"
        )

    if is_demo and aqi is not None:
        situation = (
            f"Based on **Demo Sample Data** for **{city}** (simulated, not real-time): US AQI is **{aqi}** "
            f"({(aq.get('classification') or {}).get('category', 'Unknown')})"
            + (f", PM2.5 **{pm25} µg/m³**." if pm25 is not None else ".")
        )
    elif aqi is not None:
        situation = (
            f"Based on **Open-Meteo/CAMS model estimates** for **{city}** (timestamp: {aq.get('last_updated', 'recent')}): "
            f"US AQI is **{aqi}** ({(aq.get('classification') or {}).get('category', 'Unknown')})"
            + (f", PM2.5 **{pm25} µg/m³**." if pm25 is not None else ".")
        )
    else:
        situation = (
            f"Air-quality data for **{city}** is currently unavailable, so the guidance below is general precautionary advice rather than live readings."
        )

    if "walk" in q or "run" in q or "exercise" in q or "jog" in q:
        if aqi is None:
            rec = "Keep outdoor walks brief, choose quieter streets away from traffic, and avoid early-morning winter haze."
            why = "Without current AQI readings, avoiding peak traffic and inversion hours lowers unmeasured exposure risk."
            benefit = "Reduces direct exhaust inhalation while keeping light movement safe."
        elif aqi <= 100:
            rec = f"A walk is generally reasonable at US AQI {aqi}. Prefer streets away from heavy diesel traffic."
            why = "Current model estimates fall in the Good-to-Moderate range, though localized roadside exhaust can still spike."
            benefit = "Supports healthy movement with lower particulate exposure."
        elif aqi <= 150:
            rec = f"Shorten outdoor walks and time them around {trend.get('best_window', {}).get('start_label', 'midday')} if hourly levels dip."
            why = f"At US AQI {aqi}, sensitive groups (children, seniors, people with asthma) can experience irritation."
            benefit = "Cuts total particulate dose during sensitive conditions."
        else:
            rec = f"Skip outdoor walks and exercise today (US AQI {aqi}) and switch to indoor stretching or home routines."
            why = "High-effort breathing outdoors during unhealthy AQI pulls fine PM2.5 deeper into the lungs."
            benefit = "Prevents airway irritation and unnecessary particulate strain."
        next_step = "Check the Today hourly chart before stepping out and carry a fitted N95/FFP2 mask if air feels hazy."
    elif "cycle" in q or "bike" in q or "commute" in q or "college" in q or "school" in q or "travel" in q:
        if aqi is not None and aqi > 150:
            rec = f"Choose enclosed public transit (metro/bus) over open-air cycling or walking today (US AQI {aqi}). If cycling is unavoidable, wear a snug N95/FFP2 mask and keep pace gentle."
            why = "Cycling raises respiratory intake directly alongside traffic corridors during unhealthy pollution."
            benefit = "Lowers fine-particle inhalation while still avoiding solo car emissions."
        else:
            rec = "Prefer public transit, carpooling, or cycling on low-traffic side routes, and time travel outside rush-hour peaks where possible."
            why = "Side streets reduce direct vehicle exhaust while public/active travel avoids solo tailpipe emissions."
            benefit = "Combines lower personal exposure with lower per-trip CO2e."
        next_step = "Use the My Impact calculator to compare CO2e avoided between your commute options."
    elif "indoor" in q or "family" in q or "home" in q or "house" in q or "plant" in q:
        rec = "Control indoor sources first: run kitchen exhaust while cooking, avoid burning incense/candles/coils, damp-dust floors, and run true HEPA filtration in bedrooms."
        why = "Indoor smoke can quickly exceed outdoor PM2.5; houseplants alone cannot effectively purify room air."
        benefit = "Creates a measurably cleaner indoor breathing space for children and older adults."
        next_step = "Open the Indoor Air tab and complete your 4-step household profile for tailored ventilation timing."
    elif "neighborhood" in q or "community" in q or "smog" in q:
        rec = "Avoid burning dry leaves or household waste, bundle car errands, share public transit, and coordinate smoke-free practices with neighbors."
        why = "Local open burning and cold-start vehicle trips contribute directly to neighborhood PM2.5 spikes during winter inversions."
        benefit = "Reduces localized smoke peaks around homes and schools while lowering community emissions."
        next_step = "Log any smoke-prevention or shared-transit step in My Impact to track weekly consistency."
    else:
        rec = "Align unavoidable outdoor trips with any lower-pollution midday window, wear an N95/FFP2 mask when AQI > 150, and protect indoor air with source control."
        why = f"Tailored for your profile ({prefs.get('lifestyle', 'household')}, {prefs.get('main_activity', 'daily routine')})."
        benefit = "Reduces cumulative exposure throughout winter smog episodes."
        next_step = "Review 'Your Plan for Today' on the Today tab and mark completed steps."

    return (
        f"**1. Current Situation**\n{situation}\n\n"
        f"**2. Personalized Recommendation**\n{rec}\n\n"
        f"**3. Reason**\n{why}\n\n"
        f"**4. Expected Benefit**\n{benefit}\n\n"
        f"**5. Practical Next Step**\n{next_step}\n\n"
        f"*Guidance mode: {reason}. VayuMithra is an informational companion and not a substitute for professional medical advice.*"
    )


@app.route("/api/chat", methods=["POST"])
def api_chat():
    data = request.get_json(silent=True) or {}
    user_message = (data.get("message") or "").strip()
    history = data.get("history") or []
    context = data.get("context") or {}

    if not user_message:
        return jsonify({"error": "Please enter a question for Ask VayuMithra."}), 400
    if len(user_message) > 2000:
        return jsonify({"error": "Message is too long (maximum 2,000 characters)."}), 400

    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
    gemini_model = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash").strip() or "gemini-2.5-flash"

    if not gemini_key:
        reply = _build_offline_ai_reply(
            user_message,
            context,
            "Demo/Offline Safety Fallback — add GEMINI_API_KEY in .env for live Gemini responses",
        )
        return jsonify(
            {
                "reply": reply,
                "mode": "demo_fallback",
                "model": "Rule-Grounded Safety Fallback",
                "is_demo_ai": True,
            }
        )

    system_prompt = _build_safety_system_prompt(context)

    transcript_lines = []
    for turn in history[-6:]:
        role = "User" if turn.get("role") == "user" else "Assistant"
        text = (turn.get("content") or "").strip()
        if text:
            transcript_lines.append(f"{role}: {text}")
    transcript_lines.append(f"User: {user_message}")
    full_prompt = "\n\n".join(transcript_lines)

    try:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=gemini_key)
        response = client.models.generate_content(
            model=gemini_model,
            contents=full_prompt,
            config=types.GenerateContentConfig(
                system_instruction=system_prompt,
                temperature=0.35,
                max_output_tokens=750,
            ),
        )
        reply_text = (getattr(response, "text", None) or "").strip()
        if not reply_text:
            raise ValueError("Empty response from Gemini API.")

        return jsonify(
            {
                "reply": reply_text,
                "mode": "gemini_live",
                "model": gemini_model,
                "is_demo_ai": False,
            }
        )
    except Exception as exc:
        reply = _build_offline_ai_reply(
            user_message,
            context,
            f"Offline Safety Fallback — Gemini API unavailable ({exc.__class__.__name__})",
        )
        return jsonify(
            {
                "reply": reply,
                "mode": "demo_fallback",
                "model": "Rule-Grounded Safety Fallback",
                "is_demo_ai": True,
                "warning": "Gemini API call failed; switched to safe offline guidance.",
            }
        )


# ---------------------------------------------------------------------------
# Routes: Impact Tracker & Community Projection (SQLite)
# ---------------------------------------------------------------------------
def _compute_tracker_summary(conn: sqlite3.Connection) -> dict[str, Any]:
    rows = conn.execute(
        "SELECT id, action_type, action_label, notes, co2_saved_kg, created_at FROM impact_actions ORDER BY id DESC"
    ).fetchall()
    actions = [dict(r) for r in rows]

    now_utc = datetime.now(timezone.utc)
    week_cutoff = now_utc - timedelta(days=7)
    month_cutoff = now_utc - timedelta(days=30)

    weekly_actions = []
    monthly_actions = []
    breakdown: dict[str, int] = {k: 0 for k in ACTION_CATALOG}
    total_co2 = 0.0
    weekly_co2 = 0.0
    monthly_co2 = 0.0

    # Last 7 calendar days consistency series
    day_buckets: dict[str, int] = {}
    for offset in range(6, -1, -1):
        d_key = (now_utc - timedelta(days=offset)).strftime("%Y-%m-%d")
        day_buckets[d_key] = 0

    active_days_week: set[str] = set()
    active_days_month: set[str] = set()

    for act in actions:
        co2 = float(act.get("co2_saved_kg") or 0.0)
        total_co2 += co2
        try:
            created_dt = datetime.fromisoformat(act["created_at"])
            if created_dt.tzinfo is None:
                created_dt = created_dt.replace(tzinfo=timezone.utc)
        except ValueError:
            created_dt = now_utc

        d_str = created_dt.strftime("%Y-%m-%d")
        if created_dt >= month_cutoff:
            monthly_actions.append(act)
            monthly_co2 += co2
            active_days_month.add(d_str)
        if created_dt >= week_cutoff:
            weekly_actions.append(act)
            weekly_co2 += co2
            active_days_week.add(d_str)
            atype = act.get("action_type")
            if atype in breakdown:
                breakdown[atype] += 1
            if d_str in day_buckets:
                day_buckets[d_str] += 1

    weekly_goal = 7
    monthly_goal = 25
    weekly_progress_pct = min(100, round((len(weekly_actions) / weekly_goal) * 100))
    monthly_progress_pct = min(100, round((len(monthly_actions) / monthly_goal) * 100))

    daily_series = [
        {
            "date": k,
            "label": datetime.strptime(k, "%Y-%m-%d").strftime("%a"),
            "count": v,
        }
        for k, v in day_buckets.items()
    ]

    # Genuine local user totals + strictly labeled illustrative projection if scaled
    return {
        "actions": actions[:50],
        "stats": {
            "weekly_count": len(weekly_actions),
            "monthly_count": len(monthly_actions),
            "total_count": len(actions),
            "weekly_goal": weekly_goal,
            "monthly_goal": monthly_goal,
            "weekly_progress_pct": weekly_progress_pct,
            "monthly_progress_pct": monthly_progress_pct,
            "weekly_co2_kg": round(weekly_co2, 2),
            "monthly_co2_kg": round(monthly_co2, 2),
            "total_co2_kg": round(total_co2, 2),
            "active_days_week": len(active_days_week),
            "active_days_month": len(active_days_month),
            "weekly_breakdown": breakdown,
            "daily_series": daily_series,
        },
        "community_note": (
            "Personal statistics above are calculated strictly from actions recorded in your local SQLite database. "
            "Community scenarios in the UI are illustrative mathematical projections only—they do not represent measured citywide participation or sensor-verified AQI drops."
        ),
    }


@app.route("/api/tracker", methods=["GET"])
def api_tracker_get():
    with get_db() as conn:
        return jsonify(_compute_tracker_summary(conn))


@app.route("/api/tracker", methods=["POST"])
def api_tracker_add():
    data = request.get_json(silent=True) or {}
    action_type = (data.get("action_type") or "").strip()
    notes = (data.get("notes") or "").strip()[:240]

    if action_type not in ACTION_CATALOG:
        return jsonify({"error": "Please select a valid clean-air action type."}), 400

    catalog_entry = ACTION_CATALOG[action_type]
    co2_saved = catalog_entry["default_co2_kg"]
    if data.get("co2_saved_kg") is not None:
        try:
            co2_saved = float(data["co2_saved_kg"])
            if not (0 <= co2_saved <= 500):
                return jsonify({"error": "CO2 saved must be between 0 and 500 kg."}), 400
        except (TypeError, ValueError):
            return jsonify({"error": "Invalid CO2 value provided."}), 400

    now_iso = datetime.now(timezone.utc).isoformat()
    with get_db() as conn:
        conn.execute(
            """
            INSERT INTO impact_actions (action_type, action_label, notes, co2_saved_kg, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (action_type, catalog_entry["label"], notes, round(co2_saved, 2), now_iso),
        )
        summary = _compute_tracker_summary(conn)

    return jsonify(summary), 201


@app.route("/api/tracker/<int:action_id>", methods=["DELETE"])
def api_tracker_delete(action_id: int):
    with get_db() as conn:
        cur = conn.execute("DELETE FROM impact_actions WHERE id = ?", (action_id,))
        if cur.rowcount == 0:
            return jsonify({"error": "Action entry not found."}), 404
        summary = _compute_tracker_summary(conn)
    return jsonify(summary)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    debug = os.environ.get("FLASK_DEBUG", "false").lower() == "true"
    print(f"Starting VayuMithra on http://127.0.0.1:{port} (debug={debug})")
    app.run(host="127.0.0.1", port=port, debug=debug)
