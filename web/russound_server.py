from __future__ import annotations

import argparse
from collections import deque
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
import importlib
import json
import logging
import os
from pathlib import Path
from queue import Empty, Queue
import secrets
import signal
import socket
import sys
import threading
import time
from types import FrameType
from typing import Any, Generator, cast

from flask import Flask, Response, abort, jsonify, redirect, request, send_from_directory, stream_with_context
from werkzeug.middleware.proxy_fix import ProxyFix

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from web.config_types import backend_endpoint_metadata, coerce_russound_config, env_port, env_str, resolve_backend_endpoint, resolve_backend_poll_interval_seconds, resolve_backend_protocol_audit_log_file
from web.russound_backend import RussoundBackend
from web.russound_controller import ConfigConflictError, RussoundController
from web.russound_state import RussoundState
from web import status_overview
from web.update_status import UpdateChecker
from web import admin_auth
from web.admin_auth import AdminAuth
from web.updater_client import UpdaterClient, UpdaterRefused, UpdaterUnavailable
from web.backup_service import BackupService, pi_name
from web.installation_backup import BackupError, NewerBackupError
from web.host_status import snapshot_view, validate_host_response
from web.russound_controller import backend_status_kind
from web.playback_status import PlaybackAgentConfig, PlaybackCommandError, PlaybackStatusClient
from web.input_playback import input_stations, resolve_input_names
from mpdrussoundpi.common import dataschema
from mpdrussoundpi.common.tunein import TuneInCatalog, TuneInError
from mpdrussoundpi.common.runtimelogging import SafeFormatter, configure_console

WEB_ROOT = Path(__file__).resolve().parent
WEB_STATIC = WEB_ROOT / "static"

SESSION_COOKIE_NAME = "russound_session_id"
# Public facts of the HTTPS proxy certificate (tool/web_tls.py), mounted read-only; absent without HTTPS.
DEFAULT_WEB_TLS_STATUS_FILE = "/run/web-tls/status.json"
SESSION_COOKIE_MAX_AGE_SECONDS = 60 * 60 * 24 * 30
SAFE_HTTP_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
# Streams are closed periodically so a dead client cannot pin a worker thread indefinitely.
EVENT_STREAM_MAX_SECONDS = 300.0
EVENT_STREAM_PING_SECONDS = 15.0
EVENT_STREAM_RETRY_MS = 2000
EVENT_QUEUE_MAXSIZE = 8
# Worker threads always kept free for page loads and API calls.
RESERVED_REQUEST_THREADS = 4
# Carries the opaque revision from GET /api/config back on save.
CONFIG_REVISION_HEADER = "X-Config-Revision"
DEFAULT_WAITRESS_THREADS = 24
DEFAULT_TCP_USER_TIMEOUT_SECONDS = 30
MAX_TCP_USER_TIMEOUT_SECONDS = (2**31 - 1) // 1000
BACKEND_CHANGE_POLL_INTERVAL_SECONDS = 2.0
# Gives the controller time to apply a keypad action and coalesces bursts of key presses.
ZONE_REFRESH_DEBOUNCE_SECONDS = 0.5
# Upper bound for how long a dropped gateway connection stays unnoticed by the watcher.
UPDATE_LISTENER_CHECK_SECONDS = 5.0
MAX_RECONNECT_DELAY_SECONDS = 60.0
SHUTDOWN_POLL_SECONDS = 0.5
SETUP_SHUTDOWN_REVIEW_SECONDS = 10.0
BACKGROUND_SHUTDOWN_SECONDS = 10.0


class RussoundRequestHandler:
    """Compatibility helpers retained for unit tests and route validation."""

    headers: dict[str, str]

    def _read_bool_field(self, payload: dict[str, Any], field_name: str) -> bool | None:
        value = payload.get(field_name)
        if isinstance(value, bool):
            return value
        return None

    def read_bool_field(self, payload: dict[str, Any], field_name: str) -> bool | None:
        return self._read_bool_field(payload, field_name)

    def _read_int_field(self, payload: dict[str, Any], field_name: str) -> int | None:
        value = payload.get(field_name)
        if isinstance(value, bool):
            return None
        if isinstance(value, int):
            return value
        return None

    def read_int_field(self, payload: dict[str, Any], field_name: str) -> int | None:
        return self._read_int_field(payload, field_name)

    def _read_zone_setting_value(self, payload: dict[str, Any], action: str) -> Any | None:
        if action in {"power", "loudness"}:
            return self._read_bool_field(payload, action)
        if action in {"source", "volume", "turn_on_volume", "bass", "treble", "balance"}:
            return self._read_int_field(payload, action)
        return None

    def read_zone_setting_value(self, payload: dict[str, Any], action: str) -> Any | None:
        return self._read_zone_setting_value(payload, action)

    def _state_has_zone_address(self, state: dict[str, Any] | RussoundState, controller_id: int, zone_number: int) -> bool:
        if isinstance(state, RussoundState):
            return state.has_zone_address(controller_id, zone_number)
        return any(
            int(zone.get("controller", 0)) == controller_id and int(zone.get("zone", 0)) == zone_number
            for zone in state.get("zones", [])
        )

    def _state_has_zone_addresses(self, state: dict[str, Any] | RussoundState, zone_addresses: list[tuple[int, int]]) -> bool:
        if isinstance(state, RussoundState):
            return state.has_zone_addresses(zone_addresses)
        known_zone_addresses = {
            (int(zone.get("controller", 0)), int(zone.get("zone", 0)))
            for zone in state.get("zones", [])
        }
        return all(zone_address in known_zone_addresses for zone_address in zone_addresses)

    def _state_has_input(self, state: dict[str, Any] | RussoundState, source_id: Any) -> bool:
        if isinstance(state, RussoundState):
            return state.has_input(source_id)
        return any(input_item.get("id") == source_id for input_item in state.get("inputs", []))

    def _match_controller_zone_route(self, path: str) -> tuple[int, int, str] | None:
        parts = [part for part in path.split("/") if part]
        if len(parts) != 6 or parts[0] != "api" or parts[1] != "controller" or parts[3] != "zone":
            return None
        try:
            controller_id = int(parts[2])
            zone_number = int(parts[4])
        except ValueError:
            return None
        action = parts[5]
        if action not in {"power", "source", "volume", "bass", "treble", "loudness", "balance", "turn_on_volume"}:
            return None
        return controller_id, zone_number, action


def _hostname(host: str) -> str:
    """Strip the port from a Host header value (IPv6 literals keep their address)."""
    host = host.strip().lower()
    if host.startswith("["):
        return host[1:host.find("]")] if "]" in host else host
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


def _split_env_list(name: str) -> list[str]:
    return [item.strip() for item in (env_str(name) or "").split(",") if item.strip()]


def _connection_socket_options(tcp_user_timeout_seconds: int) -> list[tuple[int, int, int]]:
    """Socket options waitress applies to each accepted client connection."""
    options = [(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)]
    tcp_user_timeout = getattr(socket, "TCP_USER_TIMEOUT", None)
    if tcp_user_timeout is not None and tcp_user_timeout_seconds > 0:
        # Drops connections whose sent data stays unacknowledged, e.g. sleeping phones holding an SSE stream.
        options.append((socket.IPPROTO_TCP, tcp_user_timeout, tcp_user_timeout_seconds * 1000))
    return options


# Host facts from the updater (installer plan, H1): same cadence and staleness as the agent poll.
UPDATER_HOST_POLL_SECONDS = 10.0
# The installation ID (docs/plans/general_open_app-finds-its-pi.md) changes only with a restore, which
# updates the cache itself; the poll only catches up after the updater was unreachable.
RESTORE_TOKEN_HEADER = "X-Restore-Token"
RESTORE_IDENTITY_HEADER = "X-Restore-Identity"
INSTALLATION_ID_POLL_SECONDS = 600.0
INSTALLATION_ID_RETRY_SECONDS = 30.0
UPDATER_HOST_STALE_SECONDS = UPDATER_HOST_POLL_SECONDS * 3


class RussoundHTTPServer:
    def __init__(
        self,
        config_path: str | Path | None,
        state_path: str | Path | None,
        allowed_hosts: list[str] | None = None,
        allowed_origins: list[str] | None = None,
        trusted_proxy_count: int = 0,
        max_event_streams: int | None = None,
        playback_clients: list[PlaybackStatusClient] | None = None,
        update_checker: UpdateChecker | None = None,
        admin: AdminAuth | None = None,
        updater: UpdaterClient | None = None,
        require_https_login: bool = False,
        web_tls_status_file: str | Path | None = None,
    ) -> None:
        self.config_path = config_path
        self.state_path = state_path
        # Empty means any Host is accepted; set it to block DNS-rebinding attacks.
        self._allowed_hosts = {_hostname(host) for host in allowed_hosts or []}
        self._allowed_origins = {origin.rstrip("/").lower() for origin in allowed_origins or []}
        # With HTTPS in front (docs/documentation/web-ui-https.md) the password is never accepted over plain HTTP.
        # request.is_secure comes from the trusted proxy's X-Forwarded-Proto, so this needs a listener that
        # only the proxy can reach (RUSSOUND_TRUSTED_PROXY_COUNT on a loopback publish address).
        self._require_https_login = require_https_login
        self._web_tls_status_file = Path(web_tls_status_file) if web_tls_status_file else None
        # Bumped whenever the published state changes or is broadcast; the epoch lets clients detect restarts.
        self.state_revision = 0
        self.state_epoch = secrets.token_hex(8)
        self.state_lock = threading.Lock()
        self._state_payload_lock = threading.Lock()
        self._event_clients: dict[int, dict[str, Any]] = {}
        # None means unlimited until run() derives a limit from the worker thread count.
        self._max_event_streams = max_event_streams
        self._event_stream_max_seconds = EVENT_STREAM_MAX_SECONDS
        self.controller = RussoundController(config_path, state_path)
        # Backups and restores (docs/plans/general_open_backup-and-restore.md): the safety copy and the
        # download record live next to the state, in the data directory.
        self.backups = BackupService(Path(state_path).parent / "backups" if state_path else None)
        self._state_payload = self.controller.build_view_payload(refresh_backend=False)
        self._event_clients_lock = threading.Lock()
        self._event_client_id = 0
        self._event_history: deque[dict[str, Any]] = deque(maxlen=50)
        self._event_history_lock = threading.Lock()
        self.playback_revision = 0
        # What the inputs showed at the last playback change; see broadcast_playback_change. Empty at the
        # start, so the agent's first report with stations is a change too: a client may already show the
        # inputs' own names.
        self._input_stations: tuple[Any, ...] = ()
        self._input_stations_lock = threading.Lock()
        self._started_monotonic = time.monotonic()
        log_file = env_str("RUSSOUND_LOG_FILE")
        self.updater = updater or UpdaterClient()
        # Host facts from the updater (installer plan, H1), refreshed in the background.
        self._updater_host: dict[str, Any] = {"status": "pending", "error": None, "last_success_at": None,
                                              "host": None, "received": None}
        self._updater_host_lock = threading.Lock()
        self._updater_host_thread: threading.Thread | None = None
        self._installation_id: str | None = None
        self._installation_id_thread: threading.Thread | None = None
        self._updates = update_checker or UpdateChecker(channel_source=self._chosen_channel)
        state_dir = Path(state_path).expanduser().resolve().parent if state_path else None
        self.admin = admin or AdminAuth(
            env_str("RUSSOUND_ADMIN_PASSWORD_FILE") or admin_auth.DEFAULT_PASSWORD_FILE,
            state_dir / "admin-lockout.json" if state_dir else None,
            audit_file=Path(log_file).parent / "admin-audit.log" if log_file else None,
            # A password changed on the page lives next to the state (writable /data in the
            # container); the deployment's secrets file stays read-only and is the fallback.
            override_file=env_str("RUSSOUND_ADMIN_PASSWORD_OVERRIDE_FILE")
            or (state_dir / admin_auth.OVERRIDE_FILE_NAME if state_dir else None),
        )
        playback_configs = PlaybackAgentConfig.from_environment() if playback_clients is None else None
        self._playback_clients = playback_clients or [
            PlaybackStatusClient(config, self.broadcast_playback_change)
            for config in (playback_configs or ())
        ]
        self._tunein = TuneInCatalog()
        for client in self._playback_clients:
            client.set_on_change_callback(self.broadcast_playback_change)
        self._backend_watcher_lock = threading.Lock()
        self._backend_watcher_started = False
        self._backend_watcher_thread: threading.Thread | None = None
        self._shutdown_requested = threading.Event()
        self._closed = False
        self._event_backend: RussoundBackend | None = None
        self._event_backend_lock = threading.Lock()
        self._backend_reconfiguring = threading.Event()
        self._backend_generation = 0
        self._backend_poll_interval_seconds = BACKEND_CHANGE_POLL_INTERVAL_SECONDS
        self._zone_refresh_requested = threading.Event()
        self._full_poll_requested = threading.Event()
        self._next_reconnect_at = 0.0
        self._reconnect_delay_seconds = UPDATE_LISTENER_CHECK_SECONDS
        self._last_listener_error: str | None = None
        self._zone_refresh_lock = threading.Lock()
        self._zone_refresh_addresses: set[tuple[int, int]] = set()
        self._helpers = RussoundRequestHandler()
        self.app = self._build_flask_app()
        self._trusted_proxy_count = trusted_proxy_count
        if trusted_proxy_count > 0:
            self.app.wsgi_app = ProxyFix(  # type: ignore[method-assign]
                self.app.wsgi_app,
                x_for=trusted_proxy_count,
                x_proto=trusted_proxy_count,
                x_host=trusted_proxy_count,
                x_port=trusted_proxy_count,
            )

    def _build_flask_app(self) -> Flask:
        app = Flask(__name__)

        @app.before_request
        def _guard_requests():
            if self._shutdown_requested.is_set():
                return jsonify({"error": "Server is shutting down"}), 503
            if self._allowed_hosts and _hostname(request.host) not in self._allowed_hosts:
                logging.warning("Rejected request with untrusted Host header %r from %s", request.host, request.remote_addr)
                return jsonify({"error": "Host not allowed"}), 400
            if not request.path.startswith("/api/"):
                return None
            logging.getLogger(__name__).debug(
                "API request method=%s path=%s host=%s session_id=%s",
                request.method,
                request.path,
                request.remote_addr or "unknown",
                self._get_or_create_session_id(),
            )
            if request.method in SAFE_HTTP_METHODS:
                return None
            if not self._is_same_origin_request():
                logging.warning(
                    "Rejected cross-site API request path=%s origin=%s sec-fetch-site=%s host=%s",
                    request.path,
                    request.headers.get("Origin"),
                    request.headers.get("Sec-Fetch-Site"),
                    request.remote_addr,
                )
                return jsonify({"error": "Cross-site request rejected"}), 403
            if not request.is_json:
                return jsonify({"error": "Content-Type must be application/json"}), 415
            return None

        @app.after_request
        def _set_session_cookie(response: Response) -> Response:
            return self._ensure_session_cookie(response)

        # Without a configuration every page leads to the guided setup (owner's decision
        # 2026-11-29; /config does it in config_setup.js). An invalid file is repaired on /config.
        def page(name: str) -> Response:
            if self.controller.setup_required():
                return self._no_store(redirect("/setup", code=302))
            return send_from_directory(WEB_STATIC, name)

        @app.get("/")
        @app.get("/index.html")
        def index():
            return page("index.html")

        @app.get("/playback")
        def playback_page():
            return page("playback.html")

        # Updates, backup and restore, the Pi and its status (renamed from "Status", 2026-12-08).
        @app.get("/system")
        def system_page():
            return page("status.html")

        @app.get("/config")
        def config_page():
            return send_from_directory(WEB_STATIC, "config.html")

        # The guided setup: the configuration page in setup mode (config_setup.js).
        @app.get("/setup")
        def setup_page():
            return send_from_directory(WEB_STATIC, "config.html")

        @app.get("/api/rooms")
        def api_rooms():
            return jsonify(self._rooms_view(self._read_state_payload()))

        @app.get("/api/config/state")
        def api_config_state():
            return jsonify(self._config_state_view(self._read_state_payload()))

        @app.get("/api/playback")
        def api_playback():
            return jsonify(self._read_playback_snapshot())

        @app.errorhandler(PlaybackCommandError)
        def playback_command_error(error: PlaybackCommandError):
            logging.warning("Playback operation request failed: %s", error.code)
            return jsonify(api_version=1, error={
                "code": error.code, "message": error.message, "retryable": error.status in (429, 503),
            }), error.status

        @app.get("/api/playback/catalogs/tunein/search")
        def api_tunein_search():
            try:
                stations = self._tunein.search(request.args.get("q"))
            except ValueError:
                raise PlaybackCommandError("invalid_request", "Enter a TuneIn station search of 2 to 80 characters.", 400) from None
            except TuneInError:
                raise PlaybackCommandError("catalog_unavailable", "TuneIn station search is unavailable; try again later.", 503) from None
            return jsonify(api_version=1, provider="tunein", stations=stations)

        def playback_client(agent_id: str) -> PlaybackStatusClient:
            client = next((item for item in self._playback_clients if item.agent_id == agent_id), None)
            if client is None:
                raise PlaybackCommandError("agent_not_found", "Playback agent is not configured.", 404)
            return client

        @app.post("/api/playback/agents/<agent_id>/outputs/<output_id>/operations")
        def api_playback_submit(agent_id: str, output_id: str):
            if request.content_length is None or request.content_length > 2048:
                raise PlaybackCommandError("invalid_request", "A bounded JSON operation body is required.", 400)
            return jsonify(playback_client(agent_id).submit_operation(output_id, request.get_json(silent=True))), 202

        @app.post("/api/playback/agents/<agent_id>/favorites/operations")
        def api_playback_favorites_submit(agent_id: str):
            if request.content_length is None or request.content_length > 2048:
                raise PlaybackCommandError("invalid_request", "A bounded JSON operation body is required.", 400)
            return jsonify(playback_client(agent_id).submit_favorites_operation(request.get_json(silent=True))), 202

        @app.get("/api/playback/agents/<agent_id>/operations/<operation_id>")
        def api_playback_operation(agent_id: str, operation_id: str):
            return jsonify(playback_client(agent_id).get_operation(operation_id))

        @app.get("/api/playback/health")
        def api_playback_health():
            snapshot = self._read_playback_snapshot()
            agents = snapshot["agents"]
            status = "disabled" if not agents else "ok" if all(agent["status"] == "ok" for agent in agents) else "unavailable"
            return jsonify({
                "api_version": 1,
                "configured": snapshot["configured"],
                "status": status,
                "revision": snapshot["revision"],
                "agents": [
                    {"agent_id": agent["agent_id"], "status": agent["status"], "error": agent["error"]}
                    for agent in agents
                ],
            })

        @app.get("/api/playback/agents/<agent_id>/outputs/<output_id>")
        def api_playback_output(agent_id: str, output_id: str):
            snapshot = self._read_playback_snapshot()
            agents: list[dict[str, Any]] = snapshot["agents"]
            agent = next((item for item in agents if item["agent_id"] == agent_id), None)
            if agent is None:
                return jsonify({"error": "Playback integration is not configured"}), 404
            agent_snapshot = agent.get("snapshot")
            if not isinstance(agent_snapshot, dict):
                return jsonify({"error": "Playback output not found"}), 404
            agent_snapshot = cast(dict[str, Any], agent_snapshot)
            outputs = agent_snapshot.get("outputs")
            if not isinstance(outputs, list):
                return jsonify({"error": "Playback output not found"}), 404
            output_candidates: list[Any] = cast(list[Any], outputs)
            for output in output_candidates:
                if isinstance(output, dict):
                    output_payload: dict[str, Any] = cast(dict[str, Any], output)
                    if output_payload.get("id") != output_id:
                        continue
                    return jsonify({
                        "api_version": 1,
                        "agent_id": agent["agent_id"],
                        "status": agent["status"],
                        "output": output_payload,
                    })
            return jsonify({"error": "Playback output not found"}), 404

        @app.get("/api/config")
        def api_config():
            with self.state_lock:
                payload = self.controller.build_config_editor_payload()
            payload = self._with_playback_editor(payload)
            return self._no_store(jsonify(payload))

        @app.get("/api/status")
        def api_status():
            return jsonify(self.build_status_payload())

        @app.get("/api/status/clients")
        def api_status_clients():
            return jsonify(self.build_client_status_payload())

        @app.get("/api/status/history")
        def api_status_history():
            return jsonify(self.build_history_status_payload())

        @app.get("/api/status/host")
        def api_status_host():
            return jsonify(self.build_host_status_payload())

        @app.get("/api/status/overview")
        def api_status_overview():
            return self._no_store(jsonify(self.build_overview_payload()))

        # Administrator login. These routes never record frontend events, and the
        # password is never logged; see web/admin_auth.py.
        @app.get("/api/admin/session")
        def api_admin_session():
            return self._no_store(jsonify({**self.admin.describe(request.cookies.get(admin_auth.COOKIE_NAME)),
                                           **self._transport()}))

        @app.post("/api/admin/login")
        def api_admin_login():
            if self._https_required():
                return self._https_refusal()
            password = self._read_json_body().get("password")
            result, session_id, retry = self.admin.login(password, self._request_ip())
            if result == "ok" and session_id is not None:
                response = self._no_store(jsonify(self.admin.describe(session_id)))
                response.set_cookie(admin_auth.COOKIE_NAME, session_id, max_age=admin_auth.ABSOLUTE_SECONDS,
                                    path="/api/", httponly=True, samesite="Strict", secure=request.is_secure)
                return response
            return self._admin_failure(result, retry)

        @app.post("/api/admin/logout")
        def api_admin_logout():
            denied = self.admin_required()
            if denied is not None:
                return denied
            self.admin.logout(request.cookies.get(admin_auth.COOKIE_NAME), self._request_ip())
            response = self._no_store(jsonify({"api_version": 1, "authenticated": False}))
            response.delete_cookie(admin_auth.COOKIE_NAME, path="/api/", samesite="Strict", secure=request.is_secure)
            return response

        @app.post("/api/admin/extend")
        def api_admin_extend():
            # "Extend" in the administrator strip: an administrator request is activity, so the
            # session's idle time starts again. Needs the session and its CSRF token, no password.
            denied = self.admin_required()
            if denied is not None:
                return denied
            return self._no_store(jsonify({**self.admin.describe(request.cookies.get(admin_auth.COOKIE_NAME)),
                                           **self._transport()}))

        @app.post("/api/admin/password")
        def api_admin_password():
            # Changing the password: the session and its token, plus the current password in the body.
            if self._https_required():
                return self._https_refusal()
            denied = self.admin_required()
            if denied is not None:
                return denied
            body = self._read_json_body()
            result, retry = self.admin.change_password(request.cookies.get(admin_auth.COOKIE_NAME),
                                                       body.get("current_password"), body.get("new_password"),
                                                       self._request_ip(), allow_short=body.get("allow_short") is True)
            if result == "ok":
                return self._no_store(jsonify({**self.admin.describe(request.cookies.get(admin_auth.COOKIE_NAME)),
                                               **self._transport()}))
            if result in ("weak", "not_changeable"):
                message = (f"Use between {admin_auth.MIN_PASSWORD_LENGTH} and {admin_auth.MAX_PASSWORD_LENGTH} characters, "
                           f"or {admin_auth.MIN_SHORT_PASSWORD_LENGTH} or more after accepting the risk of a short password."
                           if result == "weak" else "The password cannot be changed from the page on this installation.")
                response = self._no_store(jsonify({"api_version": 1, "error": {"code": result, "message": message}}))
                response.status_code = 400 if result == "weak" else 409
                return response
            if result == "invalid":
                response = self._no_store(jsonify({"api_version": 1, "error": {
                    "code": "invalid", "message": "The current password is not correct."}}))
                response.status_code = 403
                return response
            return self._admin_failure(result, retry)

        @app.post("/api/admin/initial-password")
        def api_admin_initial_password():
            # The guided setup's first step: only while no administrator password exists.
            if self._https_required():
                return self._https_refusal()
            body = self._read_json_body()
            result, session_id = self.admin.set_initial_password(
                body.get("password"), self._request_ip(), allow_short=body.get("allow_short") is True)
            if result == "ok" and session_id is not None:
                response = self._no_store(jsonify({**self.admin.describe(session_id), **self._transport()}))
                response.set_cookie(admin_auth.COOKIE_NAME, session_id, max_age=admin_auth.ABSOLUTE_SECONDS,
                                    path="/api/", httponly=True, samesite="Strict", secure=request.is_secure)
                return response
            message = {
                "weak": f"Use between {admin_auth.MIN_PASSWORD_LENGTH} and {admin_auth.MAX_PASSWORD_LENGTH} characters, "
                        f"or {admin_auth.MIN_SHORT_PASSWORD_LENGTH} or more after accepting the risk of a short password.",
                "configured": "An administrator password already exists. Sign in instead.",
                "not_changeable": "The password cannot be set from the page on this installation.",
            }[result]
            response = self._no_store(jsonify({"api_version": 1, "error": {"code": result, "message": message}}))
            response.status_code = {"weak": 400, "configured": 409, "not_changeable": 409}[result]
            return response

        @app.post("/api/admin/reauthenticate")
        def api_admin_reauthenticate():
            if self._https_required():
                return self._https_refusal()
            denied = self.admin_required()
            if denied is not None:
                return denied
            session_id = request.cookies.get(admin_auth.COOKIE_NAME)
            result, retry = self.admin.reauthenticate(session_id, self._read_json_body().get("password"), self._request_ip())
            if result == "ok":
                return self._no_store(jsonify(self.admin.describe(session_id)))
            return self._admin_failure(result, retry)

        # Installing updates through the updater service (single-host Docker only).
        @app.get("/api/status/update-operation")
        def api_status_update_operation():
            # The guided update's steps are shown to everyone (read-only); actions need the session.
            def produce() -> dict[str, Any]:
                body = self.updater.status(include_review=False)
                if body.get("configured") is not False:
                    body["capabilities"] = self.updater.capabilities()
                return body
            return self._updater_response(produce)

        @app.get("/api/admin/update")
        def api_admin_update():
            if self.admin.session(request.cookies.get(admin_auth.COOKIE_NAME), touch=False) is None:
                return self._admin_failure("unauthenticated", 0)
            def produce() -> dict[str, Any]:
                body = self.updater.status(include_review=True)
                if body.get("configured") is not False:
                    body["capabilities"] = self.updater.capabilities()
                return body
            return self._updater_response(produce)

        # The guided update (installer A6): which parts changed, the tooling and the audio step.
        # Restores ask for the password again, like the image restore.
        @app.post("/api/admin/update/parts-check")
        def api_admin_update_parts_check():
            return self._updater_action("parts_check", recent=False)

        @app.post("/api/admin/update/tooling-review")
        def api_admin_update_tooling_review():
            return self._updater_action("tooling_review", recent=False)

        @app.post("/api/admin/update/tooling-restore")
        def api_admin_update_tooling_restore():
            return self._updater_action("tooling_restore", recent=True)

        @app.post("/api/admin/update/audio-review")
        def api_admin_update_audio_review():
            return self._updater_action("audio_review", recent=False)

        @app.post("/api/admin/update/audio-restore")
        def api_admin_update_audio_restore():
            return self._updater_action("audio_restore", recent=True, operation=self._read_json_body().get("operation"))

        # Installing an update needs the session, not the password again (decided 2026-11-22);
        # only a restore asks again (docs/plans/web_done_admin-mode-and-protected-settings.md).
        @app.post("/api/admin/update/review")
        def api_admin_update_review():
            return self._updater_action("review", recent=False)

        @app.post("/api/admin/update/approve")
        def api_admin_update_approve():
            body = self._read_json_body()
            return self._updater_action("approve", recent=False,
                                        operation=body.get("operation"), digest=body.get("digest"))

        @app.post("/api/admin/update/cancel")
        def api_admin_update_cancel():
            return self._updater_action("cancel", recent=False, operation=self._read_json_body().get("operation"))

        @app.post("/api/admin/update/restore")
        def api_admin_update_restore():
            return self._updater_action("restore", recent=True, operation=self._read_json_body().get("operation"))

        # Stable releases or development builds (docs/plans/general_done_release-channels.md). The
        # choice changes no software; the check runs again for the new channel.
        @app.post("/api/admin/update/channel")
        def api_admin_update_channel():
            response = self._updater_action("channel", recent=False, channel=self._read_json_body().get("channel"))
            if response.status_code < 300:
                self._updates.request_check(force=True)
            return response

        # Pi system updates through the updater service (docs/plans/general_done_pi-system-updates.md):
        # counts for everyone, packages and actions for the administrator.
        @app.get("/api/status/system-updates")
        def api_status_system_updates():
            return self._updater_response(lambda: self.updater.system_status(include_details=False))

        @app.get("/api/admin/system-updates")
        def api_admin_system_updates():
            if self.admin.session(request.cookies.get(admin_auth.COOKIE_NAME), touch=False) is None:
                return self._admin_failure("unauthenticated", 0)
            return self._updater_response(lambda: self.updater.system_status(include_details=True))

        @app.post("/api/admin/system-updates/<action>")
        def api_admin_system_updates_action(action):
            if action not in ("check", "review", "approve", "cancel"):
                abort(404)
            body = self._read_json_body()
            return self._updater_action("system_" + action, recent=False, kind=body.get("kind"),
                                        operation=body.get("operation"), digest=body.get("digest"))

        # Shutting the Pi down from the guided setup (decided 2026-12-02): a Pi that is not set up
        # has no other way than SSH. Open while neither a configuration nor an administrator
        # password exists, like the first save; otherwise only the administrator. The browser asks
        # for the confirmation; this runs the updater's reviewed shutdown and confirms it.
        @app.post("/api/setup/shutdown")
        def api_setup_shutdown():
            if self.admin.configured() or not self.controller.setup_required():
                denied = self.admin_required()
                if denied is not None:
                    return denied
            return self._setup_shutdown()

        @app.get("/api/status/updates")
        def api_status_updates():
            return self._no_store(jsonify(self._updates.snapshot()))

        @app.post("/api/status/updates/check")
        def api_status_updates_check():
            accepted, retry_after = self._updates.request_check()
            if accepted:
                # "Check now" also compares the tooling and audio parts (installer A6), within the same
                # limit; best effort: an updater without parts or none at all changes nothing here.
                try:
                    if self.updater.configured():
                        self.updater.request({"op": "parts_check"})
                except (UpdaterUnavailable, UpdaterRefused, OSError, ValueError):
                    pass
            body = {"accepted": accepted, "retry_after_seconds": retry_after, "updates": self._updates.snapshot()}
            response = self._no_store(jsonify(body))
            if accepted:
                response.status_code = 202
            elif retry_after:
                response.status_code = 429
                response.headers["Retry-After"] = str(retry_after)
            else:
                response.status_code = 409
            return response

        @app.get("/api/events")
        def api_events():
            return self._serve_events()

        @app.post("/api/config")
        def api_update_config():
            # Saving the configuration is an administrator action. Without an administrator
            # password on this installation (first setup) it stays open, or nobody could set it up.
            if self.admin.configured():
                denied = self.admin_required()
                if denied is not None:
                    return denied
            # Every save is conditional, so no client can overwrite edits it never saw.
            expected_revision = request.headers.get(CONFIG_REVISION_HEADER)
            restore = None
            if request.headers.get(RESTORE_TOKEN_HEADER) is not None and expected_revision is not None:
                restore = self._prepare_restore()
                if isinstance(restore, Response):
                    return restore
            if expected_revision is None:
                message = (f"Configuration saves require the {CONFIG_REVISION_HEADER} header from GET /api/config. "
                           "Reload the page and save again.")
                return self._no_store(jsonify({
                    "error": message, "code": "config_precondition_required", "message": message,
                    "save_outcome": "not-saved",
                })), 428
            payload = self._read_json_body()
            old_backend = None
            try:
                with self.state_lock:
                    previous_config = coerce_russound_config(self.controller.load_config())
                    response_payload = self.controller.update_config_zones(
                        payload=payload, expected_revision=expected_revision,
                        base=restore["backup"].config if restore else None)
                    updated_config = coerce_russound_config(response_payload["config"])
                    reconnect_required = (
                        previous_config is None
                        or resolve_backend_endpoint(previous_config) != resolve_backend_endpoint(updated_config)
                        or resolve_backend_protocol_audit_log_file(previous_config) != resolve_backend_protocol_audit_log_file(updated_config)
                    )
                    with self._event_backend_lock:
                        if reconnect_required:
                            self._backend_reconfiguring.set()
                            old_backend = self._event_backend
                            self._event_backend = None
                            self._backend_generation += 1
                        elif self._event_backend is not None:
                            self._event_backend.config = updated_config
                    if reconnect_required:
                        self.controller.set_shared_backend(None)
                        self._next_reconnect_at = 0.0
                        self._reconnect_delay_seconds = UPDATE_LISTENER_CHECK_SECONDS
                    self._backend_poll_interval_seconds = self._resolve_backend_poll_interval_seconds()
                    self._publish_state_payload_locked()
            except ConfigConflictError as exc:
                return self._no_store(jsonify({
                    "error": str(exc), "code": "config_conflict", "message": str(exc), "save_outcome": "not-saved",
                })), 409
            except dataschema.NewerSchemaError as exc:
                return self._no_store(jsonify({
                    "error": str(exc), "code": "config_read_only", "message": str(exc), "save_outcome": "not-saved",
                })), 409
            except ValueError as exc:
                return jsonify({"error": str(exc)}), 400
            except OSError as exc:
                return jsonify({"error": f"Cannot save configuration or state. Check writable config/data volumes and permissions: {exc}"}), 500
            try:
                if old_backend is not None:
                    old_backend.close()
            finally:
                self._backend_reconfiguring.clear()
            self._full_poll_requested.set()
            self._zone_refresh_requested.set()
            self.record_frontend_event(self._request_ip(), request.path, payload)
            self.broadcast_state_change()
            if restore:
                self.backups.finish(restore["token"])
                logging.getLogger("russound.audit").warning(
                    "admin restore client=%s session=%s", self._request_ip()[:64], restore["session"])
                response_payload = {**response_payload, "restore": restore["result"]}
            return self._no_store(jsonify(self._with_playback_editor(response_payload)))

        # Backup and restore (docs/plans/general_open_backup-and-restore.md). The file holds no secrets,
        # so downloading needs the administrator but not the password again; the restore itself is a
        # configuration save (above) and asks for it on an installed Pi.
        @app.get("/api/admin/backup/status")
        def api_admin_backup_status():
            denied = self.admin_required()
            if denied is not None:
                return denied
            return self._no_store(jsonify(self.backups.status(
                self.controller.config_revision(), self.controller.load_config() is not None)))

        @app.get("/api/admin/backup")
        def api_admin_backup():
            denied = self.admin_required()
            if denied is not None:
                return denied
            try:
                name, data = self._make_backup()
            except BackupError as error:
                return self._backup_failure(error, 409)
            except (ValueError, OSError) as error:
                return self._backup_failure(BackupError(f"The backup could not be made: {error}"), 500)
            self.backups.record_download(self.controller.config_revision())
            logging.getLogger("russound.audit").warning(
                "admin backup_download client=%s session=%s", self._request_ip()[:64], self._session_reference())
            response = Response(data, mimetype="application/zip")
            response.headers["Content-Disposition"] = f'attachment; filename="{name}"'
            return self._no_store(response)

        @app.get("/api/admin/backup/safety-copy")
        def api_admin_backup_safety_copy():
            denied = self.admin_required()
            if denied is not None:
                return denied
            data = self.backups.safety_copy()
            if data is None:
                return self._backup_failure(BackupError("There is no safety copy from a restore on this Pi."), 404)
            response = Response(data, mimetype="application/zip")
            response.headers["Content-Disposition"] = 'attachment; filename="before-restore.musicpi-backup"'
            return self._no_store(response)

        @app.post("/api/admin/backup/check")
        def api_admin_backup_check():
            return self._check_backup(lambda session: self.backups.check_upload(self._read_json_body(), session))

        @app.post("/api/admin/backup/safety-copy/check")
        def api_admin_backup_safety_copy_check():
            return self._check_backup(self.backups.check_safety_copy)

        @app.post("/api/system/power")
        def api_system_power():
            payload = self._read_json_body()
            power = self._helpers.read_bool_field(payload, "power")
            if power is None:
                return jsonify({"error": "Invalid request body: 'power' must be a boolean"}), 400
            with self.state_lock:
                try:
                    response_payload = self.controller.handle_system_power_change(power=power)
                except RuntimeError as exc:
                    return jsonify({"error": str(exc)}), 502
                revision = self._publish_state_payload(response_payload)
            self.record_frontend_event(self._request_ip(), request.path, payload)
            self.broadcast_state_change()
            return jsonify(self._rooms_response(response_payload, revision))

        @app.post("/api/source")
        def api_source():
            payload = self._read_json_body()
            source_value = self._helpers.read_int_field(payload, "source")
            if source_value is None:
                return jsonify({"error": "Invalid request body: 'source' must be an integer"}), 400
            with self.state_lock:
                try:
                    response_payload = self.controller.handle_source_change(source=source_value)
                except LookupError:
                    return jsonify({"error": "Source not found"}), 404
                revision = self._publish_state_payload(response_payload)
            self.record_frontend_event(self._request_ip(), request.path, payload)
            self.broadcast_state_change()
            return jsonify(self._rooms_response(response_payload, revision))

        @app.post("/api/shortcuts/<shortcut_id>/activate")
        def api_shortcut_activate(shortcut_id: str):
            payload = {"shortcut_id": shortcut_id}
            with self.state_lock:
                try:
                    response_payload = self.controller.handle_shortcut_activation(shortcut_id=shortcut_id)
                except LookupError as exc:
                    return jsonify({"error": str(exc)}), 404
                except RuntimeError as exc:
                    return jsonify({"error": str(exc)}), 500
                revision = self._publish_state_payload(response_payload)
            self.record_frontend_event(self._request_ip(), request.path, payload)
            self.broadcast_state_change()
            return jsonify(self._rooms_response(response_payload, revision))

        @app.post("/api/controller/<int:controller_id>/zone/<int:zone_number>/<action>")
        def api_zone_action(controller_id: int, zone_number: int, action: str):
            if action not in {"power", "source", "volume", "bass", "treble", "loudness", "balance", "turn_on_volume"}:
                return jsonify({"error": "Not found"}), 404

            payload = self._read_json_body()
            self.record_frontend_event(self._request_ip(), request.path, payload)
            value = self._helpers.read_zone_setting_value(payload, action)
            if value is None:
                expected_type = "boolean" if action in {"power", "loudness"} else "integer"
                return jsonify({"error": f"Invalid request body: '{action}' must be a {expected_type}"}), 400
            with self.state_lock:
                try:
                    response_payload = self.controller.handle_zone_setting_change(
                        controller_id=controller_id,
                        zone_number=zone_number,
                        setting=action,
                        value=value,
                    )
                except LookupError:
                    return jsonify({"error": "Zone not found"}), 404
                except RuntimeError as exc:
                    return jsonify({"error": str(exc)}), 502
                revision = self._publish_state_payload(response_payload)
            logging.debug(
                "API zone update applied controller=%d zone=%d action=%s value=%s",
                controller_id,
                zone_number,
                action,
                value,
            )
            self.broadcast_state_change()
            return jsonify(self._rooms_response(response_payload, revision))

        @app.get("/static/<path:filename>")
        def static_files(filename: str) -> Response:
            return send_from_directory(WEB_STATIC, filename)

        @app.errorhandler(404)
        def not_found(_: Any) -> tuple[Response, int]:
            return jsonify({"error": "Not found"}), 404

        return app

    def run(
        self,
        host: str,
        port: int,
        debug: bool = False,
        waitress_threads: int = DEFAULT_WAITRESS_THREADS,
        tcp_user_timeout_seconds: int = DEFAULT_TCP_USER_TIMEOUT_SECONDS,
    ) -> None:
        self._backend_poll_interval_seconds = self._resolve_backend_poll_interval_seconds()
        thread_count = max(RESERVED_REQUEST_THREADS + 1, waitress_threads)
        stream_limit = thread_count - RESERVED_REQUEST_THREADS
        self._max_event_streams = stream_limit if self._max_event_streams is None else min(self._max_event_streams, stream_limit)
        if self._shutdown_requested.is_set():
            raise RuntimeError("A stopped Russound server cannot be restarted")
        with self._termination_signals():
            server = None
            try:
                try:
                    waitress_module = importlib.import_module("waitress")
                except ModuleNotFoundError as exc:
                    raise RuntimeError("waitress is required to run the web server. Install it with 'pip install waitress'.") from exc
                create_server = getattr(waitress_module, "create_server")
                server = create_server(self.app, host=host, port=port, threads=thread_count,
                                       **self._waitress_proxy_options())
                # Waitress applies these options to every accepted connection.
                server.adj.socket_options = _connection_socket_options(tcp_user_timeout_seconds)
                self._start_backend_change_watcher()
                if debug:
                    logging.debug("Starting Waitress with %d worker threads", thread_count)
                server.run()
            finally:
                self._shutdown_requested.set()
                try:
                    if server is not None:
                        server.close()
                        server.task_dispatcher.shutdown()
                        if server.task_dispatcher.threads:
                            raise RuntimeError("HTTP workers did not stop; shutdown is incomplete")
                finally:
                    self.server_close()

    @contextmanager
    def _termination_signals(self) -> Generator[None, None, None]:
        if threading.current_thread() is not threading.main_thread():
            yield
            return

        def terminate(_signum: int, _frame: FrameType | None) -> None:
            if not self._shutdown_requested.is_set():
                self._shutdown_requested.set()
                # Waitress catches KeyboardInterrupt and drains its dispatcher.
                raise KeyboardInterrupt

        previous = {number: signal.getsignal(number) for number in (signal.SIGTERM, signal.SIGINT)}
        try:
            for number in previous:
                signal.signal(number, terminate)
            yield
        finally:
            for number, handler in previous.items():
                signal.signal(number, handler)

    def server_close(self) -> None:
        """Stop background writers and release their connections after HTTP drain."""
        if self._closed:
            return
        self._shutdown_requested.set()
        self._zone_refresh_requested.set()
        watcher = self._backend_watcher_thread
        for playback_client in self._playback_clients:
            playback_client.request_stop()
        self._updates.stop()
        with ExitStack() as cleanup:
            for playback_client in self._playback_clients:
                cleanup.callback(playback_client.close)
            if watcher is not None:
                watcher.join(timeout=BACKGROUND_SHUTDOWN_SECONDS)
            with self._event_backend_lock:
                backend = self._event_backend
                self._event_backend = None
            if backend is not None:
                cleanup.callback(backend.close)
                self.controller.set_shared_backend(None)
            if watcher is not None and watcher.is_alive():
                raise RuntimeError("Backend watcher did not stop; shutdown is incomplete")
        self._closed = True

    def _start_backend_change_watcher(self) -> None:
        with self._backend_watcher_lock:
            if self._backend_watcher_started:
                return
            if self._shutdown_requested.is_set():
                raise RuntimeError("Cannot start background workers during shutdown")
            for playback_client in self._playback_clients:
                playback_client.start()
            self._updates.start()
            self._start_unsolicited_update_listener()
            self._backend_watcher_thread = threading.Thread(
                target=self._backend_change_watcher_loop, daemon=True, name="backend-change-watcher")
            self._backend_watcher_thread.start()
            self._backend_watcher_started = True

    def _start_unsolicited_update_listener(self) -> None:
        config = self.controller.load_config()
        if not isinstance(config, dict):
            return
        backend = RussoundBackend(config=config)
        generation = self._backend_generation
        if not backend.start_update_listener(lambda update: self._handle_unsolicited_zone_update(update, generation)):
            logging.warning("Russound gateway not reachable yet; the update listener will start once it connects")
        with self._event_backend_lock:
            self._event_backend = backend
        self.controller.set_shared_backend(backend)

    def _ensure_update_listener(self) -> None:
        with self.state_lock:
            if self._shutdown_requested.is_set() or self._backend_reconfiguring.is_set():
                return
            self._ensure_update_listener_locked()

    def _ensure_update_listener_locked(self) -> None:
        """Create the shared backend if missing and reconnect it (re-attaching the listener) when dropped."""
        with self._event_backend_lock:
            backend = self._event_backend
        if backend is None:
            self._start_unsolicited_update_listener()
            return
        client = backend.client
        if client is not None and client.is_connected():
            self._reconnect_delay_seconds = UPDATE_LISTENER_CHECK_SECONDS
            return
        now = time.monotonic()
        if now < self._next_reconnect_at:
            return
        try:
            reconnected = backend.connect()
        except Exception as exc:
            logging.debug("Russound gateway reconnect attempt failed: %s", exc)
            reconnected = False
        if reconnected:
            logging.getLogger("russound.health").info("Russound gateway connection re-established")
            self._reconnect_delay_seconds = UPDATE_LISTENER_CHECK_SECONDS
            self._full_poll_requested.set()
            self._zone_refresh_requested.set()
            return
        self._next_reconnect_at = now + self._reconnect_delay_seconds
        self._reconnect_delay_seconds = min(self._reconnect_delay_seconds * 2, MAX_RECONNECT_DELAY_SECONDS)

    def _handle_unsolicited_zone_update(self, update: dict[str, Any], generation: int | None = None) -> None:
        if self._shutdown_requested.is_set():
            return
        if generation is not None and generation != self._backend_generation:
            return
        controller_id = update.get("controller")
        zone_number = update.get("zone")
        setting = update.get("setting")
        if not all(isinstance(value, int) for value in (controller_id, zone_number)) or not isinstance(setting, str):
            return
        if setting == "refresh":
            self._request_zone_refresh(cast(int, controller_id), cast(int, zone_number))
            return
        with self.state_lock:
            if generation is not None and generation != self._backend_generation:
                return
            state = self.controller.load_state(refresh_backend=False)
            changed = False
            for zone in state.zones:
                if zone.controller != controller_id or zone.zone_number != zone_number:
                    continue
                value = update.get("value")
                if setting == "power":
                    normalized_value = bool(value)
                elif setting == "volume" and isinstance(value, int):
                    normalized_value = max(0, min(100, value))
                elif setting == "source" and isinstance(value, int) and state.has_input(value):
                    normalized_value = value
                else:
                    return
                if getattr(zone, setting) != normalized_value:
                    setattr(zone, setting, normalized_value)
                    changed = True
                break
            if not changed:
                return
            state.sync_system_power()
            self.controller.persist_state(state)
            self._publish_state_payload_locked()
        logging.debug(
            "Applied unsolicited Russound %s update for controller %s zone %s",
            setting,
            controller_id,
            zone_number,
        )
        self.broadcast_state_change()

    def _resolve_backend_poll_interval_seconds(self) -> float:
        config = coerce_russound_config(self.controller.load_config())
        poll_interval_seconds = resolve_backend_poll_interval_seconds(config, BACKEND_CHANGE_POLL_INTERVAL_SECONDS)
        return max(1.0, float(poll_interval_seconds))

    def _has_active_event_clients(self) -> bool:
        with self._event_clients_lock:
            return bool(self._event_clients)

    def _request_zone_refresh(self, controller_id: int, zone_number: int) -> None:
        with self._zone_refresh_lock:
            self._zone_refresh_addresses.add((controller_id, zone_number))
        self._zone_refresh_requested.set()

    def _take_zone_refresh_addresses(self) -> set[tuple[int, int]]:
        self._zone_refresh_requested.clear()
        with self._zone_refresh_lock:
            addresses = set(self._zone_refresh_addresses)
            self._zone_refresh_addresses.clear()
        return addresses

    def _check_update_listener(self) -> None:
        """Keep the watcher alive whatever the connection check raises; it is the only reconnect path."""
        try:
            self._ensure_update_listener()
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            if error != self._last_listener_error:
                logging.exception("Russound gateway connection check failed; retrying")
            else:
                logging.debug("Russound gateway connection check failed again: %s", error)
            self._last_listener_error = error
        else:
            self._last_listener_error = None

    def _backend_change_watcher_loop(self) -> None:
        next_full_poll_at = time.monotonic()
        while not self._shutdown_requested.is_set():
            self._check_update_listener()
            wait_seconds = min(max(0.0, next_full_poll_at - time.monotonic()), UPDATE_LISTENER_CHECK_SECONDS)
            woken = self._zone_refresh_requested.wait(wait_seconds)
            if self._shutdown_requested.is_set():
                return
            if not woken and time.monotonic() < next_full_poll_at:
                continue
            if woken and not self._full_poll_requested.is_set():
                if self._shutdown_requested.wait(ZONE_REFRESH_DEBOUNCE_SECONDS):
                    return
                try:
                    if self._refresh_zones_if_changed(self._take_zone_refresh_addresses()):
                        logging.debug("Keypad-triggered zone refresh detected a change; broadcasting SSE update")
                        self.broadcast_state_change()
                except Exception as exc:
                    logging.debug("Keypad-triggered zone refresh failed: %s", exc)
                continue
            full_poll_requested = self._full_poll_requested.is_set()
            self._full_poll_requested.clear()
            iteration_started_at = time.monotonic()
            try:
                # Retry failed health without UI clients; a gateway reconnect must also verify hardware.
                health = self.controller.backend_health_snapshot()
                should_poll = (
                    full_poll_requested
                    or self._has_active_event_clients()
                    or health is None
                    or not health.get("connected")
                )
                if should_poll and self._sync_backend_state_if_changed():
                    logging.debug("Detected out-of-band hardware state change; broadcasting SSE update")
                    self.broadcast_state_change()
            except Exception as exc:
                logging.debug("Backend change watcher iteration failed: %s", exc)
            next_full_poll_at = iteration_started_at + self._backend_poll_interval_seconds

    def _refresh_zones_if_changed(self, zone_addresses: set[tuple[int, int]]) -> bool:
        if not zone_addresses:
            return False
        with self.state_lock:
            current_state = self.controller.load_state(refresh_backend=False)
            state_payload = current_state.to_payload()
            config = self.controller.load_config()
            if config is None:
                return False
            file_generations = self.controller.file_generations()
            with self._event_backend_lock:
                shared_backend = self._event_backend
                backend_generation = self._backend_generation
        refreshed_state, _ = self.controller.read_state_from_backend(
            current_state, config, shared_backend, zone_addresses
        )
        return self._commit_backend_refresh(
            state_payload, file_generations, shared_backend, backend_generation, refreshed_state
        )

    def _sync_backend_state_if_changed(self) -> bool:
        with self.state_lock:
            current_state = self.controller.load_state(refresh_backend=False)
            state_payload = current_state.to_payload()
            config = self.controller.load_config()
            if config is None:
                return False
            file_generations = self.controller.file_generations()
            health_before = self.controller.backend_health_snapshot()
            with self._event_backend_lock:
                shared_backend = self._event_backend
                backend_generation = self._backend_generation
        logging.debug("Polling Russound state outside the state lock")
        refreshed_state, refreshed_health = self.controller.read_state_from_backend(
            current_state, config, shared_backend
        )
        return self._commit_backend_refresh(
            state_payload,
            file_generations,
            shared_backend,
            backend_generation,
            refreshed_state,
            health_before,
            refreshed_health,
        )

    def _commit_backend_refresh(
        self,
        state_payload: dict[str, Any],
        file_generations: tuple[int, int],
        backend: RussoundBackend | None,
        backend_generation: int,
        refreshed_state: RussoundState,
        health_before: dict[str, Any] | None = None,
        refreshed_health: dict[str, Any] | None = None,
    ) -> bool:
        with self.state_lock:
            with self._event_backend_lock:
                if self._backend_generation != backend_generation or self._event_backend is not backend:
                    return False
            # Any config or state write since the read makes this hardware result stale.
            if self.controller.file_generations() != file_generations:
                return False
            health_changed = False
            if refreshed_health is not None:
                self.controller.set_backend_health_snapshot(refreshed_health)
                health_changed = self.controller.backend_health_snapshot() != health_before
            if state_payload == refreshed_state.to_payload():
                self._publish_state_payload_locked()
                return health_changed
            self.controller.persist_state(refreshed_state)
            self._publish_state_payload_locked()
            return True

    @staticmethod
    def _no_store(response: Response) -> Response:
        response.headers["Cache-Control"] = "no-store"
        return response

    def admin_required(self, *, recent: bool = False) -> Response | None:
        """None when the request carries a valid administrator session and CSRF token.

        Privileged routes call this first; ``recent`` additionally requires the
        password to have been entered within the last few minutes.
        """
        denied = self.admin.authorize(request.cookies.get(admin_auth.COOKIE_NAME),
                                      request.headers.get(admin_auth.CSRF_HEADER), recent=recent)
        if denied is None:
            return None
        status, message = {
            "unauthenticated": (401, "Administrator login required."),
            "csrf": (403, "The request is missing a valid security token; reload the page."),
            "reauthenticate": (403, "Enter the administrator password again to confirm this action."),
        }[denied]
        response = self._no_store(jsonify({"api_version": 1, "error": {"code": denied, "message": message}}))
        response.status_code = status
        return response

    def _updater_response(self, produce: Any) -> Response:
        try:
            body = produce()
        except UpdaterUnavailable as error:
            response = self._no_store(jsonify({"api_version": 1, "configured": self.updater.configured(),
                                                "error": {"code": "updater_unavailable", "message": str(error)}}))
            response.status_code = 503
            return response
        return self._no_store(jsonify(body))

    def _chosen_channel(self) -> str | None:
        """The channel chosen on the updater (stable or development), or None without an updater."""
        try:
            if not self.updater.configured():
                return None
            return self.updater.status(include_review=False).get("channel")
        except (UpdaterUnavailable, UpdaterRefused, OSError, ValueError):
            return None

    def _updater_action(self, action: str, *, recent: bool, **fields: Any) -> Response:
        denied = self.admin_required(recent=recent)
        if denied is not None:
            return denied
        session = self.admin.session(request.cookies.get(admin_auth.COOKIE_NAME), touch=False)
        actor = {"session": session.reference if session else "-", "client": self._request_ip()[:64]}
        payload = {"op": action, "actor": actor, **{key: value for key, value in fields.items()
                                                        if isinstance(value, str) and len(value) <= 128}}
        if action == "cancel":
            payload.pop("actor")
        try:
            result = self.updater.request(payload)
        except UpdaterRefused as error:
            response = self._no_store(jsonify({"api_version": 1, "error": {"code": "refused", "message": str(error)}}))
            response.status_code = 409
            return response
        except UpdaterUnavailable as error:
            response = self._no_store(jsonify({"api_version": 1, "error": {"code": "updater_unavailable",
                                                                         "message": str(error)}}))
            response.status_code = 503
            return response
        kind = fields.get("kind") if fields.get("kind") in ("install", "restart", "shutdown") else None
        logging.getLogger("russound.audit").warning(
            "admin update_%s%s client=%s session=%s", action, f" kind={kind}" if kind else "",
            actor["client"], actor["session"])
        response = self._no_store(jsonify({"api_version": 1, "accepted": True,
                                           "operation": result.get("operation")}))
        response.status_code = 202
        return response

    # ------------------------------------------------------------ backup and restore

    def _session_reference(self) -> str:
        """The administrator session's short reference; "setup" while no password exists yet."""
        session = self.admin.session(request.cookies.get(admin_auth.COOKIE_NAME), touch=False)
        if session is not None:
            return session.reference
        return "setup" if not self.admin.configured() else "-"

    def _backup_admin_denied(self, *, recent: bool = False) -> Response | None:
        # Like the configuration save: open only while no administrator password exists.
        return self.admin_required(recent=recent) if self.admin.configured() else None

    def _backup_failure(self, error: BackupError, status: int) -> Response:
        code = "newer" if isinstance(error, NewerBackupError) else "invalid_backup"
        response = self._no_store(jsonify({"api_version": 1, "error": {"code": code, "message": str(error)}}))
        response.status_code = status
        return response

    def _software_version(self) -> str | None:
        try:
            return self.updater.status(include_review=False).get("installed_version") \
                if self.updater.configured() else None
        except (UpdaterUnavailable, UpdaterRefused, OSError, ValueError):
            return None

    def _make_backup(self) -> tuple[str, bytes]:
        tls = self._web_tls_status() or {}
        return self.backups.make(
            config=self.controller.load_config(), playback=self._read_playback_snapshot(),
            channel=self._chosen_channel(), installation_id=self._current_installation_id(),
            name=pi_name(tls.get("names")), software_version=self._software_version())

    def _check_backup(self, check: Any) -> Response:
        denied = self._backup_admin_denied()
        if denied is not None:
            return denied
        try:
            token, backup = check(self._session_reference())
        except BackupError as error:
            return self._backup_failure(error, 400)
        current_id = self._current_installation_id()
        with self.state_lock:
            editor = self.controller.build_config_editor_payload(draft=backup.config)
            saved = self.controller.load_config()
        changes, identical = _backup_changes(saved, backup.config)
        return self._no_store(jsonify({
            "api_version": 1, "token": token, "summary": backup.summary(),
            "identity": {"backup": backup.installation_id, "current": current_id,
                         # Asked only when both are known and differ (replacing another Pi or not).
                         "differs": bool(backup.installation_id and current_id and backup.installation_id != current_id)},
            "stations": backup.stations, "changes": changes, "identical": identical,
            "editor": self._with_playback_editor(editor),
        }))

    def _prepare_restore(self) -> dict[str, Any] | Response:
        """Before a restore's save: safety copy, release channel and installation ID, in this order.

        The configuration is saved last, by the caller, so an interruption before it leaves the old
        configuration (or, on a new card, the setup) in place and the restore can simply start again.
        """
        installed = self.controller.load_config() is not None
        denied = self._backup_admin_denied(recent=installed)
        if denied is not None:
            return denied
        token = request.headers.get(RESTORE_TOKEN_HEADER)
        session = self._session_reference()
        try:
            backup = self.backups.pending(token, session)
        except BackupError as error:
            return self._backup_failure(error, 409)
        current_id = self._current_installation_id()
        choice = request.headers.get(RESTORE_IDENTITY_HEADER)
        differs = bool(backup.installation_id and current_id and backup.installation_id != current_id)
        if differs and choice not in ("backup", "keep"):
            return self._backup_failure(BackupError("Choose whether this Pi replaces the one in the backup."), 400)
        result: dict[str, Any] = {"safety_copy": False, "channel": "unchanged", "installation_id": "unchanged",
                                  "notes": []}
        if installed:
            try:
                _name, data = self._make_backup()
                self.backups.write_safety_copy(data)
                result["safety_copy"] = True
            except (BackupError, ValueError, OSError) as error:
                return self._backup_failure(BackupError(
                    f"The safety copy could not be written, so nothing was restored: {error}"), 500)
        actor = {"session": session[:16] or "-", "client": self._request_ip()[:64]}
        if backup.channel and self.updater.configured() and backup.channel != self._chosen_channel():
            try:
                self.updater.request({"op": "channel", "channel": backup.channel, "actor": actor})
                result["channel"] = backup.channel
            except (UpdaterUnavailable, UpdaterRefused) as error:
                result["notes"].append(f"The release channel was not changed: {error}")
        target_id = backup.installation_id if choice == "backup" else None
        if target_id and target_id != current_id:
            if self.updater.configured():
                try:
                    self.updater.request({"op": "identity", "installation_id": target_id, "actor": actor})
                    self._installation_id = target_id
                    result["installation_id"] = "replaced"
                except (UpdaterUnavailable, UpdaterRefused) as error:
                    result["notes"].append(f"The installation ID was not changed: {error}")
            else:
                result["notes"].append("The installation ID was not changed: no updater service on this host.")
        return {"backup": backup, "token": token, "session": session, "result": result}

    def _setup_shutdown(self) -> Response:
        session = self.admin.session(request.cookies.get(admin_auth.COOKIE_NAME), touch=False)
        actor = {"session": session.reference if session else "setup", "client": self._request_ip()[:64]}

        def refused(code: str, message: str, status: int) -> Response:
            response = self._no_store(jsonify({"api_version": 1, "error": {"code": code, "message": message}}))
            response.status_code = status
            return response

        try:
            started = self.updater.request({"op": "system_review", "kind": "shutdown", "actor": actor})
            operation = started.get("operation")
            deadline = time.monotonic() + SETUP_SHUTDOWN_REVIEW_SECONDS
            review = None
            while time.monotonic() < deadline:
                review = self.updater.system_status(include_details=True).get("review")
                if isinstance(review, dict) and review.get("operation") == operation and review.get("digest"):
                    break
                review = None
                time.sleep(0.1)
            if review is None:
                return refused("refused", "The Pi did not get ready to shut down. Nothing was changed.", 409)
            self.updater.request({"op": "system_approve", "operation": operation, "digest": review["digest"],
                                  "actor": actor})
        except UpdaterRefused as error:
            return refused("refused", str(error), 409)
        except UpdaterUnavailable as error:
            return refused("updater_unavailable", str(error), 503)
        logging.getLogger("russound.audit").warning(
            "setup shutdown client=%s session=%s", actor["client"], actor["session"])
        response = self._no_store(jsonify({"api_version": 1, "accepted": True, "operation": operation}))
        response.status_code = 202
        return response

    def _waitress_proxy_options(self) -> dict[str, Any]:
        """Waitress deletes X-Forwarded-* from peers it does not trust before the app sees them.

        With a trusted proxy, ProxyFix evaluates those headers (counting proxies), so Waitress must
        keep them. Only safe when the listener is reachable from the proxy alone; the deployment
        tooling allows the proxy settings only together with a loopback listener.
        """
        return {"clear_untrusted_proxy_headers": False} if self._trusted_proxy_count > 0 else {}

    def _https_url(self) -> str:
        return f"https://{_hostname(request.host)}/"

    def _https_required(self) -> bool:
        return self._require_https_login and not request.is_secure

    def _transport(self) -> dict[str, Any]:
        """How this page reached the server; the page shows the plain-HTTP warning or the HTTPS link from it."""
        return {"secure": request.is_secure, "https_required": self._require_https_login,
                "https_url": self._https_url() if self._require_https_login else None}

    def _https_refusal(self) -> Response:
        # Refused before the body is read: the password is neither checked nor counted as a failure.
        message = f"Log in over HTTPS: {self._https_url()}"
        response = self._no_store(jsonify({"api_version": 1, "error": {
            "code": "https_required", "message": message, "https_url": self._https_url()}}))
        response.status_code = 403
        return response

    def _web_tls_status(self) -> dict[str, Any] | None:
        """The proxy certificate's facts, published by tool/web_tls.py; None when HTTPS is not set up."""
        if self._web_tls_status_file is None:
            return None
        try:
            data = json.loads(self._web_tls_status_file.read_text())
            expires = datetime.strptime(str(data["server_not_after"]), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        except FileNotFoundError:
            return None
        except (OSError, ValueError, KeyError, TypeError):
            return {"status": "unavailable"}
        days = int((expires - datetime.now(timezone.utc)).total_seconds() // 86400)
        names = [str(item) for key in ("server_dns", "server_ips") for item in (data.get(key) or [])
                 if isinstance(item, str) and len(item) <= 253][:16]
        return {"status": "ok", "expires_at": expires.strftime("%Y-%m-%dT%H:%M:%SZ"), "days_left": days,
                "names": names}

    def _admin_failure(self, result: str, retry: int) -> Response:
        status, code, message = {
            "invalid": (401, "invalid", "Login failed."),
            "unauthenticated": (401, "unauthenticated", "Administrator login required."),
            "locked": (429, "locked", "Too many failed attempts; administrator login is locked for a while."),
            "throttled": (429, "throttled", "Too many attempts from this device; try again shortly."),
            "not_configured": (503, "not_configured", "Administrator login is not set up on this installation."),
        }[result]
        response = self._no_store(jsonify({"api_version": 1, "error": {"code": code, "message": message}}))
        response.status_code = status
        if retry:
            response.headers["Retry-After"] = str(retry)
        return response

    def _read_json_body(self) -> dict[str, Any]:
        payload = request.get_json(silent=True)
        if isinstance(payload, dict):
            return cast(dict[str, Any], payload)
        return {}

    def _is_same_origin_request(self) -> bool:
        origin = request.headers.get("Origin")
        if origin is not None:
            normalized_origin = origin.rstrip("/").lower()
            if normalized_origin == request.host_url.rstrip("/").lower() or normalized_origin in self._allowed_origins:
                return True
        fetch_site = request.headers.get("Sec-Fetch-Site")
        if fetch_site in {"same-origin", "none"}:
            return True
        # Without browser provenance headers the caller is not a browser, so it cannot be a CSRF vector.
        return origin is None and fetch_site is None

    def _request_ip(self) -> str:
        return request.remote_addr or ""

    def _normalize_session_id(self, session_id: str | None) -> str | None:
        if not isinstance(session_id, str):
            return None
        normalized_session_id = session_id.strip()
        if not normalized_session_id:
            return None
        return normalized_session_id

    def _get_or_create_session_id(self) -> str:
        existing = self._normalize_session_id(request.cookies.get(SESSION_COOKIE_NAME))
        if existing is not None:
            return existing
        return secrets.token_urlsafe(24)

    def _ensure_session_cookie(self, response: Response) -> Response:
        session_id = self._normalize_session_id(request.cookies.get(SESSION_COOKIE_NAME))
        if session_id is not None:
            return response
        response.set_cookie(
            SESSION_COOKIE_NAME,
            self._get_or_create_session_id(),
            max_age=SESSION_COOKIE_MAX_AGE_SECONDS,
            httponly=True,
            samesite="Lax",
            secure=request.is_secure,
        )
        return response

    def _serve_events(self) -> Response:
        session_id = self._get_or_create_session_id()
        registration = self.register_event_client(
            self._request_ip(),
            request.headers.get("User-Agent"),
            session_id,
        )
        if registration is None:
            logging.warning(
                "SSE connection rejected: stream limit %s reached host=%s session_id=%s",
                self._max_event_streams,
                self._request_ip(),
                session_id,
            )
            response = jsonify({"error": "Too many live update connections"})
            response.status_code = 503
            response.headers["Retry-After"] = "30"
            return response
        client_id, event_queue = registration
        request_ip = self._request_ip()
        stream_deadline = time.monotonic() + self._event_stream_max_seconds

        def event_stream():
            try:
                yield f"retry: {EVENT_STREAM_RETRY_MS}\n: connected\n\n"
                next_ping_at = time.monotonic() + EVENT_STREAM_PING_SECONDS
                while not self._shutdown_requested.is_set():
                    remaining_seconds = stream_deadline - time.monotonic()
                    if remaining_seconds <= 0:
                        # The browser reconnects after the retry delay and resyncs on open.
                        return
                    try:
                        event_text = event_queue.get(timeout=min(SHUTDOWN_POLL_SECONDS, remaining_seconds))
                    except Empty:
                        if time.monotonic() >= next_ping_at:
                            yield ": ping\n\n"
                            next_ping_at = time.monotonic() + EVENT_STREAM_PING_SECONDS
                        continue
                    next_ping_at = time.monotonic() + EVENT_STREAM_PING_SECONDS
                    event_type = json.loads(event_text).get("event", "state-change")
                    if event_type == "playback-change":
                        with self._event_clients_lock:
                            client = self._event_clients.get(client_id)
                            if client is not None:
                                event_payload = json.loads(event_text)
                                event_payload["revision"] = client["playback_revision"]
                                event_text = json.dumps(event_payload)
                                client["playback_pending"] = False
                    yield f"event: {event_type}\ndata: {event_text}\n\n"
            except GeneratorExit:
                return
            finally:
                self.unregister_event_client(client_id)
                logging.info("SSE connection closed client_id=%s host=%s session_id=%s", client_id, request_ip, session_id)

        response = Response(stream_with_context(event_stream()), mimetype="text/event-stream")
        response.headers["Cache-Control"] = "no-cache"
        response.headers["X-Accel-Buffering"] = "no"
        self._ensure_session_cookie(response)
        return response

    def register_event_client(
        self,
        ip_address: str,
        user_agent: str | None,
        session_id: str | None = None,
    ) -> tuple[int, Queue[str]] | None:
        """Register one SSE stream; returns None when the stream limit is reached."""
        event_queue: Queue[str] = Queue(maxsize=EVENT_QUEUE_MAXSIZE)
        with self._event_clients_lock:
            if self._shutdown_requested.is_set() or (
                    self._max_event_streams is not None and len(self._event_clients) >= self._max_event_streams):
                return None
            self._event_client_id += 1
            client_id = self._event_client_id
            self._event_clients[client_id] = {
                "id": client_id,
                "ip": ip_address,
                "user_agent": user_agent or "",
                "connected_at": self._timestamp(),
                "queue": event_queue,
                "session_id": self._normalize_session_id(session_id),
                "playback_pending": False,
                "playback_revision": 0,
            }
            stream_count = len(self._event_clients)
        # Health may be stale while nobody was watching; re-poll so the new client sees the real hardware state.
        self._full_poll_requested.set()
        self._zone_refresh_requested.set()
        logging.info(
            "SSE client connected client_id=%s session_id=%s host=%s streams=%d",
            client_id,
            session_id,
            ip_address,
            stream_count,
        )
        return client_id, event_queue

    def unregister_event_client(self, client_id: int) -> None:
        with self._event_clients_lock:
            self._event_clients.pop(client_id, None)

    def broadcast_state_change(self) -> None:
        # Invalidation only: clients fetch their own page snapshot. Bump the
        # revision so refetched snapshots are never ordered before the event.
        with self._state_payload_lock:
            self.state_revision += 1
            revision = self.state_revision
        with self._event_clients_lock:
            event_text = json.dumps({"revision": revision, "epoch": self.state_epoch})
            for client in self._event_clients.values():
                self._enqueue_event_locked(client, event_text)
            recipients = len(self._event_clients)
        logging.info(
            "SSE state update broadcast revision=%d recipients=%d",
            revision,
            recipients,
        )

    def broadcast_playback_change(self) -> None:
        self._publish_playback_change()
        # An input bound to a playback output is named after its station (resolve_input_names): a station
        # change renames it in /api/rooms. Clients that skip the frequent playback events for the rooms (the
        # phone app) learn it from a state change, sent only when a name or station actually changed.
        if self._input_stations_changed():
            self.broadcast_state_change()

    def _input_stations_changed(self) -> bool:
        try:
            config = self.controller.load_config() or {}
        except Exception:  # noqa: BLE001 - an unreadable configuration has no stations to compare
            return False
        current = input_stations(config.get("inputs") or [], self._read_playback_snapshot())
        with self._input_stations_lock:
            changed = current != self._input_stations
            self._input_stations = current
        return changed

    def _publish_playback_change(self) -> None:
        with self._event_clients_lock:
            self.playback_revision += 1
            event_text = json.dumps({
                "event": "playback-change",
                "api_version": 1,
                "revision": self.playback_revision,
            })
            for client in self._event_clients.values():
                if client["playback_pending"]:
                    client["playback_revision"] = self.playback_revision
                    continue
                self._enqueue_event_locked(client, event_text)
                client["playback_pending"] = True
                client["playback_revision"] = self.playback_revision

    def _enqueue_event_locked(self, client: dict[str, Any], event_text: str) -> None:
        event_queue: Queue[str] = client["queue"]
        if event_queue.full():
            while not event_queue.empty():
                try:
                    discarded = json.loads(event_queue.get_nowait())
                    if discarded.get("event") == "playback-change":
                        client["playback_pending"] = False
                except Empty:
                    break
                except (TypeError, json.JSONDecodeError):
                    continue
        event_queue.put_nowait(event_text)

    def _read_playback_snapshot(self) -> dict[str, Any]:
        if not self._playback_clients:
            return {"api_version": 1, "configured": False, "revision": 0, "agents": []}
        return {
            "api_version": 1,
            "configured": True,
            "revision": self.playback_revision,
            "agents": [
                agent
                for client in self._playback_clients
                for agent in client.snapshot()["agents"]
            ],
        }

    def _publish_state_payload(self, payload: dict[str, Any]) -> int:
        with self._state_payload_lock:
            if payload != self._state_payload:
                self.state_revision += 1
            self._state_payload = payload
            return self.state_revision

    def _publish_state_payload_locked(self) -> None:
        self._publish_state_payload(self.controller.build_view_payload(refresh_backend=False))

    def _with_state_revision(self, payload: dict[str, Any], revision: int) -> dict[str, Any]:
        return {**payload, "revision": revision, "epoch": self.state_epoch}

    def _read_state_payload(self, bump_revision: bool = False) -> dict[str, Any]:
        if self.state_lock.acquire(blocking=False):
            try:
                self._publish_state_payload_locked()
            finally:
                self.state_lock.release()
        with self._state_payload_lock:
            if bump_revision:
                self.state_revision += 1
            payload = self._with_state_revision(self._state_payload, self.state_revision)
        return self._with_input_names(payload)

    def _rooms_response(self, payload: dict[str, Any], revision: int) -> dict[str, Any]:
        """Project a mutation's view payload onto the Rooms snapshot."""
        return self._rooms_view(self._with_input_names(self._with_state_revision(payload, revision)))

    def _rooms_view(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Allowlisted Rooms page snapshot; nothing else from config or state leaks out."""
        config: dict[str, Any] = payload.get("config") or {}
        state: dict[str, Any] = payload.get("state") or {}
        config_required = bool(payload.get("config_required"))
        inputs: list[dict[str, Any]] = payload.get("resolved_inputs") or config.get("inputs") or []
        return {
            "api_version": 1,
            "config_required": config_required,
            "message": payload.get("message", ""),
            "backend_status": payload.get("backend_status"),
            "system_power": bool(state.get("system_power")),
            "zones": [] if config_required else [
                {field: zone.get(field) for field in ("controller", "zone", "name", "power", "source", "volume")}
                for zone in state.get("zones", [])
            ],
            "inputs": [] if config_required else [
                {
                    "id": item.get("id"),
                    "name": item.get("name"),
                    "display_name": item.get("display_name") or item.get("name"),
                    **({"playback_status": item["playback_status"]} if "playback_status" in item else {}),
                    **({"playback_message": item["playback_message"]} if "playback_message" in item else {}),
                }
                for item in inputs if item.get("enabled", True) is not False
            ],
            "shortcuts": [] if config_required else [
                {field: shortcut.get(field) for field in ("id", "name", "source")}
                for shortcut in config.get("shortcuts", [])
            ],
            # Which installation this is, for apps that look for it again (null without an updater).
            "installation_id": self.installation_id(),
            "revision": payload.get("revision"),
            "epoch": payload.get("epoch"),
        }

    def _config_state_view(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Configuration page live view: advanced sound values, resolved inputs, backend status."""
        config: dict[str, Any] = payload.get("config") or {}
        state: dict[str, Any] = payload.get("state") or {}
        resolved = payload.get("resolved_inputs")
        if resolved is None:
            resolved = resolve_input_names(config.get("inputs", []), self._read_playback_snapshot())
        return {
            "api_version": 1,
            "config_required": bool(payload.get("config_required")),
            "backend_status": payload.get("backend_status"),
            "backend": config.get("backend") or {},
            "effective_backend": backend_endpoint_metadata(coerce_russound_config(config)),
            "zones": [
                {
                    field: zone.get(field)
                    for field in ("controller", "zone", "name", "bass", "treble", "balance", "loudness", "turn_on_volume")
                }
                for zone in state.get("zones", [])
            ],
            "resolved_inputs": resolved,
            "revision": payload.get("revision"),
            "epoch": payload.get("epoch"),
        }

    def _with_input_names(self, payload: dict[str, Any]) -> dict[str, Any]:
        config: dict[str, Any] = payload.get("config") or {}
        inputs: list[dict[str, Any]] = config.get("inputs", [])
        if not any("playback_output" in item for item in inputs):
            return payload
        return {**payload, "resolved_inputs": resolve_input_names(inputs, self._read_playback_snapshot())}

    def _with_playback_editor(self, payload: dict[str, Any]) -> dict[str, Any]:
        playback = self._read_playback_snapshot()
        outputs: list[dict[str, Any]] = []
        for agent in playback["agents"]:
            snapshot: dict[str, Any] = agent.get("snapshot") or {}
            for output in snapshot.get("outputs", []):
                selection: dict[str, Any] = output.get("selection") or {}
                outputs.append({
                    "agent_id": agent["agent_id"], "output_id": output["id"],
                    "label": output["label"], "station_name": selection.get("label"),
                    "available": agent["status"] == "ok" and not snapshot.get("stale", False),
                })
        config: dict[str, Any] = payload.get("config") or {}
        return {
            **payload,
            "playback_outputs": outputs,
            "resolved_inputs": resolve_input_names(config.get("inputs", []), playback),
        }

    def record_frontend_event(self, ip_address: str, path: str, payload: dict[str, Any]) -> None:
        entry: dict[str, Any] = {
            "timestamp": self._timestamp(),
            "ip": ip_address,
            "path": path,
            "payload": payload,
        }
        with self._event_history_lock:
            self._event_history.appendleft(entry)
        logging.info(
            "UI interaction path=%s host=%s",
            path,
            ip_address,
        )

    def build_status_payload(self) -> dict[str, Any]:
        return {
            "connected_clients": self.build_client_status_payload()["connected_clients"],
            "recent_events": self.build_history_status_payload()["recent_events"],
        }

    def build_client_status_payload(self) -> dict[str, Any]:
        """List connected clients, one entry per browser session (tabs of one browser share a session)."""
        sessions: dict[str, dict[str, Any]] = {}
        with self._event_clients_lock:
            for client in sorted(self._event_clients.values(), key=lambda entry: entry["id"]):
                session_key = client["session_id"] or f"stream-{client['id']}"
                stream_count = sessions[session_key]["streams"] + 1 if session_key in sessions else 1
                sessions[session_key] = {
                    "id": client["id"],
                    "ip": client["ip"],
                    "connected_at": client["connected_at"],
                    "user_agent": client["user_agent"],
                    "session_id": client["session_id"],
                    "streams": stream_count,
                }
        return {"connected_clients": list(sessions.values())}

    def build_host_status_payload(self) -> dict[str, Any]:
        """Validated host facts per configured playback agent; cached, never probing the network.

        Without an agent that delivers them (none configured, or none answering), the updater's
        facts about this Pi are shown instead (installer plan, H1); the agent's are preferred.
        """
        hosts = [dict(client.host_snapshot(), source="agent") for client in self._playback_clients]
        if not any(host["status"] == "ok" and host["host"] for host in hosts):
            fallback = self._updater_host_snapshot()
            if fallback is not None:
                hosts.append(fallback)
        return {"api_version": 1, "configured": bool(hosts), "hosts": hosts}

    def _updater_host_snapshot(self) -> dict[str, Any] | None:
        if not self.updater.configured():
            return None
        if self._updater_host_thread is None:
            self._updater_host_thread = threading.Thread(target=self._poll_updater_host, daemon=True,
                                                         name="updater-host")
            self._updater_host_thread.start()
        with self._updater_host_lock:
            state = dict(self._updater_host)
        if state["status"] == "unsupported":
            return None  # an updater without host facts (older tooling): show nothing rather than an error
        received = state.pop("received")
        stale = received is not None and time.monotonic() - received > UPDATER_HOST_STALE_SECONDS
        return {"agent_id": None, "source": "updater", "stale": stale, **state}

    def installation_id(self) -> str | None:
        """The installation ID from the updater, cached; None without an updater or before its answer."""
        if self._installation_id_thread is None and self.updater.configured():
            self._installation_id_thread = threading.Thread(target=self._poll_installation_id, daemon=True,
                                                            name="installation-id")
            self._installation_id_thread.start()
        return self._installation_id

    def _current_installation_id(self) -> str | None:
        """Like installation_id(), but asks the updater right away when nothing is cached yet.

        A restore must never take another Pi's ID only because the cache was still empty.
        """
        cached = self.installation_id()
        if cached is not None or not self.updater.configured():
            return cached
        try:
            value = self.updater.status(include_review=False).get("installation_id")
        except (UpdaterUnavailable, UpdaterRefused, OSError, ValueError):
            return None
        if value:
            self._installation_id = value
        return value

    def _poll_installation_id(self) -> None:
        while not self._shutdown_requested.is_set():
            try:
                value = self.updater.status(include_review=False).get("installation_id")
            except (UpdaterUnavailable, UpdaterRefused, OSError, ValueError):
                value = None
            if value:
                self._installation_id = value
            self._shutdown_requested.wait(INSTALLATION_ID_POLL_SECONDS if value else INSTALLATION_ID_RETRY_SECONDS)

    def _poll_updater_host(self) -> None:
        while True:
            try:
                host = snapshot_view(validate_host_response(self.updater.host()))
                update = {"status": "ok", "error": None, "host": host, "received": time.monotonic(),
                          "last_success_at": self._timestamp()}
            except UpdaterRefused:
                update = {"status": "unsupported", "error": None, "host": None, "received": None}
            except (UpdaterUnavailable, ValueError, TypeError) as error:
                update = {"status": "unavailable", "host": None, "received": None,
                          "error": {"code": "updater_unavailable", "message": str(error)[:200]}}
            with self._updater_host_lock:
                self._updater_host.update(update)
            time.sleep(UPDATER_HOST_POLL_SECONDS)

    def build_overview_payload(self) -> dict[str, Any]:
        """Component and audio sections from cached data only; nothing here probes hosts or hardware."""
        moment = status_overview.now()
        payload = self._read_state_payload()
        config = payload.get("config") if isinstance(payload.get("config"), dict) else None
        observed = self.controller.backend_health_observed_at()
        observed_age = observed_at = None
        if observed is not None:
            observed_at = datetime.fromtimestamp(observed, timezone.utc).isoformat(timespec="seconds")
            seconds = max(0, int(time.time() - observed))
            observed_age = "just now" if seconds < 4 else f"{seconds} s ago" if seconds < 120 else f"{seconds // 60} min ago"
        with self._event_clients_lock:
            clients = len({client["session_id"] or f"stream-{client['id']}" for client in self._event_clients.values()})
        sections = [
            status_overview.web_section(
                uptime_seconds=int(time.monotonic() - self._started_monotonic),
                runtime="container" if Path("/.dockerenv").exists() else "native",
                revision=os.environ.get("RUSSOUND_BUILD_REVISION"), clients=clients,
                build_time=os.environ.get("RUSSOUND_BUILD_TIME"), build_source=os.environ.get("RUSSOUND_BUILD_SOURCE"),
                image=os.environ.get("RUSSOUND_BUILD_IMAGE"), version=os.environ.get("RUSSOUND_BUILD_VERSION"),
                tls_certificate=self._web_tls_status()),
            status_overview.gateway_section(
                config=config,
                effective_backend=backend_endpoint_metadata(coerce_russound_config(config)) if config else {},
                kind=backend_status_kind(payload.get("backend_status")), observed_age=observed_age,
                observed_at=observed_at),
        ]
        if not self._playback_clients:
            sections.append(status_overview.missing_agent_section())
        for client in self._playback_clients:
            agent = client.snapshot()["agents"][0]
            extra = client.overview_snapshot()
            sections.append(status_overview.agent_section(agent, extra, moment))
            sections.append(status_overview.audio_section(agent, extra["audio"]))
        host_levels = [
            view["overall"] for view in (
                (item.get("host") or {}).get("view") for item in self.build_host_status_payload()["hosts"])
            if isinstance(view, dict) and isinstance(view.get("overall"), str)
        ]
        return {**status_overview.compose(sections, host_levels),
                "generated_at": moment.isoformat(timespec="seconds")}

    def build_history_status_payload(self) -> dict[str, Any]:
        with self._event_history_lock:
            events = list(self._event_history)
        return {"recent_events": events}

    def _timestamp(self) -> str:
        return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _configure_logging(debug: bool) -> None:
    """Configure logging so debug output is emitted to stdout when requested."""
    level = logging.DEBUG if debug else logging.WARNING
    log_file = env_str("RUSSOUND_LOG_FILE")
    file_handler: logging.Handler | None = None
    if log_file:
        from logging.handlers import RotatingFileHandler

        Path(log_file).parent.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(log_file, maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8")
        file_handler.setFormatter(SafeFormatter("%(asctime)s %(levelname)s %(message)s"))
    configure_console(debug, stream=sys.stdout)
    if file_handler is not None:
        logging.getLogger().addHandler(file_handler)
    for logger_name in ("web", "web.russound_backend", "web.russound_connector", "web.russound_controller", "web.russound_state", "web.zone", "web.russound_server"):
        logging.getLogger(logger_name).setLevel(level)
    logging.getLogger("russound.russound").setLevel(logging.DEBUG if debug else logging.WARNING)


def _daemonize_process() -> None:
    """Detach this process from the controlling terminal using double-fork."""
    if os.name != "posix":
        raise RuntimeError("--daemon is only supported on POSIX systems")

    first_pid = os.fork()
    if first_pid > 0:
        print(f"Started Russound daemon (pid {first_pid})")
        os._exit(0)

    os.setsid()

    second_pid = os.fork()
    if second_pid > 0:
        os._exit(0)

    os.chdir("/")
    os.umask(0o027)

    sys.stdout.flush()
    sys.stderr.flush()
    with open(os.devnull, "r", encoding="utf-8") as devnull_in, open(os.devnull, "a", encoding="utf-8") as devnull_out:
        os.dup2(devnull_in.fileno(), sys.stdin.fileno())
        os.dup2(devnull_out.fileno(), sys.stdout.fileno())
        os.dup2(devnull_out.fileno(), sys.stderr.fileno())


def _env_flag(name: str, default: bool = False) -> bool:
    value = env_str(name)
    if value is None:
        return default
    if value.lower() not in {"1", "true", "yes", "on", "0", "false", "no", "off"}:
        raise ValueError(f"{name} must be a boolean (true/false, yes/no, on/off, 1/0)")
    return value.lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    value = env_str(name)
    if value is None:
        return default
    if not value.isascii() or not value.isdecimal() or len(value) > 9:
        raise ValueError(f"{name} must be a nonnegative integer")
    return int(value)



def _backup_changes(saved: dict[str, Any] | None, restored: dict[str, Any]) -> tuple[list[str], bool]:
    """What a restore changes compared with the saved configuration, and whether nothing differs at all.

    The whole configuration is compared, so "the same as now" is only said when it is; the sentences name
    the differences people notice first.
    """
    if saved is None:
        return [], False
    if dataschema.stamp("config", saved) == dataschema.stamp("config", restored):
        return ["The same configuration as now"], True
    lines = []
    for key, label in (("zones", "rooms"), ("inputs", "sources"), ("shortcuts", "shortcuts"), ("controllers", "controllers")):
        before = [item for item in saved.get(key, []) if isinstance(item, dict)]
        after = [item for item in restored.get(key, []) if isinstance(item, dict)]
        if len(before) != len(after):
            lines.append(f"{len(after)} {label} instead of {len(before)}")
        elif key != "controllers":
            renamed = sum(1 for old, new in zip(before, after) if old.get("name") != new.get("name"))
            if renamed:
                lines.append(f"{renamed} {label} renamed" if renamed > 1 else f"1 of the {label} renamed")
    if (saved.get("backend") or {}) != (restored.get("backend") or {}):
        lines.append("Another connection to the controller")
    if not lines:
        lines.append("Other settings differ, for example which rooms show on the Rooms page, stream mappings or notes")
    return lines, False


def main() -> None:
    parser = argparse.ArgumentParser(description="Serve the Russound web controller")
    parser.add_argument("--host")
    parser.add_argument("--port", type=int)
    parser.add_argument("--config", default=env_str("RUSSOUND_CONFIG"))
    parser.add_argument("--state", default=env_str("RUSSOUND_STATE") or str(WEB_ROOT / "russound_state.json"))
    parser.add_argument("--daemon", action="store_true", help="Run the server in the background")
    parser.add_argument("--debug", action=argparse.BooleanOptionalAction, default=None, help="Enable debug logging (the server still uses Waitress)")
    parser.add_argument(
        "--waitress-threads",
        type=int,
        default=None,
        help=f"Worker thread count for Waitress (min {RESERVED_REQUEST_THREADS + 1}, default {DEFAULT_WAITRESS_THREADS})",
    )
    args = parser.parse_args()

    try:
        args.host = args.host if args.host is not None else env_str("RUSSOUND_WEB_HOST") or "0.0.0.0"
        args.port = args.port if args.port is not None else env_port("RUSSOUND_WEB_PORT") or 8000
        args.debug = args.debug if args.debug is not None else _env_flag("RUSSOUND_DEBUG")
        args.waitress_threads = args.waitress_threads if args.waitress_threads is not None else _env_int("RUSSOUND_WAITRESS_THREADS", DEFAULT_WAITRESS_THREADS)
        proxy_count = _env_int("RUSSOUND_TRUSTED_PROXY_COUNT", 0)
        require_https_login = _env_flag("RUSSOUND_REQUIRE_HTTPS_LOGIN")
        if require_https_login and proxy_count < 1:
            # Without a trusted proxy no request is ever secure, so nobody could log in.
            raise ValueError("RUSSOUND_REQUIRE_HTTPS_LOGIN needs the HTTPS proxy: set RUSSOUND_TRUSTED_PROXY_COUNT")
        max_streams = _env_int("RUSSOUND_MAX_EVENT_STREAMS", 0) or None
        tcp_timeout = _env_int("RUSSOUND_TCP_USER_TIMEOUT_SECONDS", DEFAULT_TCP_USER_TIMEOUT_SECONDS)
        if tcp_timeout > MAX_TCP_USER_TIMEOUT_SECONDS:
            raise ValueError(f"RUSSOUND_TCP_USER_TIMEOUT_SECONDS must not exceed {MAX_TCP_USER_TIMEOUT_SECONDS}")
        if not args.host.strip() or not 1 <= args.port <= 65535:
            raise ValueError("Web host must be nonblank and port must be between 1 and 65535")
        if args.waitress_threads <= RESERVED_REQUEST_THREADS:
            raise ValueError(f"Waitress threads must exceed {RESERVED_REQUEST_THREADS}")
        if max_streams is not None and max_streams > args.waitress_threads - RESERVED_REQUEST_THREADS:
            raise ValueError("Maximum event streams exceeds available Waitress workers")
        resolve_backend_endpoint(None)
    except ValueError as error:
        parser.error(str(error))

    if args.daemon:
        _daemonize_process()
    _configure_logging(args.debug)

    server = RussoundHTTPServer(
        args.config,
        args.state,
        allowed_hosts=_split_env_list("RUSSOUND_ALLOWED_HOSTS"),
        allowed_origins=_split_env_list("RUSSOUND_ALLOWED_ORIGINS"),
        trusted_proxy_count=proxy_count,
        max_event_streams=max_streams,
        require_https_login=require_https_login,
        web_tls_status_file=env_str("RUSSOUND_WEB_TLS_STATUS_FILE") or DEFAULT_WEB_TLS_STATUS_FILE,
    )
    if not args.daemon:
        print(f"Listening on http://{args.host}:{args.port}")
        print("Press Ctrl+C to stop the server.")
    try:
        server.run(
            host=args.host,
            port=args.port,
            debug=args.debug,
            waitress_threads=args.waitress_threads,
            tcp_user_timeout_seconds=tcp_timeout,
        )
    except KeyboardInterrupt:
        print("\nShutting down Russound server...")


if __name__ == "__main__":
    main()