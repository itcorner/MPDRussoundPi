# Idea: moving the installation to another network

Status: **done** (2026-12-20): 1.0.0 supports delivery to a normal home network
(decision D1 of the [release plan](./general_open_release-1-0-0.md#open-decisions), owner 2026-12-19). The
undecided aspects 4 to 8 and per-interface routing moved to the
[networks idea](./general_idea_networks-beyond-a-home-network.md); the supported
networks and the operator's address change are in the
[install guide](../documentation/install-new-pi.md#which-networks-work).

Earlier status (2026-12-01; idea since 2026-11-21). Three aspects are implemented
(below: web certificate, agent by name, egress DNS resolver); the others remain
proposals without a decision: Docker ranges versus the new LAN (4), clock (5), operator and user
access (6), special networks (7) and the Wi-Fi hotspot interaction (8).
Proposed designs for the web UI certificate and the web to agent path were added
on 2026-11-29 ([aspect 9](#9-web-ui-certificate-follows-the-addresses-proposed-2026-11-29)
and [aspect 2](#2-proxy-site-certificate-and-allowlist-items-2-to-4)); not implemented. This page inventories everything in the current
installation that depends on the network it was deployed on, describes what
breaks when the network changes and collects directions to fix it. Facts marked
*verified* were read from the reference Pi on 2026-11-21 (read-only, no
changes); items marked *to verify* are inferences that still need a test.

## Goal

Let the system keep working, with a small and reviewed set of actions or none
at all, when the network around it changes. Getting the Pi onto the new Wi-Fi
is a separate problem: [Wi-Fi bootstrap](./general_done_wifi-bootstrap.md).
This idea starts after the Pi is online and asks what else has to follow.

## What counts as a network change

| ID | Scenario | What changes |
|---|---|---|
| S1 | Same network, new lease | The router hands out a different IP (24 h DHCP leases; no reservation known). |
| S2 | Router replaced or reconfigured | New subnet, gateway and DNS server; same site. |
| S3 | Relocation | Another building: new subnet, DNS, possibly IPv6, different Internet quality. |
| S4 | Unusual networks | Phone hotspot, guest or hotel Wi-Fi with a login page, client isolation, networks that block NTP. |
| S5 | Interface change | Ethernet plugged in (the Pi has `eth0` and autoconnects it), or the Wi-Fi hotspot mode of the Wi-Fi bootstrap becomes active for a while. |

## What is tied to the network (verified 2026-11-21)

Update 2026-11-29 (fresh test card, same address): S5 has happened there.
Since 2026-11-28 `eth0` is connected at `192.168.1.97/24` and holds the default
route; `wlan0` keeps `192.168.1.105`, which the installer recorded as the
controller and agent address. The proxy allowlist on that card is
`172.18.0.0/16 192.168.1.105/32` (Compose network `russound_default`, web
container `172.18.0.3`, gateway `172.18.0.1`; `docker0` is `172.17.0.1`), and
Caddy listens on `*:8443`. Docker 29.10.1.

Reference Pi: `wlan0` at `192.168.1.105/24` from DHCP (lease 86400 s), gateway
and DNS server `192.168.1.1`, search domain `home.itcorner.net`.

| # | Item | Where it is set | Current value | Breaks when |
|---|---|---|---|---|
| 1 | Pi address | NetworkManager profile `heimnetz`, method `auto` (DHCP) | `192.168.1.105`; router reservation unknown | S1 to S5: every item below depends on it |
| 2 | Playback proxy site and certificate | Caddy site address in `/etc/caddy/mpdrussoundpi-playback-agent.Caddyfile`; self-signed certificate | Site `https://192.168.1.105:8443` (Caddy listens on all addresses, `*:8443`); certificate subject and only SAN `IP:192.168.1.105`, valid 2026-10-16 to 2027-10-16 | Address change: the certificate no longer matches the name the web app uses |
| 3 | Proxy source allowlist | `remote_ip` in the same Caddyfile | `192.168.1.0/24 172.18.0.0/16 172.19.0.0/16 10.231.84.0/28` | New LAN subnet: the LAN entry is wrong; the web container presumably reaches Caddy from the Docker bridge entry (to verify) |
| 4 | Web app to agent URL and trust | `RUSSOUND_PLAYBACK_AGENTS` in the web container; part of the reviewed deployment spec | URL `https://192.168.1.105:8443`, `tls_ca_file` pinned to the proxy certificate | Address change: connection fails (name mismatch) or goes to the wrong host |
| 5 | Egress filter DNS exception | `--resolver` argument in `mpdrussoundpi-egress.service`, rendered into an nftables table | `192.168.1.1` only; the filter blocks all private, loopback and special ranges for MPD, so a resolver must be listed explicitly | New or changed DNS server: MPD cannot resolve stream host names |
| 6 | Docker networks | Docker bridges | Active project network `10.231.84.0/28`; also `172.17.0.0/16` (`docker0`), `172.18.0.0/16`, `172.19.0.0/16` and `172.20.0.0/16` (three bridges left over from earlier deployments, link down) | New LAN overlaps one of these ranges: routing conflicts |
| 7 | Clock | `systemd-timesyncd` with Debian pool servers; no RTC (`RTC time: n/a`) | Synchronized, NTP active | Network that blocks NTP or a slow start: wrong time at boot |
| 8 | Operator tooling | `ansible/inventory.yaml` (`ansible_host: 192.168.1.105`), `known_hosts` entries, documentation examples, reviewed target specs | Address `192.168.1.105`, user `musicpi` | Address change: every controller command needs the new address |
| 9 | Access boundary | Web port published on `0.0.0.0:8000`; `RUSSOUND_ALLOWED_HOSTS` unset | Any Host header accepted; no login | Moving to a guest or public network widens who can reach an unauthenticated UI |
| 10 | Russound gateway | `RUSSOUND_BACKEND_HOST=russound-ser2net` on the Compose network | ser2net on the same Pi, serial adapter local | Not affected in this layout; an external or split-host gateway has its own address |
| 11 | Web UI certificate (HTTPS proxy on 443) | `tool/web_tls.py ensure --ip=…`, called by `deploy-web-tls.yml` and its daily renewal timer; the addresses come from `web_tls_ip_addresses`, default `[ansible_host]`, and are written into the timer's unit at deploy time | Fresh card (2026-11-29): SAN `DNS:musicpi`, `DNS:musicpi.local`, `IP:192.168.1.105` (`wlan0`); `eth0` at `192.168.1.97` is missing | Any new or changed address: opening `https://<that address>` shows a certificate warning until the play runs again with new values. `musicpi.local` keeps working on every interface |

Adjacent finding (not caused by relocation): the live proxy certificate was
created 2026-10-16 and expires **2027-10-16**, although the proxy playbook
generates certificates for 3650 days. How this certificate was produced is
unclear; its renewal needs its own item before October 2027.

## What actually happens when the address changes

Observed design facts, effects to verify on a rehearsal system:

- **Playback integration stops, everything else keeps working.** Rooms and
  Russound control go through the local ser2net container and do not use the
  LAN. The web app's link to the agent (items 2 to 4) fails, so playback pages
  show the agent as unavailable. The native agent, supervisor and MPD keep
  running.
- **Streams fall silent after a DNS change** (item 5). The filter rejects
  traffic from the MPD control group to private ranges except the listed
  resolver, so a new DNS server blocks MPD's own name lookups. The agent
  resolves TuneIn stations outside that control group, so station search may
  keep working while playback fails, which would be a confusing partial failure
  (to verify).
- **Hard to see from the UI.** Nothing currently tells the operator that the
  cause is the address or DNS rather than the stream.

## Aspects in detail

### 1. Addressing and name stability

- A router reservation or a static address would keep S1 from happening, but it
  does not help S2 to S5, and it is configuration outside this repository.
- A name (the Pi announces `musicpi` through Avahi) helps people and the
  controller find it, but the proxy certificate and the web container cannot
  rely on it without more work: Docker's resolver does not do mDNS, so the
  container would need the address or an explicit mapping (to verify).
- The Pi's address on the **Docker side** is already chosen by us: the project
  network `10.231.84.0/28` has a fixed gateway address (`10.231.84.1`), and the
  handover that created it checked for route conflicts at that time.

### 2. Proxy site, certificate and allowlist (items 2 to 4)

The web app and the agent are on the same Pi in this layout, yet they talk
through the LAN address. Directions, not exclusive:

- **Do nothing automatic; make re-pointing an explicit reviewed operation.**
  Regenerate the certificate for the new address, update the Caddy site and
  allowlist, update the web deployment spec and redeploy through the reviewed
  operator, then refresh the pinned trust file. Correct, but a long procedure
  that needs a controller, and the Pi is unreachable for web changes in the
  meantime.
- **Decouple from the LAN:** use an address that never changes for the web to
  agent path, for example the Docker bridge gateway (`10.231.84.1`) with its
  own certificate, and drop the LAN site and allowlist entry in this layout.
  Changes the existing split-host design, where another machine reaches the
  agent over the LAN, so it needs its own layout rules.
- **Name instead of address:** a stable local name in the certificate
  (a DNS name SAN) plus a mapping inside the web container. Needs the mapping
  to survive and the name to resolve on the Pi.
- Either way the allowlist must follow the real subnet of any non-Docker
  client; for the single-Pi layout the Docker entries are what matter.

**Implemented 2026-11-29** (with two simplifications of the proposal below: the
certificate names the fixed name *and* the address, so no third step removes the
address; and the audio tool's own health check connects to `127.0.0.1` with the
name, so the allowlist holds the Docker ranges plus `127.0.0.1/32` instead of the
LAN address). Verified beforehand on the fresh card: the web container reaches
the proxy on the host's Docker address (`172.17.0.1:8443`). New installations
connect by name at once (`install_host` writes `"access": "local"`); an installed
Pi switches with `audio-deploy` and `tool.connect_playback` (install guide,
section 9).

**Proposed direction (2026-11-29): a fixed name through the Docker host gateway.**
For the single-Pi layout (web app and agent on the same Pi, today's only
installer layout):

1. The web container gets `extra_hosts: ["mpdrussoundpi-agent:host-gateway"]`.
   Docker resolves `host-gateway` to the host's `docker0` address
   (`172.17.0.1`), independent of the LAN, the interfaces and DHCP. The Compose
   policy already allows `extra_hosts` (`tool/deployment_compose.py`).
2. `RUSSOUND_PLAYBACK_AGENTS` uses `https://mpdrussoundpi-agent:8443` instead of
   the LAN address (`playback_agents_value`), so the value never changes with the
   network.
3. The proxy certificate names `DNS:mpdrussoundpi-agent` instead of
   `IP:<LAN address>`; the Caddy site matches that name. Caddy already listens on
   all addresses, so the container reaches it on `172.17.0.1`; its source
   address stays in the Compose network range that the allowlist contains.
4. The allowlist keeps only the Docker ranges in this layout (the
   `<LAN address>/32` entry exists for the audio tool's own health check, which
   can connect to `127.0.0.1` with the name as SNI instead).
5. The audio spec records the access mode: `local` (this design, the
   installer's default) or `lan` with `proxy_host` for a split layout where
   another machine runs the web app. Only `lan` keeps an address in the
   certificate and needs the reviewed re-pointing operation above.

Migration of an installed Pi, without an interruption of playback beyond the
web deploy: an audio step issues a certificate with both the name and the old
address and lets the Caddy site answer both; the playback connection step
deploys the web app with the new value and `extra_hosts` (a layout change the
operator reviews, as A5 did); a later audio step drops the address. Open:
whether `host-gateway` resolves inside the container on every supported Docker
version (verified only by version here) and how the split layout is tested.
- **Certificate lifetime** belongs here too (see the adjacent finding).

### 3. Egress filter and DNS (item 5)

**Implemented 2026-12-01** (the "follow the network automatically" direction,
constrained to what NetworkManager writes). The egress unit no longer names a
resolver: `playbackegress --resolv-conf /etc/resolv.conf` reads the name servers
the network announced each time it installs the filter (IPv4 and IPv6, scoped
link-local addresses skipped, no resolver = filter without a DNS exception). A
NetworkManager dispatcher hook,
`/etc/NetworkManager/dispatcher.d/90-mpdrussoundpi-egress` (root, `0755`, part of
the egress component, so backed up and restored with it), runs
`systemctl --no-block try-restart mpdrussoundpi-egress.service` on `up`, `down`,
`dhcp4-change`, `dhcp6-change`, `dns-change` and `connectivity-change`. The
nftables table is replaced atomically, so MPD keeps running. The trust is the
same as at install time (the resolver the network announces); only port 53 to
it is allowed, every private range stays blocked. Installed Pis get it with the
next audio step. Use case behind it: a Pi prepared at home and delivered to
another network.

**Streams after a connection change (2026-12-01).** A stream running over a
connection that goes away stops without an error (seen on the test card when
Wi-Fi went down with the cable plugged in: MPD reported `play` with a frozen
position until the watchdog restarted each output after about two minutes). The
same hook now touches `/run/mpdrussoundpi-network-changed`; the playback watchdog
then checks every 2 s for 60 s and restarts an output whose position has not
moved for 10 s since the change, while a default route exists
([settings](../documentation/mpd-headless-deployment.md)).

The unit contains a fixed resolver, `192.168.1.1`. Resolver addresses on other
networks differ (home routers use different gateways, mobile hotspots use their
own, some networks hand out IPv6 or several resolvers), and a router may change
its DHCP-announced resolver without any move. Directions:

- **Follow the network automatically:** read the active resolvers from
  NetworkManager and re-render the nftables table when the connection or its DNS
  changes, using a NetworkManager dispatcher hook (none exists today). Cost: a
  privileged hook that edits the firewall, and a resolver learned from the
  network deserves care, because a hostile network could announce a resolver to
  gain a DNS channel that bypasses the filter.
- **Constrain the choice:** only accept the default gateway or addresses that
  NetworkManager reports for the active connection, never arbitrary ones;
  support IPv6 resolvers and more than one resolver; keep the table consistent
  when the connection drops.
- **Local resolver on the Pi:** MPD talks to a resolver we control, which
  forwards upstream. The filter currently blocks loopback, so it would need
  an explicit exception, and the forwarder becomes another service to keep
  secure and in step with the network.
- **Explicit operation:** treat a resolver change like the address change in
  aspect 2, with a documented command and the same preflight.
- Everything else in the filter is network independent: the blocked ranges are
  fixed and cover private space generally, so no subnet needs to be listed.
- Interaction to check: networks where DNS is only reachable through a
  captive portal or an upstream that rewrites answers.

### 4. Docker ranges versus the new LAN (item 6)

A new network can use a range that a Docker bridge already holds. Phone
hotspots and some routers use private ranges in the `172.16.0.0/12` and
`10.0.0.0/8` space (for example iOS Personal Hotspot is commonly
`172.20.10.0/28`, which falls inside the `172.20.0.0/16` bridge that is still
configured; to verify). Directions:

- Remove the Docker networks confirmed to be unused (candidates: `172.18`,
  `172.19`, `172.20`; the deployment recovery path may still reference the
  `russound-dev` network) and any other leftover, which shrinks the collision
  surface without a design change.
- Choose Docker's default address pool and the project's `/28` from a range that
  home and mobile networks rarely use, and document it.
- Check collisions when the network changes (at least report them), not only
  once at deploy time.

### 5. Time (item 7)

The Pi has no battery-backed clock. After a power loss the clock must come back
before certificates are checked: the proxy certificate in this layout is
self-signed and valid from 2026-10-16, so a clock before that date would make
the web app reject it. `systemd-timesyncd` stores a recent time across
reboots (to verify), which usually avoids this, but a network that blocks NTP
leaves the clock unsynchronized for good. Directions: order services after
time synchronization, show the clock state in diagnostics, optionally
configure a local time source for restricted networks.

### 6. Operator and user access (items 8 and 9)

- The controller needs the new address (or a name) for SSH and for every
  reviewed operation. The inventory, `known_hosts` and documentation examples
  assume one address. Direction: one place per site for the address, and a
  documented way to find the Pi after a move.
- Browsers need to find the UI after a move: by address, by the mDNS name, or by
  something the bootstrap tool shows. Client isolation on guest networks blocks
  phone-to-Pi traffic altogether (to verify per network).
- The UI has **no login** and relies on a trusted network (stated in the guided
  setup plan). Moving to a guest or public network breaks that assumption.
  Options: document it as unsupported, require a trusted network for the web
  port, or add the access-control design that the guided setup plan defers.

### 7. Special networks

- **Captive portals** (hotel or dormitory Wi-Fi with a login page): streams
  need the Internet and will fail until the portal is accepted from a browser on
  that network. The Wi-Fi bootstrap tools reviewed so far do not get through
  such portals.
- **Client isolation / separate guest VLAN:** the web UI is reachable from
  nothing but the Pi itself.
- **IPv6 and dual stack:** the egress filter handles IPv6, but resolver
  discovery and the proxy site only know the IPv4 address today (to verify).
- **Ethernet plugged in:** NetworkManager brings up `Wired connection 1` and
  prefers it (lower route metric), so the address changes at once (S5).

### 8. Interaction with the Wi-Fi hotspot mode

While a bootstrap hotspot is active, `wlan0` carries the hotspot address, the
LAN address disappears and nothing on the Pi can reach the Internet. Services
keep running locally. When the Pi joins a network again, the address is new
(or the same by luck), so items 1 to 5 apply from then on. The design question
is whether any of it may fail quietly in the meantime. A hotspot also adds its
own subnet (for example the one that Comitup documents, `10.41.0.0/24`), which
must stay clear of the Docker ranges.

### 9. Web UI certificate follows the addresses (implemented 2026-11-29)

**Implemented** as below, with one change: point 4 stays a restart. `web_tls.py`
already records why: Caddy 2.6 skips a reload whose configuration is unchanged
(the new certificate would never be served) and a forced reload panicked with
open event streams. Because only a new address re-issues, the one-second restart
is rare. `--detect-addresses` reads `ip -j -4 address show scope global` and keeps
`eth*`, `wlan*`, `end*`, `enp*`, `enx*`, `wlp*`, `wlx*` addresses in the CA's
private ranges; on the fresh card it found exactly `192.168.1.97` and
`192.168.1.105` (Docker bridges ignored). The System page's web section lists the
names and addresses as "HTTPS addresses".

Item 11. The certificate authority stays the same for the life of the
installation, so a new server certificate needs no new trust on any device;
re-issuing is invisible to users. The CA's name constraints permit the private
ranges only (`10/8`, `172.16/12`, `192.168/16`), which covers new DHCP addresses
on home networks. Proposed design:

1. **Detect the addresses on the Pi.** `web_tls.py ensure` reads the current
   addresses itself on every run: private IPv4 addresses of real interfaces
   (`eth*`, `wlan*`, `end*`), not Docker bridges (`docker0`, `br-*`, `veth*`).
   The addresses written by the play become a fallback, not the only source.
2. **Check often.** The renewal timer runs every 5 minutes instead of daily (an
   unchanged run only compares and exits). Optional: a NetworkManager dispatcher
   hook starts the check as soon as a connection comes up or its address
   changes; the timer alone is enough.
3. **Add, never remove at once.** A new certificate is issued when a current
   address is *missing* from it. An address that disappears (Wi-Fi drop) stays
   until the regular renewal 60 days before expiry, so a flapping connection
   does not re-issue twice and restart the proxy each time.
4. **Reload, not restart.** After a new certificate the proxy reloads it
   (`caddy reload` or `systemctl reload`) instead of `--restart-unit`, so open
   connections are not cut. To verify that a reload picks up the new files.
5. **System page.** It lists the addresses the certificate covers (from
   `public/status.json`), so a missing one is visible.

The same detection could later feed the egress resolver (aspect 3) and the
collision check against Docker ranges (aspect 4).

## Scenario impact (what each change breaks, per the inventory)

| Item | S1 new IP | S2 router replaced | S3 relocation | S4 hotspot / guest | S5 interface change |
|---|---|---|---|---|---|
| 2 proxy certificate and site | breaks | breaks | breaks | breaks | breaks |
| 3 allowlist LAN entry | stale | stale | stale | stale | stale |
| 4 web to agent URL | breaks | breaks | breaks | breaks | breaks |
| 5 egress resolver | ok unless router DNS changed | breaks | breaks | breaks | may break |
| 6 Docker overlap | ok | possible | possible | likely (e.g. phone hotspot) | ok |
| 7 clock | ok | ok | NTP may be blocked | NTP may be blocked | ok |
| 8 operator tooling | breaks | breaks | breaks | breaks | breaks |
| 9 access boundary | ok | ok | review | review | ok |
| 10 Russound gateway (local) | ok | ok | ok | ok | ok |
| 11 web UI certificate | warns on the new address | warns | warns | warns | warns on the new interface (seen 2026-11-29) |

"Breaks" means a configured value no longer matches reality. How far each case
has been proven in practice is still to verify.

## Open questions and verification

On a rehearsal system, not the live Pi:

1. Change the Pi's address and record exactly what each component does:
   playback pages, web logs, agent, supervisor, MPD, Caddy.
2. Change the DNS server and confirm the MPD and agent behavior (aspect 3).
3. Move to a network that uses an overlapping Docker range and see how routing
   fails.
4. Boot with the clock wrong and with NTP blocked.
5. Check whether the Pi keeps its address (router reservation) and what the lease
   behavior is on this network.
6. Find out how the live proxy certificate was created (lifetime 365 days
   versus the playbook's 3650).
7. Confirm which Docker networks are unused and safe to remove.
8. Decide, per scenario, whether the aim is **no action**, **automatic
   follow**, or **one reviewed command**.

## Decisions needed

- Which scenarios (S1 to S5) must be supported, and at which level.
- Whether the web to agent path should stop depending on the LAN address.
- How the egress resolver follows the network, and who may add one.
- Whether foreign (guest, hotel, phone) networks are in scope given the
  missing login.
- Whether relocation becomes a reviewed operator action with preflight
  checks (subnet collisions, resolver, clock) or stays a documented manual
  procedure.

## Relationship to other plans

- [Wi-Fi bootstrap](./general_done_wifi-bootstrap.md): getting onto the new
  network.
- [Playback egress hardening](./mpd_done_playback-egress-hardening.md): the
  filter whose resolver exception is network specific.
- [Guided first-time setup](./general_done_guided-first-time-setup.md): the access
  boundary and the setup page must stay reachable after a move.
- [Simplify deployment and configuration](./general_done_simplify-deployment-configuration.md):
  reviewed operations, target specs and the Pi handover this layout comes from.
- [Guided diagnostics](./general_idea_guided-diagnostics.md): where address,
  DNS and clock problems could be explained to the operator.
