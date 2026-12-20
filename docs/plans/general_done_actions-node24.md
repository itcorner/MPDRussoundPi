# Idea: GitHub Actions on Node.js 24

Status: **done** (2026-12-01). All eight pinned actions declare `runs.using: node24`
(see the update below). The full develop images run of 2026-12-01 (validation,
images, development publication) has **no** Node.js 20 warning in any job. The
release jobs (`publication-plan`, `publish-release`) are in the same workflow and
use the same actions, so a release candidate run adds no further action to
verify. Noted by the user during the `v0.9.1` release run (2026-11-28).

## Problem

Every workflow run shows warnings such as (9 in the `v0.9.1` images run):

> Node.js 20 is deprecated. The following actions target Node.js 20 but are
> being forced to run on Node.js 24: actions/checkout@34e1148…,
> actions/setup-node@49933ea…

([GitHub changelog, 2025-09-19](https://github.blog/changelog/2025-09-19-deprecation-of-node-20-on-github-actions-runners/)).
The runs still pass, but the pinned actions run on a runtime they were not
released for, and a later runner change may stop them.

## Scope

- `actions/checkout` pinned at `34e1148…` (v4.3.1) and `actions/setup-node`
  at `49933ea…` (v4), in all workflows under `.github/workflows/`.
- Check the other pinned actions (download/upload-artifact, docker/setup-*) for
  the same warning in a full images run.

## Approach

Move each action to a release that targets Node.js 24, pinned again by full
commit SHA with the version as a comment (as today). Verify with one develop
push run (validation, images, development publication) and one release
candidate run, and confirm the warnings are gone. The policy test that requires
SHA pins must still pass.

## Update (2026-11-28)

All nine pinned actions targeted Node.js 20 (checkout, setup-node,
setup-python, download-artifact, upload-artifact, build-push-action,
setup-buildx-action, setup-qemu-action). Each moved to its newest release,
whose `action.yml` declares `runs.using: node24`, pinned by full commit SHA:

| Action | From | To |
|---|---|---|
| actions/checkout | v4.3.1 | v7.0.1 |
| actions/setup-node | v4 | v7.1.0 |
| actions/setup-python | v5 | v7.1.0 |
| actions/download-artifact | v4.3.0 | v8.0.2 |
| actions/upload-artifact | v4 | v7.0.2 |
| docker/build-push-action | v6 | v7.4.0 |
| docker/setup-buildx-action | v3 | v4.4.1 |
| docker/setup-qemu-action | v3 | v4.4.0 |

Breaking changes checked against the inputs the workflows use:

- download-artifact v5 changed the path only for single downloads by artifact
  ID; ours download by name or pattern. v8 fails on a digest mismatch instead
  of warning, which is the stricter behaviour we want.
- setup-python v7 removed `pip-install`, setup-buildx v4 deprecated inputs,
  build-push v7 the `DOCKER_BUILD_*` variables: none is used.
- upload-artifact v7 adds opt-in unzipped uploads (`archive: false`); not used.
- All need Actions Runner 2.327.1 or newer; GitHub-hosted runners have it.

Open: confirm no Node.js 20 warning and green results in a develop push run
(validation, images, development publication) and a release candidate run.
