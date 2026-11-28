# Idea: installer for new installations (target 1.0.0)

Status: **idea** (2026-11-28). Agreed direction with the user: release `0.9.0`
after the [fresh installation acceptance](general_done_fresh-install-acceptance.md)
has documented its gaps (fixing only what `0.9.0` itself requires), then build
the installer and the [guided first-time setup](general_open_guided-first-time-setup.md)
for `1.0.0`. The fresh installation result will set the priorities and refine
this document into a plan.

## Problem

Updates of an existing installation are reviewed, backed up and reachable from
the Status page. A new installation is not: from an empty Raspberry Pi OS it
needs manual package installation, a hand-rendered Compose baseline, prepared
directories, owners and secrets, a hand-written web configuration, and it has no
supported way to install the native audio stack at all (the former `init,new`
activation is disabled). Guided setup alone does not change that: by its own
plan it configures the web application and is "not an installer".

## Three parts

| Part | What it does | Today |
|---|---|---|
| **1. Setup playbook** | One reviewed entry point for a new Pi: base packages (Docker CE with Compose, Caddy, nftables, MPD, PipeWire, Git, Python venv) with a fixed, minimal package list; the service account, directories and owners; the rendered Compose baseline and target spec; then the existing plays (tooling bootstrap, mDNS, HTTPS, updater) and the first operator deploy with an **empty** configuration. Refuses a host that already has an installation. | Separate plays exist for tooling, mDNS, HTTPS and the updater; packages, directories, Compose baseline and spec are manual. |
| **2. Native activation runner** | Installs and activates the audio side (MPD units, PipeWire configuration, supervisor, playback agent, TLS proxy, egress filter) through the same review, backup and recovery contract as the Docker deployment; on an empty host it is a first install, on an existing one an update. | `setup-musicpi.yml` stages only; the agent, proxy and egress plays exist; activation is blocked. |
| **3. Guided setup** | The browser journey for controllers, rooms, inputs and the optional playback mapping, starting from the empty configuration that part 1 deploys. | Open plan (I0 to I7), foundations done. |

Part 1 needs plan item I4 (truthful first install with an absent
configuration) from the guided setup plan; parts 1 and 3 meet there.

## Principles

- **The same contracts as updates.** Every step is reviewed before it changes
  the host, keeps evidence, and never deletes or overwrites an existing
  installation; a partial first install can be resumed or removed explicitly.
- **Minimal host.** Raspberry Pi OS Lite, an explicit package list, no
  desktop or recommended extras that the appliance does not use; the list is
  documented and tested.
- **No secrets in the controller repository.** Generated credentials stay on
  the Pi; only public material (the web CA certificate) is copied back.
- **Several Pis.** Per-host controller files (inventory, known hosts, target
  spec, CA copy) instead of the fixed `musicpi` paths, so a second installation
  never overwrites the first one's files (the fresh installation test works
  around this by hand).

## Open questions

- Ansible on the controller (as today) or an installer run on the Pi itself
  (for example from a release archive), so that no controller is needed?
- New installations default to the Stable channel (release channels plan,
  decision 4): the first deploy resolves `latest` instead of a version.
- Wi-Fi bootstrap for a Pi without a network configuration
  ([idea](general_idea_wifi-bootstrap.md)): part of the installer or separate?
- Order for `1.0.0`: the fresh installation gaps decide whether the setup
  playbook or the activation runner comes first; guided setup can proceed in
  parallel up to I3.
