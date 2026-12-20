# Idea: guided diagnostics and recovery guidance

Status: **idea, not scheduled or authorized for implementation** (2026-11-12).

## Goal

Help users understand which link in the deployment is failing and what to do
next, using a clear, read-only diagnostic flow available from Status and setup.
Avoid requiring a user to interpret raw service logs for common problems.

## Candidate flow

Show independently evaluated checks with timestamps, provenance and explicit
*healthy*, *failed*, *stale*, *unknown* and *not configured* states:

1. Web application is reachable and configuration is valid.
2. Configured gateway is reachable; separately, the physical Russound
   controller responds. A listening ser2net port is not controller health.
3. Each configured playback agent is reachable and authenticated, with fresh
   observations; show failure independently for each agent.
4. Each configured MPD/audio output's reported playback, route and readiness
   status, without implying audio is audible from route readiness alone.

Supply concise next steps specific to the actual failure, for example checking
the physical controller and serial cable when the gateway is reachable but the
controller is silent. Distinguish missing hardware, unknown facts and failure;
do not claim a precise root cause from a symptom alone. Link to the corresponding
configuration field or deployment overview when appropriate.

The 2026-11-12 [source-outage test](./general_done_mpd-web-integration.md#additional-acceptance-evidence-2026-11-12)
found that the API reported an MPD playback error while the dashboard showed
the affected output as stopped without displaying that error. This immediate
dashboard issue was fixed and rechecked; guided diagnostics can build on it
with more specific, safe troubleshooting guidance.

Reuse cached observations, effective configuration and shared component
identity from [deployment status](./general_done_deployment-status-overview.md)
and [inline overrides](./web_done_effective-config-overrides.md). Provide a
bounded manual refresh only if its effects are clear, and avoid per-browser
duplicated polling. Verify whether each existing check is passive or sends
read-only protocol requests before describing it as non-invasive. Never send
state-changing commands, restart a service or alter playback as a diagnostic.

An unresponsive web process cannot render its own page; document an external
fallback for that case rather than showing a misleading “web healthy” result.
Protect operational details and redact secrets under the overview's disclosure
policy. Actual recovery actions belong to the separately authorized
[restart idea](./general_done_update-status-and-restarts.md), not diagnostics.

## Candidate: watchdog events

From the closed [playback stability follow-up](./mpd_done_playback-stability-follow-up.md)
(2026-12-01): the playback watchdog restarts frozen outputs and escalates to the
audio stack, but its bounded history lives only in its state file on the Pi. A
diagnosis could show it (recent restarts, deferrals, escalations, with their age),
read-only through the agent's read API and never triggering a recovery itself.

## Candidate: clock and network problems

Added 2026-12-19 from the [1.0.0 release plan](./general_open_release-1-0-0.md):
explain a wrong clock (no NTP after a move, certificates "not yet valid") and
network problems (no DNS, no route, an address that changed) in words, with what
to do, instead of leaving them to the logs.

## Decisions and acceptance

- [ ] Define the first supported checks, source and freshness thresholds,
  actionable messages, supported deployments and manual-check permissions.
- [ ] Cover offline web fallback, missing configuration, unreachable gateway,
  silent controller, unavailable or stale agent, broken audio route and
  recovery; test partial failures independently and avoid false healthy states.
- [ ] Verify checks are bounded and non-mutating, shared across tabs, accessible
  on mobile and keyboard, and safe when sensitive details are disallowed.
- [ ] Confirm results against independent observations on Pi and supported
  alternative deployments, recording unavailable hardware as unverified.
