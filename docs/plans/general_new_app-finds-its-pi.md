# The phone app finds its Pi again

Status: **new** (2026-12-08): decided, not started. Covers the Pi (an installation
ID in the announcement and the API) and the MusicPi phone app (finding the Pi again
after its address changed).

## Goal

A phone that was connected to a Pi once keeps finding it without help when the
Pi's address changes:

- a new DHCP lease, a replaced router or another network
  ([network relocation](./general_open_network-relocation.md), S1 to S3);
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
   - It lives in the web data directory, so that update backups, the restore
     and any later off-Pi backup carry it without extra work. Which file and
     who creates it: see open questions.
2. **Announcement.** One more TXT record, `id=<installation ID>`. `txtvers` stays
   `1`, because the record is only added: apps that do not know it ignore it.
3. **API.** The installation ID in an answer the app already reads over the
   checked connection, proposed as a top-level field `installation_id` in the
   Rooms snapshot (`GET /api/rooms`, [web/API.md](../../web/API.md)). Documented
   as public, like the snapshot.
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

- [ ] Pi: settle the open questions below (file, creator, API field).
- [ ] Pi: create the installation ID, read it in the web application, add
      `installation_id` to the Rooms snapshot, with tests and
      [web/API.md](../../web/API.md).
- [ ] Pi: `id=` in `ansible/templates/web-avahi.service.j2`, with the playbook
      test, [mdns-hostname.md](../documentation/mdns-hostname.md) and
      [web-ui-https.md](../documentation/web-ui-https.md).
- [ ] App: save the ID, prefer the name, keep the CA per Pi.
- [ ] App: search again and switch; the "reinstalled" question.
- [ ] Acceptance (below), then rename this plan to `done`.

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

## Open questions

1. **Where the ID lives and who creates it.** The announcement is written on the
   host by `deploy-web-tls.yml`, the API answer comes from the web container.
   Proposal: the play creates the file in the web data directory when missing
   and writes the same value into the announcement; the web application only
   reads it. To check: the data directory's path on the host, that update
   backups and the restore include the file, and the
   [schema version](./general_done_persisted-data-schema-version.md) rules for a
   new file. A [restore](./general_new_backup-and-restore.md) changes the ID
   without any play running, so the announcement has to follow the file on its
   own (proposed there: a host-side path unit).
2. **Which answer carries the ID.** `GET /api/rooms` (read by the app anyway) or
   `/status`; and whether the trust page's `status.json` should show it too.
3. **Two Pis restored from the same backup** would share an ID. Proposed in
   [backup and restore](./general_new_backup-and-restore.md#restoring-onto-a-new-card):
   the restore asks whether the Pi replaces the old one (keeps the ID) or is an
   additional one (gets a new ID).
4. **How long to wait** before searching, and how often to search again, to
   balance a quick return against the phone's battery.

## Related

- [Backup and restore of an installation](./general_new_backup-and-restore.md)
- [Moving the installation to another network](./general_open_network-relocation.md)
- [HTTPS for the web UI](../documentation/web-ui-https.md)
- [Reliable `musicpi.local`](../documentation/mdns-hostname.md)
- The MusicPi app (separate repository, not published yet): `Discovery.kt`,
  `Connect.kt`, `AppSettings.kt`.
