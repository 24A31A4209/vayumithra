# VayuMithra — Your Intelligent Clean-Air Companion

**Better air. Better choices. Better lives.**

**VayuMithra** ("Friend of the Air") is a Personal and Community Air Quality Intelligence Platform built with **Python Flask** and **vanilla HTML, CSS, and JavaScript** for **PromptWars: Virtual, Challenge 06 — Urban Air Quality Assistant**.

It transforms Open-Meteo / CAMS atmospheric air-quality estimates and hourly forecasts into personalized daily decisions, balanced indoor family protection, transparent CO₂e impact comparisons, habit tracking, and safety-grounded Gemini AI decision support.

---

## Core Capabilities

1. **Today — Personal Air Quality Intelligence**
   - **Explicit Location Management**: Search any city via Open-Meteo Geocoding, optionally share browser GPS location (reverse-geocoded), or explore clearly labeled Demo scenarios. VayuMithra never assumes a default city silently.
   - **Transparent Air-Quality Briefing**: Displays US AQI, PM2.5, PM10, O₃, and NO₂, plus an expandable analytics view with CO, SO₂, European AQI, and an **Indicative CPCB NAQI Sub-Index** computed using official CPCB breakpoints.
   - **Data Attribution & Freshness**: Clearly identifies Open-Meteo / Copernicus Atmosphere Monitoring Service (CAMS) data as model-based estimates and forecasts (not direct ground sensor measurements), displays the returned source timestamp, and flags stale timestamps.
   - **Hourly Trend Intelligence & Your Plan for Today**: Analyzes 24-hour forecasts (`US AQI` or `PM2.5`) to surface peak hours, relatively lower-pollution dips (only when data supports one), and **4 personalized daily action cards** explaining *what* to do, *why*, *when*, *expected benefit*, and *data basis*—with completion checkboxes linked to your Impact log.

2. **Indoor Air — Family Protection**
   - Personalized home air assessment (home type, cooking fuel/method, HEPA purifier availability, ventilation conditions, and household concerns).
   - Balanced indoor guidance that weighs outdoor AQI against indoor combustion/cooking smoke—never recommending perpetual window sealing without ventilation awareness, and clearly noting that **houseplants alone cannot effectively purify room air**.

3. **My Impact — Personal & Community Environmental Impact**
   - **Sustainable Transport Calculator**: Compares Solo Private Car against Public Bus, Metro/Urban Rail, Two-Wheeler, Cycling, Walking, or Combined Errands with editable emission factors (`kg CO₂e/km`). Clearly labeled as estimates that do **not** create immediate drops in local real-time AQI.
   - **Personal Action Tracker**: SQLite-backed habit logging with 7-day consistency visualization, weekly/30-day progress, and category breakdown.
   - **Community Impact Projection**: Displays your genuine local database records alongside a clearly labeled **Illustrative Community Projection** simulator (never fabricated participation or unverified citywide AQI claims).

4. **Ask AI — Ask VayuMithra**
   - Gemini-powered decision-support assistant grounded in your selected city, current estimates, hourly trend, indoor setup, and daily plan.
   - Enforces strict safety rules: never invents AQI values, stations, or forecasts; never diagnoses or prescribes; urges immediate medical attention for severe symptoms; preserves `GEMINI_API_KEY` strictly on the Flask backend with seamless offline safety fallback.

---

## Windows PowerShell Setup

```powershell
cd C:\Users\ASUS\OneDrive\Desktop\BreatheWise-AI
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
notepad .env
python app.py
```

Open `http://127.0.0.1:5000` in your browser.

---

## API Routes

- `GET /` — Serves the VayuMithra web application
- `GET /api/status` — App status, Gemini configuration check, saved preferences, and catalogs
- `POST /api/preferences` — Saves onboarding, location, indoor setup, and daily plan completions in SQLite
- `GET /api/geocode` & `GET /api/reverse-geocode` — City search (Open-Meteo) and optional GPS reverse-geocoding
- `GET /api/air-quality` — Open-Meteo / CAMS model estimates, hourly forecast, trend intelligence, and indicative CPCB estimate (or clearly labeled Demo Mode)
- `POST /api/routine` — Hybrid deterministic/context recommendation engine for **Your Plan for Today**
- `POST /api/indoor-advice` — Personalized home indoor air protection generator
- `POST /api/impact/calculate` — Editable transport CO₂e savings estimator
- `POST /api/chat` — **Ask VayuMithra** Gemini assistant + safety-grounded offline fallback
- `GET / POST /api/tracker` & `DELETE /api/tracker/<id>` — Local SQLite action history and consistency stats

---

## Medical & Data Transparency Notice

VayuMithra is an informational environmental decision-support tool and is **not a substitute for professional medical advice, diagnosis, or treatment**. Seek urgent medical care if anyone experiences chest pain, shortness of breath, or severe wheezing.
