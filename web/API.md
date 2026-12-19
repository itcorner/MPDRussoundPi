# Russound Web API

This API powers the Russound control dashboard for managing a multi-room audio system.

## Base URL

- Local development: `http://127.0.0.1:8000`
- Local network by IP: `http://<controller-ip>:8000`
- Remote or DNS-based deployment: `http://<controller-dns-name>:8000`

Examples:

- `http://192.168.1.25:8000`
- `http://russound-controller.local:8000`
- `http://audio.example.internal:8000`

## HTTP behavior

- API responses are JSON (`application/json; charset=utf-8`).
- Successful JSON API requests return status `200`.
- Malformed request bodies return `400` with an error describing the expected field type.
- Unknown routes return `404` with `{ "error": "Not found" }`.
- Zone-specific routes return `404` with `{ "error": "Zone not found" }` when the controller/zone address in the URL does not exist.
- Source-changing routes return `404` with `{ "error": "Source not found" }` when the requested source id does not exist.
- Shortcut activation returns `404` with `{ "error": "Shortcut not found" }` when the shortcut id does not exist.
- Shortcut activation returns `500` when a configured shortcut references an unknown controller/zone address or source, because that indicates a server-side configuration error.

## Response categories

The server exposes three response types:

- JSON API responses from `/api/*`
- HTML pages from `/`, `/index.html`, `/playback`, `/config`, `/setup` and `/system`
- Server-Sent Events from `/api/events`

Most mutating API routes return the latest Rooms snapshot after the change is applied, including the latest backend connectivity banner state.

Exceptions:

- `GET /api/events` returns an event stream, not JSON
- `GET /api/status` returns connected-client and event-history data, not the main controller view payload
- `GET /api/status/host` returns validated host facts of each configured playback agent's host, or of this Pi from the updater when no agent delivers them (see below)
- `GET /api/status/overview` returns the component and audio sections of the System page (see below)
- `GET /api/admin/session`, `POST /api/admin/login`, `POST /api/admin/logout`, `POST /api/admin/reauthenticate` handle the administrator session (see below)
- `GET /api/status/update-operation` (public) and `GET /api/admin/update`, `POST /api/admin/update/review|approve|cancel|restore|parts-check|tooling-review|tooling-restore|audio-review|audio-restore` (administrator) install updates through the updater service (see below)
- `GET /api/status/system-updates` (public) and `GET /api/admin/system-updates`, `POST /api/admin/system-updates/check|review|approve|cancel` (administrator) check and install Pi package updates, and restart or shut down the Pi (see below)
- `GET /api/status/updates` returns the cached web image update check; `POST /api/status/updates/check` asks for a check now (see below)
- `GET /api/playback`, `/api/playback/health`, and
  `/api/playback/agents/{agent_id}/outputs/{output_id}` return playback-only
  status payloads, independently of the Russound view payload

The server currently expects these request body field types:

- `power`: boolean
- `source`: integer
- `volume`: integer
- `bass`: integer
- `treble`: integer
- `loudness`: boolean
- `balance`: integer

The dashboard also exposes `backend_status` in the Rooms and configuration state snapshots so the frontend can display a warning banner whenever hardware communication is unavailable.

## Request protection

There is no API token. The server protects against cross-site request forgery
and DNS rebinding instead, so open pages keep working across server restarts.

- `GET`/`HEAD` requests (including `/api/events`) are always allowed; other
  sites cannot read the responses because the server sends no CORS headers.
- State-changing requests (`POST`) are rejected with `403` unless one of:
  - the `Origin` header matches the server origin or `RUSSOUND_ALLOWED_ORIGINS`,
  - `Sec-Fetch-Site` is `same-origin` or `none`,
  - neither header is present (non-browser clients such as `curl` or scripts).
- State-changing requests must use `Content-Type: application/json`, otherwise
  `415` is returned (prevents plain HTML form posts from other sites).
- If `RUSSOUND_ALLOWED_HOSTS` is set, requests with any other `Host` header are
  rejected with `400`.
- Behind a reverse proxy set `RUSSOUND_TRUSTED_PROXY_COUNT` so the server sees
  the original scheme/host via `X-Forwarded-*`.

## Session tracking

The backend tracks frontend sessions using an HTTP cookie (`russound_session_id`).

- The cookie is set by the server on normal page/API responses.
- SSE client grouping on the System page uses this cookie session id.
- Frontend code does not need to generate or send custom session headers.

Examples:

```http
GET /api/rooms
```

```http
POST /api/system/power
Content-Type: application/json

{"power": false}
```

## View payload

Mapped inputs may contain `playback_output: {"agent_id":"musicpi",
"output_id":"stereo_front"}`. Both identities follow
`[a-z][a-z0-9_-]{0,63}`. These bindings describe physical wiring, not commands.
Configuration `inputs[].name` remains the fallback and is never replaced by
station metadata.

When bindings exist, the deprecated full view payload adds `resolved_inputs`,
copies of configured inputs with `display_name` and (for mapped inputs)
`playback_status` (`ok`, `no_station`, `unavailable`, `unmapped`) and
`playback_message`. The Rooms snapshot carries the same display data directly
on its `inputs`, and `GET /api/config/state` always returns `resolved_inputs`.
Resolution uses cached playback observations only, including last-known station
names during outages; it never contacts agents on the request path.
The `playback-change` SSE event prompts the dashboard to refresh names in place.
When a playback change changes an input's `display_name` or its station, a
`state-change` follows as well, so clients that refresh `/api/rooms` only on
state changes (the phone app) show the new name.

`GET /api/config` and successful configuration saves additionally return
`playback_outputs` (agent/output identities, label, station_name and available)
and `resolved_inputs` for editor choices/previews. Source slots preserve the
optional `playback_output` object. On save, null explicitly removes a binding;
omitting the property preserves an existing binding. Unknown but syntactically
valid identities are retained, allowing configuration while an agent is offline.

The optional `notes` key in the configuration file is admin documentation; no
API response carries it.

`GET /api/rooms` and every mutation endpoint (`/api/system/power`,
`/api/source`, `/api/shortcuts/{id}/activate`,
`/api/controller/{c}/zone/{z}/{action}`) return the allowlisted Rooms
snapshot:

```json
{
  "api_version": 1,
  "config_required": false,
  "message": "",
  "backend_status": {"connected": true, "message": ""},
  "system_power": true,
  "zones": [
    {
      "controller": 1,
      "zone": 1,
      "name": "Living Room",
      "power": false,
      "source": 1,
      "volume": 20
    }
  ],
  "inputs": [
    {"id": 1, "name": "Radio", "display_name": "Radio 88.6", "playback_status": "ok", "playback_message": ""}
  ],
  "shortcuts": [
    {"id": "party", "name": "Party", "source": 1}
  ],
  "installation_id": "0123456789abcdef0123456789abcdef",
  "revision": 7,
  "epoch": "f3a81c90d2e44b17"
}
```

`installation_id` names this installation: 32 lowercase hex characters, created
once by the updater service and kept across updates, address changes and a
restore that replaces this installation. It is `null` where no updater service
runs or before its first answer. It is not secret and proves nothing by itself;
apps use it to find the same Pi again and still verify its certificate
([the app finds its Pi](../docs/plans/general_open_app-finds-its-pi.md)).

Only visible zones and enabled inputs are listed; advanced sound values,
zone addresses and the raw configuration are not part of this snapshot.
Without a valid config file, `config_required` is `true`, `message` describes
the setup step and `zones`, `inputs` and `shortcuts` are empty.

## Endpoints

### Optional MPD playback status

Playback status is disabled unless the web-process environment variable
`RUSSOUND_PLAYBACK_AGENTS` contains a non-empty JSON array. Each entry has an
`agent_id`, `url`, and `token_file` path; HTTPS agents may also specify
`tls_ca_file` to trust a mounted private CA or self-signed server certificate.
For example:

```json
[
  {
    "agent_id": "musicpi",
    "url": "https://musicpi.example.internal",
    "token_file": "/run/secrets/musicpi-playback-token",
    "tls_ca_file": "/run/secrets/musicpi-proxy.crt"
  }
]
```

Plain HTTP is accepted only for loopback URLs; remote agents require HTTPS.
The token-file path is a secret reference and the token value is never included
in an API response or browser code. Invalid/partial entries, duplicate agent
identities, or unreadable/invalid token files are startup errors.
Web and native agent use the same token contract: 32-4096 printable ASCII
characters (bytes 33-126), without whitespace or control characters. A token
file may end with one LF or CRLF; other leading/trailing whitespace, extra
newlines and oversized files are rejected, not stripped into a different
credential. Validation errors omit token contents and protected file paths.
The TLS file is used as a trust anchor with normal certificate and hostname
validation; it is not an insecure verification bypass. The hostname in `url`
must resolve from Docker and match the certificate's subject alternative name.
`tls_ca_file` is rejected for HTTP URLs. For the selected Pi Caddy design, the agent remains at
`127.0.0.1:8081` and Caddy serves HTTPS using the matching certificate/key.
The certificate file can be mounted from `./docker/secrets` read-only; keep
the private key on the Pi and outside the web container.
Invalid/partial entries, duplicate agent
identities, or unreadable/invalid token or TLS trust files are startup errors.
The web process runs one background snapshot fetcher per configured agent and serves
cached snapshots; requests and browser tabs do not poll agents independently.
For Docker deployment, mount token and trust files into the web container
read-only and use their in-container paths in `token_file` and `tls_ca_file`.
Agent authentication, identity, and response-shape failures appear as playback
health errors and do not block Russound state or control routes.

#### GET /api/playback

Returns the cached playback inventory, or an explicit disabled response.

```json
{
  "api_version": 1,
  "configured": true,
  "revision": 8,
  "agents": [{
    "agent_id": "musicpi",
    "status": "ok",
    "last_attempt_at": "2026-10-14T18:50:00Z",
    "last_success_at": "2026-10-14T18:50:00Z",
    "error": null,
    "snapshot": {
      "agent_id": "musicpi",
      "revision": 42,
      "snapshot_age_ms": 500,
      "stale": false,
      "outputs": [],
      "favorites": {
        "config_revision": "<sha256>",
        "control_revision": "<sha256>",
        "stations": [
          {"key": "radio886", "name": "Radio 88.6", "type": "url", "station_id": null},
          {"key": "tunein:s8007", "name": "ORF Hitradio OE3", "type": "tunein", "station_id": "s8007"}
        ]
      }
    }
  }]
}
```

`snapshot.favorites` is polled only from agents that advertise
`select_favorite`; it is `null` until the agent's first observation. Favorites
never contain stream URLs. Each output carries `control.has_station`; when it is
`false` the output has no station and cannot play until one is selected.

When not configured, the response is
`{"api_version":1,"configured":false,"revision":0,"agents":[]}`. On an agent
failure, `status` is `unavailable`, `error` contains a stable code and
user-safe message, and the last successful snapshot is retained when available.

#### GET /api/playback/health

Returns playback integration configuration, aggregate connection status,
revision, and per-agent user-safe errors independently of Russound
`backend_status`.

#### GET /api/playback/agents/{agent_id}/outputs/{output_id}

Returns one output from the web process's cached inventories with its playback
integration status. Returns `404` when playback is disabled or no configured
agent has that output id.

When `playback.value.mpd_error` is present, the playback page displays the
reported error on the output card and in its configuration dialog. If the
desired state is play, it also notes that playback is intended to play. A
stale or last-known error is labeled as last reported rather than current.

The output's `selection.source` and `playback.value.current_source` fields are
redacted display values containing only the HTTP(S) scheme and host. They omit
path, user-info, query and fragment. These are the selected station's source
and MPD's observed current source, respectively; they can differ after a failed
source switch. `selection` also carries the station `key`, `provider` (`url` or
`tunein`), `station_id` and `station_name` (all `null` without a station).

`playback.matches_selection` says whether MPD's current song is the selected
station's stream. The agent compares the full stream addresses, which are never
published, so two stations on the same host are told apart:

- `true`: `playback.value.now_playing` belongs to the selected station.
- `false`: MPD plays something else. In practice this is the moment of a
  station change, which saves the station before MPD switches. The agent then
  reports `now_playing` empty (in `value` and `last_known`) so that no client
  shows the previous station's song with the new station. Clients show the
  output as switching while `value.state` is `play`.
- `null`: nothing to compare (no station, no observation, or an empty queue).

Agents from before this field do not send it; clients treat a missing field
as `null`. A change of `matches_selection` causes a `playback-change` event.
After a station change the agent observes the output at once instead of on its
2-second schedule, so `false` usually lasts only as long as the switch itself.

#### POST /api/playback/agents/{agent_id}/outputs/{output_id}/operations

Submits a bounded, revision-checked operation to the configured playback agent.
Supported actions depend on its advertised `write_operations` capabilities.
S08/S09 provide TuneIn station selection; arbitrary browser-supplied stream
URLs are rejected. Search with
`GET /api/playback/catalogs/tunein/search?q=<station-name>`, or with a
station ID such as `q=s25744` to get only that station (empty if it has no
supported stream). Results contain
only station IDs and display metadata. Submit `set_tunein_station` with the
selected station ID/name plus current config/control revisions and an
idempotency key. The Pi resolves the stream URL from TuneIn (directly or via
a TuneIn-listed M3U/PLS playlist) and always starts playback. Stations without
a supported stream fail with `station_unavailable` and leave playback unchanged. Selection is enabled on agents with manual operations unless they run with
`--disable-tunein-selection`.
`select_favorite` with a favorite `key` plays any favorite (including URL
stations from the Pi configuration) on that output.
The durable result reports whether the desired station was saved separately
from whether MPD application succeeded; raw stream URLs are never returned.

#### POST /api/playback/agents/{agent_id}/favorites/operations

Submits a durable edit of the agent-wide favorites list (at most 20 stations),
with the same revision, idempotency, size and same-origin rules:

- `add_favorite` with `station_id` and `station_name` (TuneIn only);
- `remove_favorite` with `key`;
- `move_favorite` with `key` and `index` (0-19).

The returned operation has `output_id: null`; poll it with
`GET /api/playback/agents/{agent_id}/operations/{operation_id}`. Errors include
`favorites_full` and `favorite_not_found`.

### GET /api/rooms

Returns the allowlisted Rooms snapshot described in
[View payload](#view-payload).

- Response type: JSON.
- While a backend operation holds the state lock, returns the last published
  snapshot immediately rather than waiting for hardware I/O. Successful commands,
  configuration saves, and completed polls publish updated snapshots before
  releasing that lock. Hardware refreshes remain serialized with commands to
  prevent stale polls from overwriting newer changes; SSE announces refreshed state.

### GET /api/config/state

Live values for the configuration page, with the same snapshot-read behavior
as `/api/rooms`.

- Response type: JSON.
- Returns `config_required`, `backend_status`, `backend` (the saved backend
  settings), `effective_backend` (the same metadata as `/api/config`), visible
  `zones` with their advanced sound values (`bass`,
  `treble`, `balance`, `loudness`, `turn_on_volume`), `resolved_inputs`,
  `revision` and `epoch`.

### GET /api/events

Server-Sent Events stream used for multi-client synchronization.

- Content type: `text/event-stream; charset=utf-8`
- Event names: `state-change` and `playback-change`.
- `state-change` is an invalidation carrying only `revision` and `epoch`;
  clients fetch their own page snapshot (`/api/rooms` or `/api/config/state`).
- `playback-change` is a coalesced invalidation; clients fetch `/api/playback`
  for the latest cached snapshot. It also comes without a visible change.
  When it changes what `/api/rooms` shows for an input (its `display_name` or
  station), a `state-change` follows.
- Both event types share a bounded per-browser queue. When a slow client falls
  behind, queued notifications are replaced by the latest state notification.
- On connection/reconnection, the frontend fetches both `/api/rooms` and
  `/api/playback`.

```json
{ "revision": 7, "epoch": "f3a81c90d2e44b17" }
```

```json
{ "event": "playback-change", "api_version": 1, "revision": 8 }
```

The server also sends keepalive comments (`: ping`) periodically.

- The stream starts with `retry: 2000` and is closed by the server after
  5 minutes; `EventSource` reconnects automatically and the frontend
  re-fetches both state snapshots on every (re)connect.
- Every stream is registered separately, so several tabs of the same browser
  all receive updates.
- Concurrent streams are limited (`RUSSOUND_MAX_EVENT_STREAMS`, at most
  worker threads − 4). Above the limit the server answers `503` with
  `Retry-After: 30`; the frontend keeps polling and retries the stream later.
- The frontend closes its stream while the page is hidden.

### GET /api/status

Returns the combined status payload for backwards compatibility.

- Response type: JSON.

Response shape:

```json
{
  "connected_clients": [
    {
      "id": 1,
      "ip": "127.0.0.1",
      "connected_at": "2026-08-08T14:55:12+00:00",
      "user_agent": "Mozilla/5.0"
    }
  ],
  "recent_events": [
    {
      "timestamp": "2026-08-08T14:56:03+00:00",
      "ip": "127.0.0.1",
      "path": "/api/controller/1/zone/1/volume",
      "payload": {"volume": 32}
    }
  ]
}
```

### GET /api/status/clients

Returns the currently connected frontend clients.

- Response type: JSON.

Response shape:

```json
{
  "connected_clients": [
    {
      "id": 1,
      "ip": "127.0.0.1",
      "connected_at": "2026-08-08T14:55:12+00:00",
      "user_agent": "Mozilla/5.0"
    }
  ]
}
```

### GET /api/status/history

Returns the last 50 frontend-triggered actions.

- Response type: JSON.

Response shape:

```json
{
  "recent_events": [
    {
      "timestamp": "2026-08-08T14:56:03+00:00",
      "ip": "127.0.0.1",
      "path": "/api/controller/1/zone/1/volume",
      "payload": {"volume": 32}
    }
  ]
}
```

### GET /api/status/overview

Returns the sections shown in the System page's "System overview":
`web` (uptime, runtime, build revision, live clients), `gateway` (transport,
endpoint with its source, last hardware poll, controllers and zone counts), and
per playback agent `agent:{id}` (connection, features, controls, TLS certificate
expiry) and `audio:{id}` (per output: playback, station, stream format, audio
route, device readiness, gain, MPD; plus the sound card model and channel
mapping). Everything comes from cached data; a request never probes an agent,
the gateway or the network, and the response is `no-store`.

- Every section is `{id, title, level, summary, rows, groups}` with `level` one
  of `ok`, `warning`, `problem`, `unknown`; rows are `{label, value, level}` and
  every value is plain text. `overall` is the worst level of all sections.
- Provenance is part of the text: the revision reads "reported by the build" (the
  image carries it as `RUSSOUND_BUILD_REVISION`, the build time and source
  (`ci` or `local`) as `RUSSOUND_BUILD_TIME` and `RUSSOUND_BUILD_SOURCE`;
  anything missing or malformed reads "not reported by this build"). CI images
  also carry the registry image name and exact tag (`RUSSOUND_BUILD_IMAGE`,
  `RUSSOUND_BUILD_VERSION`); a valid pair (`<namespace>/mpdrussoundpi-<name>` with
  `dev-<commit>` or `X.Y.Z[-rc.N]`) is shown as "Development image", "Release
  candidate" or "Release" with a row that links to that tag on Docker Hub (the
  only kind of link the page renders). Local builds read "local build, not
  published to a registry". The values are what the image was published as at
  build time; the page cannot see which registry digest the container was started
  from, the runtime "detected", and anything not available is "not reported".
- The TLS certificate warns below 30 days and is a problem once expired.
- **Never present:** the serial number or bus path of a sound card, device
  paths, MPD ports, Wi-Fi details, MAC addresses and secrets. The sound card is
  identified by profile and USB vendor:product only.

### Administrator session

Privileged actions need the administrator session described in the
[README](../README.md#administrator-login). All four routes answer `no-store`,
never record frontend events and never log the password.

- `GET /api/admin/session`: `configured`, `authenticated`, `locked_for_seconds`;
  when logged in also `csrf_token`, `idle_expires_in_seconds`,
  `expires_in_seconds` and `recently_authenticated`. Always also the transport:
  `secure` (the request came over HTTPS through the trusted proxy),
  `https_required` (`RUSSOUND_REQUIRE_HTTPS_LOGIN`) and `https_url` (the
  HTTPS address for this host when required, otherwise `null`).
- `POST /api/admin/login` with `{"password": "..."}`: `200` with the session
  description and the cookie `russound_admin` (`HttpOnly`, `SameSite=Strict`,
  `Path=/api/`, `Secure` over HTTPS); `401` "Login failed." for any wrong input;
  `429` with `Retry-After` when locked (five failures in total, 15 minutes) or
  throttled (ten attempts per minute from one client); `503` when not set up.
  With `RUSSOUND_REQUIRE_HTTPS_LOGIN`, a login over plain HTTP gets `403` with
  code `https_required` and `https_url`. It is refused before the body is
  read, so the password is neither checked nor counted as a failure. The same
  applies to reauthentication.
- `POST /api/admin/logout` and `POST /api/admin/reauthenticate` (`{"password"}`)
  need the session cookie **and** the `X-CSRF-Token` header with the session's
  token. Reauthentication refreshes the "recently authenticated" window (5
  minutes) that a restore requires.
- `POST /api/admin/initial-password` (`{"password", "allow_short"}`, no session): the
  guided setup's first password, accepted only while no administrator password exists
  at all (neither the deployment's file nor the page's). `200` with the session
  description and the session cookie (signed in, as after a login), `400 weak`
  (same length rules as below), `409 configured` once a password exists, `409
  not_changeable` without a writable location. Over plain HTTP it is refused like the
  login when HTTPS is required. Whoever calls it first sets the password (accepted
  first-run risk, 2026-11-29).
- `POST /api/admin/password` (`{"current_password", "new_password"}`, session and
  `X-CSRF-Token`): changes the password when `password_changeable` (in the session
  description) is true. The current password is checked like a login (throttle and
  lockout count). `200` with the session description (this session continues, every
  other one ends), `403 invalid` for a wrong current password, `400 weak` outside
  12–256 characters, `409 not_changeable` without a writable location. With
  `"allow_short": true` (the user accepted the risk in the dialog) 4 to 11
  characters are accepted too, for example a PIN; the audit log records it as
  `password_changed_short`. The hash is
  written next to the state and wins over the deployment's file.
- `POST /api/admin/extend` (`{}`, session and `X-CSRF-Token`): counts as activity,
  so the idle time starts again ("Extend" in the administrator strip). Answers the
  session description like `GET /api/admin/session`. Reading the session never
  extends it.

Privileged routes answer `401` without a session, `403` with code `csrf` without
a valid token and `403` with code `reauthenticate` when the password must be
entered again. The same-origin guard and JSON body rules apply as for every
other write.

### Installing updates

Available only on single-host Docker installations with the updater service (its
socket mounted at `/run/mpdrussoundpi-updater/updater.sock`,
`RUSSOUND_UPDATER_SOCKET` overrides the path); elsewhere the status reports
`configured: false` and actions answer `503`. See the
[plan](../docs/plans/general_done_user-triggered-image-updates.md).

- `GET /api/status/update-operation` (public): `configured`, `phase`
  (`idle`, `resolving`, `awaiting_approval`, `running`, `succeeded`,
  `up_to_date`, `cancelled`, `failed`, `failed_before_interruption`,
  `outcome_unknown`, `restore_awaiting_approval`, `restoring`, `restored`,
  `waiting_for_release`), `kind`, `operation`, `installed_revision`,
  `installed_version` (`X.Y.Z` for an installed release, otherwise `null`),
  `channel` (`stable` or `development`, see below), `candidate_revision`,
  `candidate_version`, `error`,
  `finished_at`, `cleanup` (after a successful update: `removed` old images and
  `freed_bytes`, or `null`), `retention` (after a successful update: the number
  of older `operations` whose large files were removed and `freed_bytes`, or
  `null`), `restore_available`, `backups`, `busy`, `updated_at`.
  Never the review. `backups` lists the restorable backups, newest first (today
  at most the failed update's own one, up to five later): `operation`, `taken_at`
  (ISO time from the backup's manifest), `revision` (the version it contains),
  `size_bytes` and a short `reason`; unknown values are `null`.
  `progress` (only while `running`, otherwise `null`): `step` of `steps` (1
  preparing, 2 stopping the services and taking the backup, 3 loading and
  starting the new version, 4 checks, 5 cleanup; read from the Pi's deployment
  record), `elapsed_seconds` since the confirmation, `step_elapsed_seconds`, and
  `typical_seconds` (seconds per step of the last successful update, or `null`).
  The web application is stopped during steps 2 and 3. Then the page reads
  `/update-status.json`, which the HTTPS proxy serves from the updater
  directly (`schema_version`, `phase`, `kind`, `operation`, `busy`, `error`,
  `progress` with `step`, `steps`, `started_at` and `step_started_at` in
  seconds since the epoch and `typical_seconds`, `updated_at`; compared with
  the response's `Date` header). Without the proxy it estimates the steps from
  `typical_seconds`.
- `GET /api/admin/update` (administrator session): the same plus `review`
  (`operation`, `digest`, `expires_in_seconds`, `action`, `revision`, `version`
  (`X.Y.Z` for a release, otherwise `null`), `images`,
  `layout_change`, `interruption`, `backup`, `cleanup`, `retention`) while a confirmation is pending.
- `POST /api/admin/update/review` (`{}`), `/approve`
  (`{"operation", "digest"}`) and `/cancel` (`{"operation"}`) need the session
  and the `X-CSRF-Token` header. `/restore` (`{"operation"}`) additionally needs
  the password entered within the last 5 minutes (`403 reauthenticate`
  otherwise). `202` when the updater
  accepted the request, `409` with its reason when it refused (busy, no pending
  review, wrong or expired confirmation), `503` when it is not installed or does
  not answer. Each action is written to the audit log.
- **Guided update** (installer A6, [plan](../docs/plans/general_open_installer.md)):
  the status also has `kind` `tooling`, `tooling_restore`, `audio` or
  `audio_restore` for those steps, `step_text` (the current step while running
  or restoring), `tooling` (`installed` commit and `restore_to`, the kept
  previous commit, or `null`) and `parts`: `state` (`unchecked`, `checking`,
  `checked`, `failed`); when checked also `channel`, `target` (`commit`,
  `version`), `checked_at`, `error`, and per part (`tooling`, `audio`) its
  `state` (`changed`, `unchanged`, `not_installed`), `installed`, `target`,
  `installed_version`, `target_version`, `changed_paths`, `moves` (the tooling
  commit moves, also for new audio code) and `own_files_changed`.
  Both status endpoints add `capabilities` (`steps` from `tooling`, `audio`,
  `images`; `parts`); an updater without them gets `{"steps": ["images"],
  "parts": false}` and the page shows the image update only. Guests see the
  same parts table and steps read-only; every action needs the session. A review of a step
  adds `part` (`tooling` or `audio`) and its facts: `from`, `to`,
  `own_files_changed`, `brings_audio_code`, `changed_paths`, `on_failure`
  (tooling); `mode`, `components`, `outputs`, `kept` (audio); `restore_files`,
  `move_aside_files`, `start` (audio restore).
  `POST /api/admin/update/parts-check`, `/tooling-review`, `/audio-review`
  (`{}`) need the session and `X-CSRF-Token`; `/tooling-restore` (`{}`) and
  `/audio-restore` (`{"operation"}`) also the recent password. Approve and
  cancel use `/approve` and `/cancel` as above. Every review is confirmed on the
  page with a checkbox and the Confirm button.
- `POST /api/admin/update/channel` (`{"channel": "stable"}` or `"development"`,
  session and `X-CSRF-Token`) chooses what the next check offers
  ([plan](../docs/plans/general_done_release-channels.md)): stable releases or
  development builds. It installs nothing; `202` when stored (the update check
  then runs again at once), `409` while an update runs or for another value.
  Without a choice the channel is the one of the installed version. On the
  stable channel a release is offered only when it is newer than the installed
  release or contains the installed development build; otherwise the phase is
  `waiting_for_release` and nothing goes back to an older version.

### Pi system updates

Through the same updater service and with the same availability (see the
[plan](../docs/plans/general_done_pi-system-updates.md)). The web never runs a
command on the host; package names and versions are text.

- `GET /api/status/system-updates` (public): `configured`, `phase` (`idle`,
  `preparing`, `awaiting_approval`, `installing`, `verifying`, `installed`,
  `checks_failed`, `install_failed`, `failed_before_install`, `outcome_unknown`,
  `up_to_date`, `cancelled`, `rebooting`, `verifying_restart`, `restarted`,
  `restart_failed`, `shutting_down`, `shut_down` (the Pi was shut down and has
  started again), `shutdown_failed`), `kind` (`install`, `restart` or
  `shutdown`), `busy`, `error`,
  `updated_at` and `check`: `state` (`pending`, `checking`, `ready`, `failed`),
  `checked_at`, `index_updated_at` (when the package lists were refreshed),
  `index_stale` (older than two days), the counts `upgrades`, `new`, `removals`
  and `security` (`null` while unknown, never `0` for "not checked"),
  `restart_needed` and `error`.
- `GET /api/admin/system-updates` (administrator session): the same, plus in
  `check` the `packages` (`name`, `from`, `to`, `security`; at most 600),
  `removed`, `restart_reasons`, `retry_after_seconds` and `automatic` (the last
  run of the automatic security updates: `at`, `result` `installed`, `nothing`,
  `failed` or `running`, `packages`); `result` (`finished_at`, `checks`
  `passed`/`failed`, `missing`, `kept_configs`, `restart_needed`); and `review`
  while a confirmation is pending (`operation`, `digest`, `expires_in_seconds`,
  `action` `install`, `restart` or `shutdown`, the counts, `removed`, `reasons`,
  `index_updated_at`, `index_stale`, `docker`, `restart_after`, `interruption`,
  `undo`, `config`, `power`).
- `POST /api/admin/system-updates/check` (`{}`: refresh the package lists, at
  most every 10 minutes), `/review` (`{"kind": "install"}`,
  `{"kind": "restart"}` or `{"kind": "shutdown"}`; restart and shutdown at any
  time), `/approve` (`{"operation", "digest"}`) and `/cancel`
  (`{"operation"}`) need the session and the `X-CSRF-Token` header; any other
  action is `404`. `202` when accepted, `409` with the reason when refused (an
  image or system operation in progress, an unfinished deployment, the operator
  or dpkg lock held, a recent check), `503` without the updater. Each action
  is written to the audit log, a review with its `kind`.

### GET /api/status/updates and POST /api/status/updates/check

The cached result of the read-only web image update check (see the
[plan](../docs/plans/general_done_update-status-and-restarts.md#first-slice-web-image-update-check-2026-11-21)).
`state` is `pending`, `checking`, `up_to_date`, `update_available`,
`waiting_for_release` (stable channel, a development build that the newest
release does not contain yet), `no_release` (stable channel, no release
published yet: `latest` does not exist; a successful check with
`result.available: null`), `check_failed`, `unsupported` (local build or no
published identity, with a `reason`) or `disabled` (`RUSSOUND_UPDATE_CHECK=off`).
`channel` is the compared tag (`dev` or `latest`) and `selected_channel` the
updater's choice (`stable`, `development` or `null` without an updater, then the
channel of the running build decides). `result.available` names the
newest published tag of the compared channel, its revision,
publication time and Docker Hub link. Whether a release contains a development
build is read from GitHub's public compare API (commit identifiers only). A failed check keeps the last result with
`check_failed: true` and `stale: true`; the error text is fixed. Nothing is ever
pulled or installed. `build` identifies the running build for every kind of
build (`revision` and `built_at`, `null` when the build does not report them). An
open System page remembers it and reloads itself once when it changes, so after
an update or a restore the page runs the new code. The details are shown in the
"Software updates" block, above the System overview; the overview carries no
update information.

`POST /api/status/updates/check` (JSON body `{}`, same-origin) requests a check:
`202` when accepted or already running (requests coalesce), `429` with
`Retry-After` within 60 s of the previous check, `409` when the image cannot be
checked. The response carries the current snapshot as `updates`.

### GET /api/status/host

Returns operational facts about the host each configured playback agent runs
on: network connection and addresses, Wi-Fi signal, CPU, memory, temperature,
power/throttling, disk and clock. The data is read from the agent's
`GET /v1/host` (see the [read contract](../docs/documentation/mpd-playback-read-api.md#host-information)),
cached by the web application and refreshed about every 10 seconds; a request
never probes the agent or the host.

- Response type: JSON. Not pushed over SSE (it changes constantly); the Status
  page polls it.
- Every section is rebuilt from an allowlist with strict types and bounds, so
  only the documented fields can appear. **Never present:** MAC addresses,
  serial number, machine id, boot id, host name, Wi-Fi network name, channel,
  gateway and DNS servers. Addresses are those of the uplink interface
  (`network`) and of each physical interface (`interfaces`: Ethernet and Wi-Fi,
  never Docker bridges), global IPv4 and IPv6 only. With the `interfaces`
  section the Network group shows one row per interface (state, default route,
  addresses, Ethernet speed or Wi-Fi signal, rate and band) instead of the
  uplink's "Addresses" and "Wi-Fi link" rows.
- An agent that does not advertise the `host_info` capability is reported as
  `unsupported`; an unreachable agent or host route as `unavailable`. Neither
  affects the playback endpoints.
- **Without a playback agent that delivers host facts** (none configured, or
  none `ok`), the list carries one entry from the updater service instead:
  `"source": "updater"`, `"agent_id": null`, the same fields and validation.
  The updater runs the agent's collector on the Pi itself, so a Docker
  installation without audio, or with a stopped agent, still shows its host.
  Agent entries carry `"source": "agent"`. An updater without host facts
  (older tooling) adds no entry; one that does not answer is `unavailable`.
  `configured` is true when the list is not empty.

```json
{
  "api_version": 1,
  "configured": true,
  "hosts": [{
    "agent_id": "musicpi",
    "source": "agent",
    "status": "ok",
    "error": null,
    "last_success_at": "2026-11-21T10:00:05Z",
    "stale": false,
    "host": {
      "sections": {"network": {"status": "ok", "age_ms": 5000, "stale": false, "error": null,
        "value": {"state": "connected", "interface_type": "wifi",
                  "addresses": [{"family": 4, "address": "192.168.1.105", "prefix": 24}],
                  "wifi": {"signal_dbm": -76, "link_rate_mbps": 270.0, "band": "5 GHz"}}}},
      "assessment": {"wifi": {"level": "warning", "label": "weak"}},
      "view": {"overall": "warning",
               "summary": ["Wi-Fi weak (-76 dBm)", "CPU 33 %", "Memory 51 % used", "44 °C"],
               "rows": [{"label": "Wi-Fi (wlan0)", "value": "connected, default route, 192.168.1.105/24, -76 dBm (weak), 270 Mbit/s, 5 GHz", "level": "warning"}]}
    }
  }]
}
```

- `status`: `ok`, `pending`, `unsupported` or `unavailable`; `host` is `null`
  unless `ok`. `stale` is true when the web application has not received a
  report for about 30 seconds. Section `age_ms` includes the time since receipt.
- `sections` holds `system`, `cpu`, `memory`, `temperature`, `power`, `disk`,
  `network` and `clock`, each a probe (`status` `ok`, `error`, `pending` or
  `unsupported`, `age_ms`, `stale`, `error`, `value`). One invalid or failing
  section does not affect the others.
- `assessment` gives `{level, label}` (`ok`, `warning`, `problem`, `unknown`) for
  `network`, `wifi`, `memory`, `temperature`, `power` and `clock`. Thresholds:
  Wi-Fi good from -60 dBm, fair to -70, weak below; memory low below 10 %
  available; temperature high from 70 °C and critical from 80 °C; any active
  power or throttling flag is a problem, one that occurred since boot a warning.
- `view` is ready for display: `overall`, a one-line `summary` and detail
  `rows`, all plain text.

`connected_clients` reflects active SSE connections, grouped per browser session (`streams` is the number of open streams, e.g. tabs). `recent_events` is an in-memory rolling history capped at 50 entries.
When available, each connected client includes its cookie-based `session_id` value.

### GET /api/config

Returns the editable zone-configuration payload used by the configuration page.

- Response type: JSON.
- Missing/invalid config returns `config_required: true`, a descriptive `message`,
  and editable defaults (one six-zone controller and six disabled source slots).
  These defaults are not persisted or used to connect to hardware until saved.
- `config_writable` indicates whether a destination path is configured and the
  file may be saved, not an OS permission check; save errors describe
  filesystem/permission failures.
- `read_only` is `null`, or the reason the settings are shown but cannot be
  saved: they were saved by a newer version of the application (a higher
  `schema_version` than this version reads). `config_writable` is then `false`.
  The `schema_version` field of the file is not part of `config`.
- `configuration.load_state` is `missing`, `valid`, `invalid` (not JSON or
  failing validation) or `unreadable`.
- `configuration.revision` is an opaque token for the exact config file bytes
  (or their absence). Send it back as `X-Config-Revision` on `POST /api/config`.
  It is keyed per server process, so a restart invalidates it.
- Responses use `Cache-Control: no-store`.
- `backend_overrides` lists non-empty `RUSSOUND_BACKEND_HOST` and
  `RUSSOUND_BACKEND_PORT` values. Environment overrides take precedence over saved settings.
- `effective_backend` is additive, allowlisted runtime metadata from the actual
  endpoint resolver, also returned by successful saves and `/api/config/state`:
  `mode`, `host` and `port` each contain `value`, `source`
  (`environment`, `saved`, `default`) and `overridden` (true only for an
  environment source). `mode.value` is `tcp` or `serial`. No serial-device,
  credential, CA or arbitrary environment paths are included in this metadata.
  `configured` is false while application configuration is missing/invalid;
  otherwise it describes a resolvable endpoint, **not connectivity**.
  Saved configurations without an endpoint retain the loopback TCP default.
- The configuration page displays the effective backend mode, host and port
  in their single corresponding fields. Environment and default sources have
  inline badges; config-file badges are hidden. A paragraph below the fields
  provides their accessible explanation. Environment-controlled values are
  read-only; the unoverridden TCP field remains editable when the saved
  endpoint is TCP.
  Saving other fields does not copy an environment value into the saved config.
  If an environment override forces TCP over a saved serial endpoint, the
  serial endpoint is preserved and the effective TCP controls remain read-only.
  An incomplete saved TCP endpoint is inactive; the editor displays runtime
  defaults and retains that endpoint on unrelated saves. Changing the poll
  interval requires completing the saved endpoint first.
- CLI options do not override the backend endpoint fields. `--config` selects
  which config file is loaded; it does not supply a backend host or port.
  Other file-only editor settings keep their existing presentation. The
  legacy `backend_overrides` response field remains for API compatibility;
  the editor uses `effective_backend` as the source of truth.
- Host and port overrides are independent. Either selects TCP over a saved
  serial device; a port-only serial override uses default host `127.0.0.1`.
  Blank/whitespace overrides are unset. Malformed or out-of-range nonblank
  ports now fail startup explicitly instead of being logged and ignored.
  TCP ports must contain 1-5 decimal ASCII digits and be in `1..65535`.
- Read `/api/config/state.backend_status` for recorded backend connectivity independently of configuration validity.

Response shape:

```json
{
  "config": {
    "controllers": [{"id": 1, "zone_count": 6}],
    "zones": [{"name": "Living Room", "controller": 1, "zone": 1, "keypad_id": 1, "visible": true}],
    "inputs": [{"id": 1, "name": "Radio"}],
    "shortcuts": []
  },
  "config_required": false,
  "zone_slots": [
    {"controller": 1, "zone": 1, "keypad_id": 1, "enabled": true, "visible": true, "name": "Living Room"},
    {"controller": 1, "zone": 2, "keypad_id": 1, "enabled": false, "visible": true, "name": "Controller 1 Zone 2"}
  ],
  "source_slots": [
    {"id": 1, "name": "Radio"},
    {"id": 2, "name": "TV"}
  ]
}
```

`zone_slots` is derived from `controllers[].zone_count`, so the editor only exposes valid hardware slots.
`keypad_id` identifies the zone keypad (`1..6`) and defaults to `1` when omitted.
`source_slots` is derived from `inputs` and allows renaming source display names without changing source ids.

### POST /api/system/power

Sets system power for all zones.

- Returns the updated Rooms snapshot.
- System Off sends addressed power-off commands to every zone in each configured
  controller's scope, including zones hidden from the overview. Without controller
  scope it retains the broadcast fallback. Backend write failures return `502`
  rather than persisting or broadcasting a successful power change.

Request body:

```json
{ "power": true }
```

### POST /api/source

Sets one shared source for all zones.

- Returns the updated Rooms snapshot.

Request body:

```json
{ "source": 1 }
```

`source` must be a numeric input id (starting at 1) present in `state.inputs`.

### POST /api/shortcuts/{shortcutId}/activate

Activates a shortcut from `config.shortcuts` by id.

- Returns the updated Rooms snapshot.
- No request body is required, but the request must still be sent with `Content-Type: application/json`.
- If the shortcut id is unknown, state is unchanged and the current view payload is still returned.

Shortcut targets now use physical Russound addresses:

```json
{
  "id": "party",
  "name": "Party",
  "zone_addresses": [
    { "controller": 1, "zone": 1 },
    { "controller": 2, "zone": 1 }
  ],
  "source": 1
}
```

### POST /api/config

Creates or updates the backend, controller topology, zones, and sources, and persists the configuration.

**Administrator only** once an administrator password exists on the installation:
it needs the session cookie and the `X-CSRF-Token` header (`401 unauthenticated`
or `403 csrf` otherwise, before anything else is checked). Without a password
(first setup) it stays open, so an installation can still be set up. Reading
(`GET /api/config`) is always open; the page shows guests a read-only view.

The optional `shortcuts` array replaces the saved shortcuts (`[]` deletes all).
Each shortcut needs a unique non-empty string `id`, a non-empty `name`, an enabled
numeric `source`, and at least one unique enabled target in `zone_addresses`
(`{"controller": 1, "zone": 1}`). Invalid references return `400` before saving.
Omitting `shortcuts` preserves the existing shortcuts, pruning removed zone targets.

- Returns the updated config-editor payload, including the new
  `configuration.revision`.
- Requires the `X-Config-Revision` header with `configuration.revision` from
  `GET /api/config`; every save is conditional:
  - Header missing: `428` with `code: "config_precondition_required"`.
  - Config file changed since it was loaded (another tab, device or a file
    edit): `409` with `code: "config_conflict"`.
  - Settings saved by a newer application version (see `read_only` above):
    `409` with `code: "config_read_only"`.
  - All three errors include `save_outcome: "not-saved"` and the usual `error` text, and
    write nothing. Reload with `GET /api/config` and reapply the changes; there is
    no force option or wildcard revision.
- Config and state files are replaced atomically: the new file is synced before
  the rename and the directory after it, and existing file permissions are kept.
- Rejects invalid controller/zone slots with `400 Bad Request`.
- Only slots within each controller's configured `zone_count` can be enabled, so the frontend cannot create more zones than the controller supports.
- Initial setup requires `backend` and a non-empty `controllers` list. They are
  optional when updating an existing valid configuration.
- `backend` accepts TCP `host`/`port` or serial `device`/`baud`. Controller ids and
  zone counts are integers from `1` to `6`; TCP ports are from `1` to `65535`.
- `backend.poll_interval_seconds` is a finite number of at least `1` second
  (default `2`). Fractional seconds are supported; saves apply it to the watcher immediately.
- A changed `backend.device` must be a serial device path: `/dev/tty*`,
  `/dev/serial/by-id/*`, `/dev/serial/by-path/*` or macOS `/dev/cu.*`. A device
  already saved in the config file may be sent back unchanged.
- Other backend fields, such as `protocol_audit_log_file`, are administrator-owned
  file paths. The API accepts them only when absent or equal to the saved value,
  and otherwise returns `400`; change them in the config file.
- Saves perform no hardware I/O. Endpoint or protocol-audit-log changes detach
  the old connection and reconnect through the watcher. Other edits keep the
  connection and recorded health, updating controller scope and poll interval in
  place; environment overrides still apply.
- Replacing an invalid config preserves a sibling `.invalid-*.bak` copy.
- Filesystem failures return `500` with an actionable JSON `error`; writable config/data directories are required.

Request body:

```json
{
  "backend": {"host": "russound-ser2net", "port": 6666},
  "controllers": [{"id": 1, "zone_count": 6}],
  "zone_slots": [
    {"controller": 1, "zone": 1, "enabled": true, "visible": true, "name": "Living Room"},
    {"controller": 1, "zone": 2, "enabled": false, "visible": true, "name": "Controller 1 Zone 2"}
  ],
  "source_slots": [
    {"id": 1, "name": "Radio", "enabled": true},
    {"id": 2, "name": "Television", "enabled": true}
  ]
}
```

`source_slots` is optional; each supplied entry needs an integer id from `1` to `6`,
a string name, and a boolean `enabled`. New source ids can be enabled during setup.

### Backup and restore

[Backup and restore](../docs/plans/general_open_backup-and-restore.md). A backup
file (`.musicpi-backup`) is a zip archive with `manifest.json` (format, version,
time, the Pi's name, the installation ID and each member's size and SHA-256),
`config.json` (the saved configuration with its `schema_version`),
`stations.json` (per playback agent: favorites and each output's station, no
stream URLs) and `settings.json` (the release channel). It holds no password
hash, key, token, Wi-Fi password or zone state.

All routes need the administrator session and, for POST, the CSRF token; while
no administrator password exists yet (first setup), they are open like
`POST /api/config`.

- `GET /api/admin/backup` downloads a backup of the current installation as an
  attachment. `409 invalid_backup` while there is no configuration. The
  download is recorded with the configuration revision.
- `GET /api/admin/backup/status` returns `{available, last_download_at,
  changed_since_download, safety_copy}`; `safety_copy` is `null` or
  `{created_at, valid}`.
- `POST /api/admin/backup/check` with `{"file": "<base64 of the file>"}` (at
  most 1 MiB decoded) checks the whole file and writes nothing. A damaged,
  foreign or incomplete file answers `400 invalid_backup`, one made by a newer
  version `400 newer`, each with a message to show. On success:

  ```json
  {
    "api_version": 1,
    "token": "<opaque, valid 30 minutes for this session>",
    "summary": {"name": "musicpi", "created_at": "2026-12-08T10:00:00Z", "rooms": ["Living Room"],
                "sources": ["Radio"], "shortcuts": [], "controllers": [1], "channel": "stable",
                "favorites": 3, "stations": [{"agent_id": "musicpi", "output_id": "radio1", "label": "Radio 1",
                "station": "Hitradio Ö3"}], "installation_id": "…", "software_version": "1.0.0"},
    "identity": {"backup": "…", "current": "…", "differs": true},
    "changes": ["5 rooms instead of 6"],
    "stations": {"agents": [...]},
    "editor": {"...": "the GET /api/config payload, showing the backup's configuration"}
  }
  ```

  `editor` keeps the saved file's `configuration.revision` and
  `config_required`, so the restore stays a conditional save.
- `GET /api/admin/backup/safety-copy` downloads the safety copy written before
  the last restore on an installed Pi (`404` when there is none);
  `POST /api/admin/backup/safety-copy/check` (body `{}`) checks it like an
  upload, which is how "Undo the last restore" starts.

**Restoring** is a configuration save: `POST /api/config` with the editor's
payload, `X-Config-Revision`, and additionally `X-Restore-Token` (from the check)
and, when `identity.differs`, `X-Restore-Identity: backup` (this Pi replaces the
one in the backup and takes its installation ID) or `keep`. The payload is
applied to the backup's configuration instead of the saved one, so fields the
editor does not show come from the backup. On an installed Pi the save needs the
password entered within the last few minutes (`403 reauthenticate`). In this
order, before the configuration is written: the safety copy of the current state
(failure: `500`, nothing restored), the release channel and the installation ID
through the updater. The response is the usual editor payload plus
`restore: {safety_copy, channel, installation_id, notes}`; `notes` lists what
could not be changed. A token from another session or an expired one answers
`409 invalid_backup`. Stations are not part of the save: the page sends them to
the playback agents afterwards, as the guided setup does.

### POST /api/controller/{controllerId}/zone/{zoneNumber}/power

Sets power for a single zone.

- Returns the updated Rooms snapshot.

Request body:

```json
{ "power": true }
```

`controllerId` and `zoneNumber` identify the physical Russound zone address.

### POST /api/controller/{controllerId}/zone/{zoneNumber}/source

Sets source for a single zone.

- Returns the updated Rooms snapshot.

Request body:

```json
{ "source": 2 }
```

`source` must be a numeric input id present in `state.inputs`.

### POST /api/controller/{controllerId}/zone/{zoneNumber}/volume

Sets volume for a single zone.

- Returns the updated Rooms snapshot.

Request body:

```json
{ "volume": 45 }
```

Volume is clamped to the range `0..100`.

### POST /api/controller/{controllerId}/zone/{zoneNumber}/bass

Sets bass for a single zone.

- Returns the updated Rooms snapshot.

Request body:

```json
{ "bass": -2 }
```

Bass is normalized to the range `-10..10`.

### POST /api/controller/{controllerId}/zone/{zoneNumber}/treble

Sets treble for a single zone.

- Returns the updated Rooms snapshot.

Request body:

```json
{ "treble": 3 }
```

Treble is normalized to the range `-10..10`.

### POST /api/controller/{controllerId}/zone/{zoneNumber}/loudness

Sets loudness for a single zone.

- Returns the updated Rooms snapshot.

Request body:

```json
{ "loudness": true }
```

### POST /api/controller/{controllerId}/zone/{zoneNumber}/balance

Sets balance for a single zone.

- Returns the updated Rooms snapshot.

Request body:

```json
{ "balance": -2 }
```

Balance is normalized to the range `-10..10`.

## Pages and static files

- `GET /` and `GET /index.html` serve the dashboard page.
- `GET /config` serves the configuration editor.
- `GET /system` serves the System page (updates, backup and restore, the Pi, status, clients and events).
- `GET /static/*` serves frontend assets (JS/CSS).

## Server startup

The web server is started from `web/russound_server.py`.

Supported command-line options:

- `--host`: bind address, default `0.0.0.0`
- `--port`: TCP port, default `8000`
- `--config`: path to the Russound web configuration JSON file
- `--state`: path to the persisted state JSON file, default `web/russound_state.json`

Example:

```bash
python web/russound_server.py \
  --host 0.0.0.0 \
  --port 8000 \
  --config web/russound_config.json \
  --state web/russound_state.json
```

## Deployment and security notes

- The current server uses HTTP, not HTTPS. For non-local deployments, place it behind a TLS-terminating reverse proxy if transport encryption is required.
- There is no user authentication; state-changing requests are protected against cross-site requests (see "Request protection"). Anyone who can reach the web port can control the system.
- The status API and System page expose client IP addresses and recent frontend-triggered actions; restrict access accordingly when deploying outside a trusted network.

## Config reference

Use `web/config_example.json` as the canonical config template and field reference.
