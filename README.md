# NutriCare — Child-Friendly Food, Growth & Nutrition Learning Platform

NutriCare is a beginner-friendly Flask + SQLite educational web application designed for an Anganwadi and caregiver learning context. It combines basic fictional/demo child record & growth-trend visualization tools with an interactive Food Explorer, a 7-day Weekly Meal Planner, Healthy Recipes, a Seasonal Food Calendar, Food Safety & Hydration learning modules, interactive games (Build-a-Plate, Food Quiz, Food Match), printable classroom sheets, and **NutriPal** (a safely bounded Gemini AI food companion).

> **Educational & Safety Notice:** NutriCare is an educational learning tool and student prototype. It does **not** diagnose illnesses, clinically interpret growth measurements, or prescribe medical diets. Use fictional sample data during testing and demos. For any child-specific health concern, allergy, choking risk, or feeding difficulty, consult a qualified healthcare professional or local health worker.

---

## Implemented Features

1. **Welcome Home Page (`/`) & Adult Overview Dashboard (`/dashboard`)**
   - Friendly **Pip the Pea** mascot, quick learning CTAs, daily rotating reviewed food fact, food-group overview strip, and privacy-safe dashboard counts with dynamic week alignment (never exposes child names or measurements on the public dashboard).
2. **Child Registration, Searchable Directory & Profile Details (`/children`, `/registered_children`, `/children/<id>`, `/children/<id>/edit`)**
   - Preserves existing SQLite `children` records, adds edit/detail views, search by child or guardian name (with literal wildcard escaping), input validation with form value retention and inline error messages, rapid double-submit protection, and confirmation-protected deletion.
3. **Growth Tracking & Visual Graphs (`/growth_tracking`)**
   - Stores dated height (`20–200 cm`) and weight (`0.5–100 kg`) entries in SQLite, auto-selects the primary child with records for charting, renders calendar-date-proportioned SVG trend charts alongside collapsible accessible measurement tables (`<details>`), and preserves the active child filter on entry deletion.
4. **7-Day Weekly Meal Planner (`/meal_planner`, `/meal-planner`)**
   - Filter by week and age group (`6–12 months`, `1–3 years`, `3–6 years`), view ingredients, colour-coded + labelled food-group tags, `Sample Educational Entry` vs `Verified Centre Entry` badges, historical-week notice, and clean print layout.
5. **Food Explorer (`/food-guide`, `/food-guide/<id>`) & Local Food Alternatives (`/local-alternatives`)**
   - Search and filter 15+ reviewed staple and local foods by food group, explore plain-language nutrition notes, and search/filter local kitchen alternatives with an explicit non-equivalence and allergy notice.
6. **Healthy Recipe Collection (`/recipes`, `/recipes/<id>`)**
   - Reviewed child-friendly recipes searchable/filterable by keyword and age group, with ingredients, numbered steps, adult-supervision & safe-texture reminders, and one-click printable recipe cards.
7. **Seasonal Food Calendar (`/seasonal-foods`)**
   - Search and filter fruits, vegetables, and greens by `Season` (`Summer`, `Monsoon`, `Winter`, `All-Year`), `Category`, and keyword with preparation tips and local availability caveats.
8. **Food Safety, Hydration & Nutrition Awareness (`/food-safety`, `/hydration`, `/nutrition_awareness`)**
   - Illustrated learning cards, interactive 5-step handwashing checklist, and an interactive 6-cup classroom water visual tracker with clear medical boundaries.
9. **Interactive Learning Games (`/learning`, `/learning/build-a-plate`, `/learning/quiz`, `/learning/match`)**
   - **Build-a-Plate** (all 6 food groups aligned with the Meal Planner; drag-and-drop + tap-to-place + keyboard + individual chip removal), **Food & Safety Quiz** (topic filters synchronized with Play Again reset, shuffled options, instant explanations), and **Food Match Game** (DB-driven cards, drag/tap/keyboard matching, DOM-safe text rendering).
10. **Printable Educational Materials (`/printables`, `/printables/food-groups`, `/printables/food-safety`)**
    - Clean `@media print` stylesheets hiding menus, action buttons (`.button`, `.button-secondary`, `.button-cream`, `.button-danger`), and floating chat for neat handouts.
11. **Protected Maintainer Content Manager (`/admin`, `/admin/login`)**
    - Passcode-protected area (`ADMIN_PASSCODE` in `.env`) with brute-force failure throttling + cooldown, session & CSRF rotation on login, multi-filter meal pagination (`20` rows/page), and full Add/Edit/Delete workflows for meals, foods + alternatives, recipes, seasonal items, daily facts, and quiz questions.
12. **Growth Support, Safe Food Suggestions & Referral System (`/growth-support`, `/growth-support/child/<id>`, `/growth-support/safe-foods`, `/growth-support/age-guidance`)**
    - **WHO Under-Five Screening (`0–60 months`):** Computes separate Weight-for-Age (`WAZ`), Length/Height-for-Age (`LAZ/HAZ`), and Weight-for-Length/Height (`WHZ/WLZ`) z-scores using official WHO 2006 LMS tables verified by SHA-256 (`data/who_standards/`), applies `0.7 cm` recumbent/standing adjustments, excludes weight indices when bilateral pitting oedema is present, restricts MUAC cut-offs (`11.5 / 12.5 cm`) strictly to `6–59 months`, never applies under-five standards to `60+` month children, checks longitudinal trajectory, and refuses to fabricate z-scores if reference files are unavailable.
    - **6 Neutral Screening Statuses & Longitudinal Charts:** Plots weight, height/length, and eligible WHO Z-score trajectories with collapsible accessible measurement tables (`<details>`).
    - **Deterministic Age-Banded Safe Food Filter & Handout:** Covers `0–5 months` (exclusive breastfeeding — hides all complementary foods/recipes/snacks), `6–8m`, `9–11m`, `12–23m`, `24–59m`, and `60+m` general family foods across 16 Indian reviewed/draft food entries, strict exclusion of `honey < 12m`, choking hazards, sugary drinks/tonics, caregiver-reported allergens, and vegetarian/eggetarian restrictions; distinguishes `Unknown` allergy status from `No known allergies`; routes swallowing/medical red flags directly to health-worker review; provides a clean print-friendly Caregiver Handout (`/growth-support/child/<id>/handout`).
    - **Developmental Play, Health Worker Review, Referrals & Follow-Up:** Age-appropriate play ideas, review sign-off audit log (`growth_reviews`), Indian MoHFW/ICDS referral rules (`referrals`), and follow-up tracking dashboard counts.
13. **NutriPal AI Food Assistant (`/nutripal`, `/ask-nutripal`)**
    - Floating drawer on food/learning pages (automatically suppressed below `1220px` so top nav and mobile bar never overlap content) + dedicated full-page chat powered by the official `google-genai` SDK (`gemini-3.5-flash-lite` with automatic model fallback and `15000 ms` default timeout). Includes live `0 / 500` character counter, loading disable states, server-side IP rate limiting, strict medical/allergy/choking/growth-normality/dosage/prompt-injection guardrails, non-PII local retrieval across `food_items`, `recipes`, `seasonal_foods`, `daily_facts`, `meal_plan_days`, `food_catalog`, and `food_safety_rules`, and direct links to the Growth Support & Referral workflow for child growth concerns.

---

## Project Folder Structure

```text
NutriCare_Project/
  app.py                  # Flask app factory create_app(), ProxyFix, CSRF, /healthz, security headers, 403/404/405/500
  config.py               # Env loading, Vercel/Postgres URL normalization, CSPRNG dev secret, validation bounds
  db.py                   # Dual SQLite/PostgreSQL (psycopg) wrapper, ?->%s translator, retry logic, schema + indexes
  setup_db.py             # Idempotent seed runner loading data/*.json cleanly (with fast Vercel cold-start check)
  nutripal.py             # Safety classification, non-PII SQL context retrieval, IP rate limiting, Gemini SDK call
  vercel.json             # Vercel Flask function limits, bundle exclusions, static CDN cache & security headers
  .python-version         # Pins Python 3.12 runtime on Vercel
  .vercelignore           # Excludes tests, local SQLite DBs, backups, and dev artifacts from Vercel deploys
  requirements.txt        # Flask, google-genai, psycopg[binary], python-dotenv, waitress
  .env.example            # Environment variable template (no real secrets)
  CHANGELOG_NOTES.md      # Technical upgrade log and migration summary
  data/                   # Structured reviewed seed data JSON files & SHA-256 verified WHO 2006 LMS tables
  routes/                 # Modular Flask Blueprints (main, children, food, learning, growth_support, admin, helpers)
  services/               # Pure domain services: who_standards, growth_screening_service, food_suggestion_service, referral_service
  scripts/
    sync_public_static.py # Copies static/ -> public/static/ so Vercel CDN serves /static/* natively
    migrate_sqlite_to_postgres.py # Safe, transactional SQLite -> PostgreSQL migration + FK & count verifier
  nutricare.db            # Local SQLite database (preserved backup & local fallback)
  backup_original/        # Original prototype snapshot before rebuild
  backups/                # Pre-upgrade & pre-migration SQLite archives
  static/                 # Source CSS, JS, self-hosted fonts, and SVG icons
  public/static/          # Mirrored static assets promoted directly to Vercel CDN
  templates/              # Shared base, Pip mascot macro, food icon macro, error pages (403/404/405/500), and page templates
  tests/                  # Automated unittest suites (test_app.py, test_growth_support.py, test_deployment_postgres.py)
```

---

## Run on Windows Using VS Code

1. Open **VS Code**, then choose **File → Open Folder...** and select the `NutriCare_Project` folder.
2. Open a terminal inside VS Code (**Terminal → New Terminal**).
3. Create and activate a Python virtual environment (or use the included `.venv` if already present):
   ```powershell
   py -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```
   *(If PowerShell blocks script activation, open a **Command Prompt** terminal profile and run `.venv\Scripts\activate.bat`, or run commands directly with `.\.venv\Scripts\python.exe`.)*
4. Install project dependencies:
   ```powershell
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```
5. Create your local `.env` file by copying `.env.example` to `.env`, then set a strong `SECRET_KEY` and (optionally) `GEMINI_API_KEY` and `ADMIN_PASSCODE`.
   *(If `SECRET_KEY` is omitted during local desktop usage, `config.py` generates a 32-byte CSPRNG key in `.nutricare_secret` instead of using a static default; outside local dev or when `NUTRICARE_REQUIRE_SECRET=1`, an explicit `SECRET_KEY` env variable is required.)*
6. Verify or initialize the SQLite database (safe to re-run; preserves existing child, growth, and edited records):
   ```powershell
   .\.venv\Scripts\python.exe setup_db.py
   ```
7. Start NutriCare:
   - **Recommended local WSGI server (production-style with Waitress):**
     ```powershell
     .\.venv\Scripts\python.exe -m waitress --host=127.0.0.1 --port=5000 app:app
     ```
   - **Or Flask's built-in development runner (`FLASK_DEBUG=0` by default):**
     ```powershell
     .\.venv\Scripts\python.exe app.py
     ```
8. Open `http://127.0.0.1:5000` in your browser.

---

## Configuring Gemini AI (NutriPal) & Maintainer Admin

1. Obtain a Gemini API key from Google AI Studio in accordance with your account and institution guidelines.
2. Open your local `.env` file (never commit `.env` or `.nutricare_secret` to Git) and configure:
   ```env
   SECRET_KEY=replace-with-a-random-32-plus-character-secret-string
   FLASK_DEBUG=0
   SESSION_COOKIE_SECURE=0
   GEMINI_API_KEY=your-gemini-api-key-here
   GEMINI_MODEL=gemini-3.5-flash-lite
   GEMINI_TIMEOUT_MS=15000
   ADMIN_PASSCODE=your-chosen-maintainer-passcode
   ```
3. Restart the app.
   - **If `GEMINI_API_KEY` is left blank:** NutriPal still opens and answers using a transparent **Local Reviewed Reference** fallback from SQLite, while medical/allergy/choking/growth-normality/dosage queries trigger fixed safety referral responses.
   - **If `ADMIN_PASSCODE` is left blank:** `/admin` remains locked for security until configured.

---

## Deploying to Vercel with Persistent PostgreSQL (Neon)

NutriCare uses **SQLite** automatically for local desktop development when `DATABASE_URL` is unset, and switches automatically to **PostgreSQL** (`psycopg`) when `DATABASE_URL` / `DATABASE_URL_POOLED` is configured on Vercel.

1. **Sync CDN static files** whenever `static/` assets are edited:
   ```powershell
   .\.venv\Scripts\python.exe scripts\sync_public_static.py
   ```
2. **Create Neon Serverless Postgres** in Vercel Dashboard → **Storage / Marketplace Integrations → Neon**, and attach it to your Vercel project for **Preview** and **Production** (provides `DATABASE_URL` / `DATABASE_URL_UNPOOLED`).
3. **Configure Project Environment Variables** in Vercel Dashboard (Settings → Environment Variables):
   - `SECRET_KEY`: 32+ random character string (`python -c "import secrets; print(secrets.token_urlsafe(32))"`)
   - `DATABASE_URL` (or `DATABASE_URL_POOLED`) & `DATABASE_URL_UNPOOLED`: attached automatically by Neon integration
   - `ADMIN_PASSCODE`: passcode to unlock `/admin`
   - `GEMINI_API_KEY`: optional Gemini key for live NutriPal answers
4. **Migrate existing SQLite data to PostgreSQL** before publishing (keep real secrets in local `.env`, never commit `.env`):
   ```powershell
   # Optional read-only preflight check first:
   .\.venv\Scripts\python.exe scripts\migrate_sqlite_to_postgres.py --dry-run

   # Live transactional migration (backs up nutricare.db, transfers all rows preserving IDs, checks counts & FKs):
   .\.venv\Scripts\python.exe scripts\migrate_sqlite_to_postgres.py
   ```
5. **Backups, Logs & Future Updates:**
   - **Database backups:** Use Neon branching / automated snapshots in your Neon Dashboard, plus `backups/` for pre-migration SQLite snapshots.
   - **Viewing logs:** Open Vercel Dashboard → Project → **Deployments → Logs** (Runtime Logs & Build Logs), or verify DB connectivity via `/healthz`.
   - **GitHub auto-deployments:** Connect a GitHub repository in Vercel Project **Settings → Git**; pushing commits to feature branches deploys **Preview** URLs automatically, and merging/pushing to `main` deploys **Production**.

---

## Running Automated Tests

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Tests run against an isolated temporary copy of `nutricare.db` so saved child and content records are never modified.

---

## Content Sources & Review Notes

Educational descriptions, meal ideas, food groups, seasonal notes, and safety guidelines were adapted as sample educational content referencing:
- **ICMR–NIN** *Dietary Guidelines for Indians* (food groups, millets, pulses, seasonal produce)
- **FSSAI** *Eat Right India* educational resources
- **WHO** *Infant and Young Child Feeding (IYCF)* & *Five Keys to Safer Food*
- **ICDS / Anganwadi** educational menu concepts

All sample weekly menu entries carry the `Sample Educational Entry` tag until confirmed and marked verified by a local project maintainer.

## Known Limitations & Operational Notes

- **Live Gemini AI Verification:** Live Gemini API calls require setting a real `GEMINI_API_KEY` in `.env` plus internet access; automated and QA checks verify the Gemini SDK call path via a mock client, timeout handling, safety guardrails, and offline local fallback, while live external Gemini network calls are **not exercised** without a key.
- **Maintainer Admin Passcode:** Requires `ADMIN_PASSCODE` in `.env` to unlock `/admin`.
- **Single-Process / Proxy Rate Limiting Note:** NutriPal request rate limiting (`check_rate_limit`) and admin login cooldown (`_ADMIN_ATTEMPTS`) use thread-safe in-memory sliding windows (`request.remote_addr`). When running locally or on a single-process Waitress instance they protect across sessions/clients cleanly; behind multi-worker deployments or reverse proxies (`nginx`, cloud load balancers), configure shared storage (e.g., Redis) and proxy-header handling (`ProxyFix`).
- **Single-User Local SQLite Scope:** Intended for educational classroom and prototype demonstrations; not an official Poshan Tracker or multi-clinic health record system.
- **Clinical Release Gate (Items Requiring Professional Sign-Off Before Public/Field Use):** NutriCare has been verified mathematically against official WHO 2006 worked examples in software tests, **not** clinically certified. Before any field or Anganwadi deployment, a qualified Indian paediatrician and Anganwadi/ICDS supervisor must review and sign off on: `data/food_catalog_seed.json`, `data/food_safety_rules_seed.json`, age/texture rules, allergy copy, verified local referral thresholds (`VERIFIED_NATIONAL_REFERRAL_RULES`), and caregiver handouts.
