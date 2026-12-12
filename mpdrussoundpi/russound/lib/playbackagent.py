from dataclasses import dataclass
from datetime import datetime, timezone
import hmac
import logging
from pathlib import Path
import re
import threading
import time
from uuid import uuid4

from flask import Flask, Response, jsonify, request
from werkzeug.exceptions import HTTPException

from .audioinfo import describe_audio
from .hostinfo import HostCollector
from .mpdbackend import BackendError, MPDBackend
from .playbackstatus import OutputObservation, PlaybackCollector
from .playbackoperations import ACTIONS, FAVORITE_ACTIONS, OperationError, OperationManager
from .stations import Station
from mpdrussoundpi.common.servicecredentials import validate_service_token


AUDIO_REFRESH_INTERVAL_SECONDS = 20.0


@dataclass(frozen=True)
class CachedInventory:
    revision: int = 0
    config_revision: str | None = None
    published_at: str | None = None
    monotonic: float = 0
    outputs: tuple[OutputObservation, ...] | None = None
    error_code: str = "snapshot_unavailable"
    controls: tuple[tuple[str, str, str, bool], ...] = ()
    favorites: tuple[Station, ...] | None = None
    control_revision: str | None = None


class AgentObserver:
    """Background reads only; HTTP readers take one immutable publication."""

    def __init__(
        self, config_path: str | Path, *, backend: MPDBackend | None = None,
        controls_enabled: bool = False,
    ) -> None:
        self.config_path = config_path
        self.backend = backend
        self._lock = threading.Lock()
        self._cache = CachedInventory()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._collector: PlaybackCollector | None = None
        self._config_due = 0.0
        self._config_delay = 2.0
        self._audio_due = 0.0
        self._due: dict[str, float] = {}
        self._delays: dict[str, float] = {}
        self._failed = False
        self.controls_enabled = controls_enabled
        self._controls: tuple[tuple[str, str, str, bool], ...] = ()
        self._favorites: tuple[Station, ...] | None = None
        self._control_revision: str | None = None
        self._audio_info: tuple[str, dict[str, object]] | None = None
        # Outputs to observe at once, None for the runtime state alone; filled by observe_now from other threads.
        self._requested: set[str | None] = set()
        self._urgent: set[str] = set()

    def observe_now(self, output_id: str | None = None) -> None:
        """Read the runtime state, and the output's playback, at the next tick instead of on schedule.

        Called after an operation changed them, so a station change is seen within a tick rather than up to two
        observation cycles later.
        """
        with self._lock:
            self._requested.add(output_id)

    def snapshot(self) -> CachedInventory:
        with self._lock:
            return self._cache

    def audio_info(self) -> tuple[str, dict[str, object]] | None:
        """The allowlisted audio hardware description of the current configuration revision."""
        with self._lock:
            return self._audio_info

    def _publish(
        self, outputs: tuple[OutputObservation, ...] | None,
        config_revision: str | None = None, error_code: str = "snapshot_unavailable",
    ) -> None:
        with self._lock:
            previous = self._cache
            current = (outputs, config_revision, error_code, self._controls, self._favorites, self._control_revision)
            if current == (
                previous.outputs, previous.config_revision, previous.error_code, previous.controls,
                previous.favorites, previous.control_revision,
            ):
                return
            self._cache = CachedInventory(
                previous.revision + 1, config_revision,
                datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                time.monotonic(), outputs, error_code, self._controls,
                self._favorites, self._control_revision,
            )
        if previous.error_code != error_code or previous.config_revision != config_revision:
            logging.getLogger("russound.health").info("Agent inventory transition: %s", error_code)
        if outputs is not None:
            old = {output.id: output for output in previous.outputs or ()}
            for output in outputs:
                prior = old.get(output.id)
                if prior is None or prior.playback.status != output.playback.status:
                    logging.getLogger("russound.health").info("Output %s playback observation: %s", output.id, output.playback.status)

    def tick(self) -> None:
        """One scheduler iteration; never called by a request handler."""
        now = time.monotonic()
        with self._lock:
            requested, self._requested = self._requested, set()
        if requested:
            self._config_due = min(self._config_due, now)
            self._urgent.update(identity for identity in requested if identity is not None)
        if now >= self._config_due:
            replacement = None
            try:
                if self.backend is None:
                    self.backend = MPDBackend(self.config_path)
                configuration, streams, revision = self.backend.configuration_snapshot()
                config_revision = revision
                with self._lock:
                    current = self._audio_info
                if current is None or current[0] != config_revision:
                    # A description problem must never disturb the playback inventory path.
                    try:
                        description: dict[str, object] | None = describe_audio(configuration)
                    except (AttributeError, KeyError, TypeError, ValueError):
                        description = None
                    with self._lock:
                        self._audio_info = None if description is None else (config_revision, description)
                self._favorites, _, self._control_revision = self.backend.favorites()
                if self.controls_enabled:
                    revision, self._controls = self.backend.operation_inventory()
                if self._collector is None or revision != self._collector.config_revision:
                    replacement = PlaybackCollector(self.backend)
                else:
                    # Station, gain and intention live in playback.json; keep probes across those edits.
                    self._collector.apply_state(streams)
            except (BackendError, OSError, ValueError):
                self._favorites = self._control_revision = None
                with self._lock:
                    self._audio_info = None
                self._publish(None, error_code="configuration_invalid")
                old, self._collector = self._collector, None
                if old is not None:
                    old.close()
                self._config_due = time.monotonic() + self._config_delay
                self._config_delay = min(30.0, self._config_delay * 2)
            else:
                if replacement is not None:
                    old = self._collector
                    self._collector = replacement
                    self._due.clear()
                    self._delays.clear()
                    self._audio_due = 0
                    self._publish(replacement.snapshot(), replacement.config_revision, "ok")
                    if old is not None:
                        old.close()
                self._config_delay = 2
                self._config_due = time.monotonic() + 2
        collector = self._collector
        if collector is None:
            return
        outputs = collector.snapshot()
        previous = {output.id: output for output in self.snapshot().outputs or ()}
        for output in outputs:
            prior = previous.get(output.id)
            if prior is None or prior.playback != output.playback:
                delay = self._delays.get(output.id, 2.0)
                if output.playback.status == "error":
                    self._due[output.id] = now + delay
                    self._delays[output.id] = min(delay * 2, 30)
                else:
                    self._due[output.id] = now + 2
                    self._delays[output.id] = 2
        self._publish(outputs, collector.config_revision, "ok")
        known = {output.id for output in outputs}
        self._urgent &= known
        for identity in tuple(self._urgent):
            # A running observation may have read MPD before the change: wait for it, then observe again.
            if not collector.playback_running(identity):
                self._due[identity] = now
                self._urgent.discard(identity)
        audio = now >= self._audio_due
        eligible = tuple(output.id for output in outputs if now >= self._due.get(output.id, 0))
        if eligible:
            collector.refresh(output_ids=eligible)
        if audio:
            # Audio work uses its own pool even when an MPD is backing off.
            collector.refresh(audio=True, playback=False)
            self._audio_due = now + AUDIO_REFRESH_INTERVAL_SECONDS

    def start(self) -> None:
        if self._thread is not None or self._stop.is_set():
            raise RuntimeError("Observer cannot be restarted")
        self._thread = threading.Thread(target=self._run, name="agent-observer")
        self._thread.start()

    def _run(self) -> None:
        try:
            while not self._stop.is_set():
                self.tick()
                self._stop.wait(0.1)
        except Exception:
            logging.error("Agent observer stopped unexpectedly", exc_info=False)
            self._failed = True
            self._publish(None, error_code="snapshot_unavailable")

    def close(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join()
        if self._collector is not None:
            self._collector.close()
            self._collector = None
        if self._failed:
            raise RuntimeError("Agent observer failed unexpectedly")


def create_app(
    observer: AgentObserver, agent_id: str, token: str,
    operations: OperationManager | None = None,
    host: HostCollector | None = None,
    audio: bool = False,
) -> Flask:
    if re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", agent_id) is None:
        raise ValueError("Invalid agent identity")
    validate_service_token(token)
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 2048
    epoch = uuid4().hex
    identity: dict[str, object] = {"api_version": 1, "agent_id": agent_id, "epoch": epoch}
    messages = {
        "unauthorized": "Service authentication required.",
        "invalid_request": "Request is malformed.",
        "route_not_found": "Route does not exist.",
        "output_not_found": "Output is not configured.",
        "favorites_unavailable": "Station favorites are unavailable.",
        "method_not_allowed": "Method is not supported.",
        "configuration_invalid": "Playback configuration is invalid or unavailable.",
        "snapshot_unavailable": "Playback snapshot is unavailable.",
        "internal_error": "Internal agent error.",
    }

    def error(code: str, status: int) -> tuple[Response, int]:
        response = jsonify(api_version=1, error={
            "code": code, "message": messages[code], "retryable": status >= 500,
        })
        if status == 405:
            response.headers["Allow"] = (
                "POST" if operations is not None and request.path.endswith("/operations")
                and (request.path.startswith("/v1/outputs/") or request.path == "/v1/favorites/operations")
                else "GET, HEAD"
            )
        return response, status

    @app.before_request
    def authenticate() -> tuple[Response, int] | None:
        supplied = request.headers.get("Authorization", "")
        if not supplied.isascii() or not hmac.compare_digest(supplied, "Bearer " + token):
            response, status = error("unauthorized", 401)
            response.headers["WWW-Authenticate"] = "Bearer"
            return response, status
        if request.query_string:
            return error("invalid_request", 400)
        if request.method != "POST" and (request.content_length or request.headers.get("Transfer-Encoding")):
            return error("invalid_request", 400)
        return None

    @app.after_request
    def headers(response: Response) -> Response:
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.errorhandler(HTTPException)
    def http_error(exception: HTTPException) -> tuple[Response, int]:
        code = exception.code or 500
        if code >= 500:
            logging.error("Agent HTTP protocol error")
            return error("internal_error", code)
        return error({404: "route_not_found", 405: "method_not_allowed"}.get(code, "invalid_request"), code)

    @app.errorhandler(Exception)
    def unexpected_error(exception: Exception) -> tuple[Response, int]:
        logging.error("Agent HTTP request failed unexpectedly: %s", type(exception).__name__)
        return error("internal_error", 500)

    @app.get("/v1/health", provide_automatic_options=False)
    def health() -> Response:
        return jsonify(**identity, status="alive")

    @app.get("/v1/capabilities", provide_automatic_options=False)
    def capabilities() -> Response:
        response: dict[str, object] = dict(identity, read_features=[
            "inventory", "playback", "now_playing", "audio_diagnostics",
            *(["host_info"] if host is not None else []),
            *(["audio_info"] if audio else []),
        ], write_operations=[
            action for action in ACTIONS
            if operations is not None
            and (
                action not in ("set_tunein_station", *FAVORITE_ACTIONS)
                or operations.tunein_selection_enabled
            )
        ])
        if operations is not None:
            response["operation_retention_seconds"] = 86400
            response["gain_limits"] = {"slider_min_db": -60, "max_db": 0, "step_db": 0.1}
        return jsonify(response)

    if host is not None:
        @app.get("/v1/host", provide_automatic_options=False)
        def host_information() -> Response:
            # Cached facts only; reads never run a probe.
            return jsonify(**identity, **host.snapshot())

    if audio:
        @app.get("/v1/audio", provide_automatic_options=False)
        def audio_information() -> Response | tuple[Response, int]:
            cached = observer.audio_info()
            if cached is None:
                return error("snapshot_unavailable", 503)
            revision, description = cached
            return jsonify(**identity, config_revision=revision, **description)

    def inventory(output_id: str | None = None) -> Response | tuple[Response, int]:
        if output_id is not None and re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", output_id) is None:
            return error("invalid_request", 400)
        cached = observer.snapshot()
        if cached.outputs is None:
            return error(cached.error_code, 503)
        now = time.monotonic()
        outputs = [output.to_dict(now) for output in cached.outputs]
        controls = {key: (revision, state, has_station) for key, revision, state, has_station in cached.controls}
        for output in outputs:
            key = str(output["id"])
            if key in controls:
                revision, state, has_station = controls[key]
                output["control_revision"] = revision
                output["control"] = {"mode": "manual", "desired_state": state, "has_station": has_station}
        age = max(0, int((now - cached.monotonic) * 1000))
        envelope: dict[str, object] = {
            **identity, "revision": cached.revision, "config_revision": cached.config_revision,
            "snapshot_at": cached.published_at, "snapshot_age_ms": age, "stale": age >= 10000,
        }
        if output_id is None:
            return jsonify(**envelope, outputs=outputs)
        for output in outputs:
            if output["id"] == output_id:
                return jsonify(**envelope, output=output)
        return error("output_not_found", 404)

    @app.get("/v1/favorites", provide_automatic_options=False)
    def favorites() -> Response | tuple[Response, int]:
        cached = observer.snapshot()
        if cached.favorites is None:
            return error("favorites_unavailable", 503)
        return jsonify(
            **identity, config_revision=cached.config_revision,
            control_revision=cached.control_revision,
            favorites=[station.public() for station in cached.favorites],
        )

    app.add_url_rule("/v1/outputs", view_func=inventory, methods=["GET"], provide_automatic_options=False)
    app.add_url_rule("/v1/outputs/<output_id>", view_func=inventory, methods=["GET"],
                     provide_automatic_options=False)
    if operations is not None:
        @app.errorhandler(OperationError)
        def operation_error(exception: OperationError) -> tuple[Response, int]:
            logging.warning("Agent operation request rejected: %s", exception.code)
            return jsonify(api_version=1, error=exception.payload()), exception.status

        @app.post("/v1/outputs/<output_id>/operations", provide_automatic_options=False)
        def submit_operation(output_id: str) -> tuple[Response, int]:
            if not request.is_json:
                return error("invalid_request", 400)
            operation = operations.submit(output_id, request.get_json())
            response = jsonify(**identity, operation=operation)
            response.headers["Location"] = f"/v1/operations/{operation['id']}"
            return response, 202

        @app.post("/v1/favorites/operations", provide_automatic_options=False)
        def submit_favorites_operation() -> tuple[Response, int]:
            if not request.is_json:
                return error("invalid_request", 400)
            operation = operations.submit_favorites(request.get_json())
            response = jsonify(**identity, operation=operation)
            response.headers["Location"] = f"/v1/operations/{operation['id']}"
            return response, 202

        @app.get("/v1/operations/<operation_id>", provide_automatic_options=False)
        def get_operation(operation_id: str) -> Response:
            return jsonify(**identity, operation=operations.get(operation_id))
    return app
