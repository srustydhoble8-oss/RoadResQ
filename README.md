# RoadResQ

RoadResQ is a full-stack emergency coordination prototype built with Flask, SQLite, vanilla JavaScript, Leaflet, and Chart.js.

## Run locally

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
alembic upgrade head
python -m backend.create_admin
python backend/app.py
```

Open `http://127.0.0.1:5000`.
The Flask process serves both the frontend and API on the same origin. Do not
open `frontend/index.html` directly or use a separate static-file server; the
frontend API client targets the origin serving the app, and same-origin cookies
do not require CORS configuration.

The administrator command prompts for an email, display name, and a password
of at least 12 characters using at least three character classes. No default
administrator or password is created. After signing in, administrators can
provision accounts with role selection in **Settings**. There is no public
registration endpoint.

The application requires a sign-in. In production, set `ROADRESQ_ENV=production`,
provide a long random `FLASK_SECRET_KEY`, set `SESSION_COOKIE_SECURE=1`, and run
`alembic upgrade head` as a deployment step before starting the server. Local
development auto-applies pending migrations unless `ROADRESQ_AUTO_MIGRATE=0`.
Authenticated write requests require the session's `X-CSRF-Token`.
The development rate-limit store is process-local. Configure a shared Redis
`RATELIMIT_STORAGE_URI` before production; production startup rejects the
process-local memory store.

The Alembic migration targets `backend/roadresq.db` by default. Set
`ROADRESQ_DATABASE_URL` when running Alembic to target another SQLAlchemy
database URL. The current request handlers still use the SQLite adapter; setting
a PostgreSQL URL does not yet move live API traffic to PostgreSQL.

## Database backup and restore

Back up the SQLite file before applying a migration:

```powershell
Copy-Item backend\roadresq.db backend\roadresq.db.bak
```

To restore that backup, stop the Flask process first, then replace the database:

```powershell
Copy-Item -Force backend\roadresq.db.bak backend\roadresq.db
```

The initial migration adds normalized identity, session, organization,
verification, location-history, and audit tables without deleting existing
incident rows. It creates the current SQLite tables too when run against a
fresh database.

## Authentication and API

- Session sign-in: `POST /api/v1/auth/login`; sign-out: `POST /api/v1/auth/logout`.
- Session and CSRF helpers: `GET /api/v1/auth/session` and `GET /api/v1/auth/csrf`.
- Administrator account provisioning: `GET /api/v1/admin/account-roles` and
  `POST /api/v1/admin/accounts`; both require an administrator session, and
  account creation also requires a valid `X-CSRF-Token`.
- API schema: `GET /api/v1/openapi.json`; liveness: `GET /api/v1/health`.
- Versioned incident, CareMatch, ambulance, device, and analytics routes are
  available under `/api/v1/`. Legacy `/api/` paths remain for the current UI.
- Initial role names are `administrator`, `dispatcher`, `responder`,
  `hospital_partner`, `ambulance_partner`, and `analyst`.
- Partner accounts are linked to saved hospital or ambulance resources only by
  administrators: `POST /api/v1/admin/partner-links` with `email`,
  `organization_name`, `resource_type`, and `resource_id`.

The identity, role, session, incident-location-history, status-history,
verification, and audit entities are ORM-mapped. Legacy request handlers still
use the SQLite adapter and are being migrated in later phases; PostgreSQL is
not yet a supported runtime database.

## Rescue Passport and location verification

The authorized Rescue Passport endpoint is
`GET /api/v1/incidents/<id>/passport`. It returns incident timestamps, saved
location details, source and GPS accuracy separately from verification,
location history, verification decisions, and the existing response summary.
Reporter name and description are available only through the existing
operations-role authorization; the browser's copy-summary action deliberately
omits both.

Capture a browser GPS position, select a point on the Leaflet map, or enter a
latitude/longitude pair manually. Manual selections are staged and must be
saved; they are never labelled as GPS. An empty map shows the world extent and
does not imply an incident location. GPS permission failures leave manual
selection available. No reverse-geocoding provider is configured, so road and
landmark details remain explicitly user-entered rather than being silently
inferred or sent to a third party.

Authorized operations users can mark a location **Pending Verification**,
**Verified**, **Rejected**, or **Requires Correction**. Verified decisions
require valid saved coordinates; rejection and correction decisions require
review notes. Any location edit invalidates an existing verification and
records a new history entry. The existing boolean `verified` request format is
retained for API compatibility. Use **Print / Save PDF** to open the browser's
print dialog and choose “Save as PDF”; copied summaries exclude reporter data.

Alembic revision `0002_incident_updated_at` adds and backfills the incident
`updated_at` timestamp and installs a SQLite update trigger without deleting
incident rows. Downgrading removes the trigger but intentionally retains the
additive timestamp column and values.

## Demonstration limitations

- Nearby facilities are discovered from OpenStreetMap; clinical capabilities and availability are not verified by OSM presence.
- Ambulance tracking requires authenticated partner updates; test resources are excluded from operational counts.
- Sensor simulation is illustrative and does not validate real crashes.
- The application does not contact 112, 108, NHAI 1033, real hospitals, or real ambulances.
- No live hardware device is assumed to be connected.

## Core API

- `POST /api/incidents`
- `GET /api/incidents/<id>`
- `GET /api/incidents/<id>/passport`
- `PATCH /api/incidents/<id>/location`
- `POST /api/incidents/<id>/verify-location`
- `GET /api/hospitals/nearby?latitude=<lat>&longitude=<lon>&radius_km=<km>`
- `PATCH /api/incidents/<id>/status`
- `POST /api/incidents/<id>/dispatch`
- `PATCH /api/incidents/<id>/resolve`
- `GET /api/dashboard-data`
- `GET /api/hospitals`
- `GET /api/ambulances`
- `POST /api/simulate-crash`
- `POST /api/devices/register`
- `POST /api/devices/telemetry`
- `GET /api/devices`
- `GET /api/analytics/overview`

Incident coordinates must be supplied as a complete, finite, in-range latitude/longitude pair. Location-captured timeline events are written only after valid coordinates are saved; location verification requires a valid saved pair. CareMatch uses only the explicitly selected incident and does not substitute coordinates from another record. A stored location-source label is metadata and does not independently prove browser GPS acquisition.

## Testing

```powershell
python -m pytest -q
python backend/app.py
curl.exe http://127.0.0.1:5000/api/v1/health
```

The dashboard API requires an authenticated session, so an anonymous request to
`/api/dashboard-data` is expected to return `401`.

The Rescue Passport verification, coordinate validation, history and
serialization regression tests use isolated temporary SQLite databases. Tests
do not update `backend/roadresq.db`.
