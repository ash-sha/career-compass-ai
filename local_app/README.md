# Stages 17 and 18 · Local Career Compass AI

From the repository root, use the existing project environment:

```sh
.venv/bin/python -m local_app
```

Open [Career Compass AI](http://127.0.0.1:8000/). The server binds to IPv4 loopback and serves the existing HTML, JavaScript, CSS and API on one origin. The standard assistant can answer structured questions without Ollama. Start the installed local Ollama service for document generation and agent mode. The app leaves the retained recruitment database and vector stores in place.

## What changed

- `local_app/api.py` serves the frontend and validated API. It uses a single request clock for recruitment facts, chooses the configured Stage 15 or 16 service, and binds profile operations to an HttpOnly, SameSite cookie.
- `local_app/services.py` adapts read-only reviewed facts into job cards, details, source history and analytics. Archived announcements stay separate from the reviewed job count. The dashboards count posts, statuses and draft assertions separately.
- `local_app/workspace.py` holds cookie bindings, in-app notifications and manual tracking inside the existing private profile database. A notification has a stable event key per profile and source event. Initial refresh establishes a baseline without announcing the entire existing catalogue as new. Reviewed changes, applicable matches and deadline reminders are checked on app load, profile save or explicit refresh. Only reviewed exact deadlines for open profile matches trigger reminders.
- `frontend/index.html`, `app.js` and `styles.css` intentionally changed to connect the original navigation, dashboard, profile, job views, assistant and tracker. The palette, typography and dashboard shell are retained. The JavaScript creates DOM text nodes and validates link schemes before making external anchors. Backend data and model text stay out of HTML interpolation.

The cookie is a local browser capability, not production authentication. Profiles are kept under Git-ignored `data/` in a mode-0600 SQLite file. A new browser session has no access to an existing profile without its cookie. This app is intended for a single trusted computer. Do not forward its port or run it on a public interface.

## API surface

GET routes receive query parameters where shown and return JSON objects. PUT and POST take JSON. Invalid input returns 422, missing bound profiles or jobs return 404, local storage errors return 503, and cross-origin writes return 403. The UI surfaces those responses without exposing local paths or stack traces.

- `GET /api/health` returns the request clock, demo flag and active index counts. `GET /api/analytics` returns reviewed counts, statuses, deadline cards and live collection history from the recruitment and operational queries.
- `GET /api/jobs` accepts `source`, `status`, `q` (title, post code or notice), `government`, `state`, `department`, `qualification` and `deadline` (ISO upper date). It returns the matching count and reviewed job cards from the current-effective read model. `GET /api/job?id=…` returns the reviewed detail, physical-page evidence and applicable historical versions. `GET /api/notices?source=…&q=…` returns up to 60 archived or observed document records separately.
- `GET /api/profile` returns the bound profile or null. `PUT /api/profile` takes the Stage 13 validated profile document and creates or replaces that profile. `DELETE /api/profile` removes the bound profile and its dependent local records. Profile IDs are never submitted in the body.
- `GET /api/recommendations` returns the Stage 14 assessment groups and ranked cards. `GET /api/eligibility?id=…` returns deterministic checks and missing conditions for one reviewed post.
- `POST /api/chat` takes `question`, `mode`, `engine` and optional public `job_id`. It returns answer, citations and execution status from Stage 15 or Stage 16. An unavailable model leaves structured answers and the labelled agent fallback usable. A busy local model returns 429.
- `GET /api/notifications` returns the current read state. `POST /api/notifications/refresh` accepts an empty JSON object and recomputes prompts from reviewed facts and active recommendations. `PUT /api/notifications/{id}` marks a bound notification read. The default thresholds are 7, 3 and 1 days. Set `COMPASS_REMINDER_DAYS` on startup to change them.
- `GET /api/tracker` returns saved jobs and manual states. `PUT /api/tracker` takes `job_id`, `status`, optional `notes`, `date` and `only_if_new`. Clicking an official link has no tracker side effect. Saving an already tracked job through the quick-save button preserves its personal state.

## Refresh and evaluation

Use the bounded central pipeline commands in the [pipeline guide](../pipeline/README.md) for manual refresh. Rebuild or extend the representative Chroma selection with `.venv/bin/python -m assistant_rag.index --documents 12 --pages 12`. The index command checks the model digest and reuses stable existing chunks. The app does not start collection, indexing or continuous notification delivery in the background. The Group IV deadline discrepancy remains unresolved, and unverified or unknown-status records do not generate deadline reminders.

For the fictional browser fixture, launch the server with a temporary private profile store and an explicit time inside the reviewed TNPSC reminder window:

```sh
COMPASS_DEMO_AT=2027-01-02T10:00:00+05:30 COMPASS_PROFILES=/tmp/compass-demo-profiles.sqlite3 \
  .venv/bin/python -m local_app --port 8765
.venv/bin/python tests/browser_local.py
.venv/bin/python -m unittest discover -s tests -q
```

The demo clock is labelled in the sidebar. Omit it for normal use. The browser check uses installed Chrome and websocket-client, with an isolated browser user-data directory. It covers live dashboard counts, both publishers, filtering, reviewed details, safe notification links, profile reload, recommendations, all three assistant contexts, native agent actions, reminder read state, tracker changes, mobile layout, empty search and a deliberately blocked API request. Browser screenshots and run results are under `data/extraction/`.

Stage 19 scope is to rerun the complete workflow on a clean local setup, evaluate live agent failure and date transitions, verify deployment-free reproducibility, and prepare portfolio assets, limitations, architecture notes and accurate CV wording.
