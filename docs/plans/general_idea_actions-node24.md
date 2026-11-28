# Idea: GitHub Actions on Node.js 24

Status: **idea** (2026-11-28, noted by the user during the `v0.9.1` release run).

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
