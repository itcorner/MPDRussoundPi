# The phone app finds its Pi again

Status: **done** (2026-12-31): accepted on the iPhone and on a real Android phone (2026-12-23), released with
MusicPi `1.0.0`. A4 is in the [follow-ups](./general_new_follow-ups-after-1-0-0.md#tests-not-done-for-100);
the "This Pi" mark is [MusicPi #1](https://github.com/itcorner/MusicPi/issues/1).

Earlier status (2026-12-20): A6 passed in the 1.0.0 acceptance (2026-12-19); A4 was not tested (owner) and
is in the [follow-ups](./general_new_follow-ups-after-1-0-0.md#tests-not-done-for-100). Stays open until the
owner has tried the app on a real Android phone (D4 of the [release plan](./general_done_release-1-0-0.md#open-decisions)),
then closes with the app's 1.0.0; the "This Pi" mark is [MusicPi #1](https://github.com/itcorner/MusicPi/issues/1).

Earlier status (2026-12-19): implemented on both sides, the Pi in #236 and the app in MusicPi `19e9e3c` (with
`4f8d445`: iOS remembers the Pi's IP addresses from the announcement); accepted on the iPhone (A1, A2, A3, A5, A7,
A8); A4 and A6 follow on the rc.5 card, step 3 of the [1.0.0 release plan](./general_done_release-1-0-0.md). Covers the Pi (an installation
ID in the announcement and the API) and the MusicPi phone app (finding the Pi again
after its address changed).

## Goal

A phone that was connected to a Pi once keeps finding it without help when the
Pi's address changes:

- a new DHCP lease, a replaced router or another network
  ([network relocation](./general_done_network-relocation.md), S1 to S3);
- Ethernet plugged in or pulled, Wi-Fi dropped, or both connected (S5);
- the Pi renamed (`musicpi` → `wohnzimmer`).

At the same time the app must never move to a device that only claims to be the
Pi. When the Pi has really changed (reinstalled onto a new card), the user
decides, once.

## Today

**Pi.** Since #235, `deploy-web-tls.yml` announces `_mpdrussoundpi._tcp` on the
HTTPS port with `txtvers=1` and `url=https://<name>.local`
([reliable `musicpi.local`](../documentation/mdns-hostname.md)). Avahi answers on
`eth0` and `wlan0`. The server certificate follows the Pi's current addresses:
the renewal timer runs every 5 minutes with `--detect-addresses` and adds a new
address at once ([HTTPS for the web UI](../documentation/web-ui-https.md)).
Verified on the reference Pi on 2026-12-08: announcement present, certificate
for `musicpi`, `musicpi.local` and `192.168.1.97`.

**App.** It saves one address and the CA the user confirmed for it:

- From a search result it tries the announced `url` first, then the resolved
  IP address (for phones that cannot look up `.local` names), and saves the
  first one that works. If that is the IP address, the app breaks with the next
  address change.
- It never searches again on its own.
- The confirmed CA belongs to the saved address: the same Pi under another
  address asks for the CA again.

## Decision: identity and trust are separate

Using the CA as the Pi's identity was considered and rejected. It would keep its
identity across a restore onto a new card only if the CA key left the Pi in a
backup, and that key is the one secret that should never leave it
([HTTPS for the web UI](../documentation/web-ui-https.md): "never leaves the Pi").

| Question | Answered by | Secret? | Survives a restore? |
|---|---|---|---|
| Which Pi is this? (identity) | a random **installation ID** | no | yes, with the configuration data |
| Is it really that Pi? (trust) | the Pi's **CA**, as today | the key, yes | only if the CA was kept; otherwise the user confirms the new one once |

The ID in an announcement is only a hint: anyone on the network can announce any
ID. The app reads the ID again over a connection checked against the CA it
trusts, and only that counts.

Rejected as the identity:

| Candidate | Why not |
|---|---|
| CA fingerprint | needs the CA key in backups (above) |
| Hostname | not unique (every Pi starts as `musicpi`), and users rename it |
| Pi serial number, MAC address | belongs to the hardware: lost when restoring onto a replacement Pi, wrongly kept when the card moves to another Pi |
| `/etc/machine-id` | created anew on every new card |
| Server certificate or its key | replaced at every renewal |

What the app does:

| Case | ID | CA | App |
|---|---|---|---|
| New address, Ethernet ↔ Wi-Fi, other network | same | same | switches without asking |
| Pi renamed | same | same | switches without asking |
| Restored onto a new card or a new Pi | same | new | asks once: "Your Pi was reinstalled", with the new fingerprint to compare |
| Another Pi, or a device that copies the ID | different, or same ID with a CA the app does not trust | | does not switch; a copied ID can at most lead to the "reinstalled" question |

## Design: Pi

1. **Installation ID.** 128 random bits, written as 32 lowercase hex
   characters. Created once, when missing, and never changed by updates,
   configuration changes or the certificate renewal. Not secret, not editable on
   the page. Deleting the file creates a new ID (a new identity for every app).
   - *Implemented:* the updater service creates it on its first start and keeps
     it in `/var/lib/mpdrussoundpi-updater/installation.json`, next to the
     release channel (`tool/installation_identity.py`). The updater runs as root
     on the host and is delivered by page updates, so installed Pis get it
     without an installer run. Backups carry it through the web application,
     which asks the updater; a restore sets it through the updater's `identity`
     operation.
2. **Announcement.** One more TXT record, `id=<installation ID>`. `txtvers` stays
   `1`, because the record is only added: apps that do not know it ignore it.
   *Implemented:* the updater writes the record into the Avahi file at its start
   and whenever the ID changes; `deploy-web-tls.yml` carries over an existing ID
   when it writes the file again.
3. **API.** The installation ID in an answer the app already reads over the
   checked connection, proposed as a top-level field `installation_id` in the
   Rooms snapshot (`GET /api/rooms`, [web/API.md](../../web/API.md)). Documented
   as public, like the snapshot. *Implemented*, `null` without an updater.
4. **No CA in backups.** Unchanged: the CA key stays on the Pi. A future off-Pi
   backup carries the ID and the configuration, not the CA. An opt-in, password
   encrypted CA backup (so that browsers and phones need not trust a new CA after
   a restore) is a separate decision and not part of this plan.

## Design: app

1. **Saved data.** Address, confirmed CA and, once known, the installation ID.
   A saved Pi without an ID (saved before this change) learns it at the next
   connection.
2. **Prefer the name.** From a search result, save the announced name
   (`https://musicpi.local`) whenever it works; the IP address only when the name
   does not.
3. **Trust per Pi, not per address.** A CA the user confirmed stays trusted for
   that Pi under any address, so moving to another address never asks again.
4. **Searching again.** When the saved address has not answered for a while
   (about 10 seconds) while the rooms are on screen:
   1. search for `_mpdrussoundpi._tcp`;
   2. try the results whose `id` matches the saved ID first (all results when
      the Pi announced no ID);
   3. connect with the trusted CA and read `installation_id`;
   4. if the connection is trusted and the ID matches, save the new address and
      carry on, without asking.
5. **Reinstalled Pi.** A result with the saved ID whose certificate does not
   match the trusted CA: show "Your Pi was reinstalled or replaced", with the new
   CA's fingerprint to compare against the Pi's trust page, and switch only after
   the user confirms. Never on its own.
6. **Feedback.** While searching, the existing problem card says so ("Looking
   for your Pi…"), and after a switch nothing more: the rooms just come back.

## Steps

- [x] Pi: settle the open questions below (file, creator, API field).
- [x] Pi: create the installation ID, read it in the web application, add
      `installation_id` to the Rooms snapshot, with tests and
      [web/API.md](../../web/API.md).
- [x] Pi: `id=` in `ansible/templates/web-avahi.service.j2`, with the playbook
      test, [mdns-hostname.md](../documentation/mdns-hostname.md) and
      [web-ui-https.md](../documentation/web-ui-https.md).
- [x] App: save the ID, prefer the name, keep the CA per Pi (MusicPi `19e9e3c`).
- [x] App: search again and switch; the "reinstalled" question (MusicPi `19e9e3c`, `4f8d445`).
- [x] Acceptance (below), then rename this plan to `done`.

## Acceptance

On real phones (Android and iPhone). The Android emulator cannot see the LAN's
announcements, and on this Mac it cannot reach the LAN at all ("No route to
host", 2026-12-08); the iOS simulator can.

| # | Test | Expected |
|---|---|---|
| A1 | Pi on Wi-Fi only, then Ethernet plugged in and Wi-Fi turned off | app keeps working or comes back within about a minute, no question |
| A2 | Both connected | works on either address, no question |
| A3 | New DHCP address (lease released on the router) | as A1 |
| A4 | Pi renamed and redeployed | as A1 |
| A5 | App saved the IP address (phone without `.local` lookup), then the address changes | as A1 |
| A6 | Restore onto a new card with a new CA | the "reinstalled" question with the right fingerprint; no switch without confirming |
| A7 | A Mac announces `_mpdrussoundpi._tcp` with the same `id` (`dns-sd -R`) and its own certificate | no switch; at most the "reinstalled" question |
| A8 | A second Pi on the same network | stays with its own Pi; the settings list both |

Results on the iPhone, 2026-12-19 (app `0.9.0-rc.4` from `main`, reference Pi;
details in the [release plan's log](./general_done_release-1-0-0.md#log)):

| # | Result |
|---|---|
| A1 | Passed. Wi-Fi switched off: the app kept working; streams started over Wi-Fi were restarted by the MPD watchdog within 25 to 35 s. |
| A2 | Passed. |
| A3 | Passed, together with the Wi-Fi bootstrap (new address `.105`, web certificate reissued by the same CA). |
| A5 | Passed. Back in under a second; the app then uses `musicpi.local`. |
| A7 | Passed. The app never connected to the impostor. Follow-up: Settings → Change Pi marks it "This Pi" too. |
| A8 | Passed. |
| A6 | Passed on 2026-12-19 on two freshly flashed cards, and again on 2026-12-20 with `1.0.0-rc.6`: the "reinstalled" question with the matching fingerprint, the app worked after confirming. |
| A4 | Not tested (owner, 2026-12-19); in the [follow-ups after 1.0.0](./general_new_follow-ups-after-1-0-0.md#tests-not-done-for-100). |
| Android | Passed on 2026-12-23 against the first installation for a customer: the app worked; the reconnect screen flashed for a moment when the app started, fixed in MusicPi `1.0.0-rc.5` (see the release plan's log). |

## Open questions

1. ~~Where the ID lives and who creates it.~~ Decided while implementing
   (2026-12-08): the updater, see "Design: Pi". This replaces the earlier
   proposals (a file in the web data directory, a host-side path unit for the
   announcement).
2. ~~Which answer carries the ID.~~ `GET /api/rooms`.
3. ~~Two Pis restored from the same backup.~~ The restore asks "Which Pi is
   this?" whenever the backup's ID differs from this Pi's
   ([backup and restore](./general_done_backup-and-restore.md#the-restore-workflow)).
4. **How long to wait** before searching, and how often to search again, to
   balance a quick return against the phone's battery.

## Related

- [Backup and restore of an installation](./general_done_backup-and-restore.md)
- [Moving the installation to another network](./general_done_network-relocation.md)
- [HTTPS for the web UI](../documentation/web-ui-https.md)
- [Reliable `musicpi.local`](../documentation/mdns-hostname.md)
- The MusicPi app (separate repository, not published yet): `Discovery.kt`,
  `Connect.kt`, `AppSettings.kt`.
