# Release 1.0.0 of the Pi software and the first final app version

Status: **done** (2026-12-31): `v1.0.0` of the Pi software released on
2026-12-20, MusicPi `1.0.0` on 2026-12-31; every plan with target 1.0.0 is
`done`, its leftovers are in the
[follow-ups after 1.0.0](general_new_follow-ups-after-1-0-0.md).

Earlier status: **open** (2026-12-13). Tracks the way from the current state to `v1.0.0`
of MPDRussoundPi and the first version of the
[MusicPi](https://github.com/itcorner/MusicPi) app that is not a release
candidate. The work itself is in the plans linked below; this page holds the
order, what is accepted and the decisions still open. Steps are worked through
one at a time and ticked here, with a line in the [log](#log).

## Goal

- `v1.0.0` on `main`, containing the commit of the last accepted release
  candidate, published as the Docker `latest` images and offered to Pis on the
  Stable channel.
- A final MusicPi version on GitHub Releases (not marked as a pre-release), that
  works with `1.0.0`.
- Every plan with target 1.0.0 is either `done` or has its leftovers moved to
  a plan for after 1.0.0.

## Where we stand (2026-12-13)

| | State |
|---|---|
| Pi, last tag | `v1.0.0-rc.4` (2026-12-03). Accepted on a freshly flashed card on 2026-12-08: guided setup, the shutdown link disappears after the save, all three stations play, volume and status of the hardware work. |
| Pi, `develop` since rc.4 | Three web fixes from the rc.4 acceptance (#232 to #234), the announcement `_mpdrussoundpi._tcp` (#235), installation ID with backup and restore (#236, #237, #239), the song shown belongs to the station shown (#241). On the reference Pi through the System page (development build `8a00dc5`); the installation ID and backup and restore are not accepted yet. |
| App | `0.9.0-rc.4` (2026-12-13), Android APK on GitHub Releases; iOS only through Xcode. Uses the installation ID, `matches_selection` and the update status from the Pi. |

The hold on `v1.0.0-rc.5` (until the installation ID and backup work was
merged) is resolved by #236 to #239.

## Rule for the release commit

A Pi installed from a release candidate is never offered a later candidate
([installer acceptance](general_done_installer.md#acceptance-for-100)), and
Stable offers `1.0.0` only when it contains the installed build. So `v1.0.0`
contains **the commit of the last accepted candidate**, with nothing after it
that changes the images or the tooling: it is tagged on the merge commit of the
release PR, and only documentation may come after the candidate (owner,
2026-12-20). A fix found in a
candidate's acceptance means a new candidate and its acceptance, not a fix
straight into the release.

## Steps

### 1. Accept what came after rc.4, on the reference Pi

The reference Pi already runs it. No new tag needed.

- [x] Backup and restore, B1 to B10
      ([acceptance](general_done_backup-and-restore.md#acceptance)): B1, B4,
      B6, B7, B9 and B10 passed. B2 and B8 need a new card and moved to step 3;
      B3 and B5 too (a second Pi, a missing controller). One finding for rc.5:
      the admin frame in Safari (see step 2).
- [x] The app finds its Pi again, A1 to A8, on the iPhone
      ([acceptance](general_done_app-finds-its-pi.md#acceptance)): A1, A2, A3,
      A5, A7 and A8 passed. A4 (renamed and redeployed) and A6 (follows from
      B2) moved to step 3.
- [x] The app on the iPhone: what came since rc.2 (demo, title bar, About and
      licenses, update notice on the "Your Pi" card, a station change shows
      "Switching to …"), and the update dialog's path for a phone that
      already trusts the Pi's CA, which was never tested.

### 2. Release candidate rc.5

- [x] Fixes from step 1 for phones, checked on the iPhone in Safari and
      Chrome on the reference Pi (development build `99931fb`):
      - the amber admin frame ended above Safari's floating toolbar (iOS 26),
        which clips every fixed element there: no frame on phones, the strip
        alone (#245);
      - tapping a field in the guided setup zoomed the page and it stayed
        zoomed, cutting off the strip and the save bar: fields get at least
        16px on touch screens (#247);
      - the login sheet sat behind the keyboard in Safari: lifted above it
        (#247).
- [x] Plans brought up to date with step 1: the acceptance results and status
      lines of [backup and restore](general_done_backup-and-restore.md) and
      [the app finds its Pi](general_done_app-finds-its-pi.md).
- [x] Tag `v1.0.0-rc.5` on `develop` (owner approves); images on Docker Hub.
      The release run shows no Node.js 20 warning (the installer's Node 24
      follow-up). Tagged on `54be207` (2026-12-19).
- [x] App: a release candidate as well if it changed since `0.9.0-rc.4`.
      Not needed: unchanged.

### 3. Acceptance of rc.5 on a freshly flashed card

As a new installation for a customer. Each part is implemented and waits for
this run. Run on 2026-12-19 on the reference Pi itself, whose card was
reflashed twice (card 1 and card 2); the old installation came back from the
backup each time.

- [x] Installer: empty Raspberry Pi OS Lite card to a running system with
      HTTPS, controller over USB and audio on all outputs
      ([installer](general_done_installer.md#acceptance-for-100)).
- [x] Guided setup, I7: rooms, inputs, playback mapping, first password,
      stations, results ([guided setup](general_done_guided-first-time-setup.md)).
- [x] The rc.4 fixes: a guest is asked to log in before the setup shutdown
      once a password exists (#232), "Newer installed" for the web/gateway row
      (#233), audio readiness after the save (#234).
- [x] Backup and restore on the new card: B2 and B8, moved from step 1; B3
      (the old card as a second Pi beside the new one) and B5 (controller
      unplugged during the restore).
      A backup made on the candidate names its software version in
      `manifest.json` (`1.0.0-rc.5`); on a development build it is `null`,
      because the updater knows no release version there (seen in B1).
- [x] Delivery to another network: prepared at home, then moved to a network
      the Pi has never seen (a phone hotspot will do), without a cable and
      without a laptop: the open hotspot `musicpi-setup` appears, the phone
      chooses the network, the Pi joins it, `https://musicpi.local` works and
      radio plays ([Wi-Fi bootstrap](general_done_wifi-bootstrap.md),
      [network relocation](general_done_network-relocation.md)). With a cable
      plugged in no hotspot appears; pulling the cable while music plays
      continues over Wi-Fi.
- [x] Updates through the channels, as the installer acceptance describes: on
      Stable the candidate is up to date; Stable → Development offers a newer
      development build and installs it in all three steps.
- [x] The app against the new card: first setup, finding the Pi, a station
      change, the update notice. A4 (Pi renamed and redeployed) and A6 (the
      "reinstalled" question after B2), moved from step 1.
- [x] The reference Pi keeps updating normally.

Not tested in step 3: B3 (two Pis side by side: the old card was reflashed),
B8 (a power cut in the seconds of the save; the recoverable save was
deferred to after 1.0.0) and A4 (renaming is no customer case for 1.0.0), by
the owner's decision. Findings: see the log.

### 4. Fixes

- [x] What step 3 finds is fixed on `develop`, then the next candidate
      (`rc.6`, …) and its acceptance, limited to what changed plus a short
      check of the rest. Repeat until a candidate passes.
      For `rc.6` (owner, 2026-12-19: "let's make this clean", rather than
      releasing rc.5): the installer's closing lines and the step overview
      (#250); the source dropdown in the app kept a station's old name until
      the next room change (#251: a station change that renames an input
      sends a state change). Station logos in the dropdown come after 1.0.0
      (owner, 2026-12-19).
      `rc.6` (`13c352f`) passed on 2026-12-20: `v1.0.0` goes on this
      commit.

### 5. Release `v1.0.0` of the Pi software

- [x] Release notes: what 1.0.0 brings compared with `0.9.1`, how to update,
      known limits (D1: supported networks; a cable plugged in while playing
      over another network interrupts the streams for up to a minute). A Pi
      on `0.9.1` is installed new with the installer (owner, 2026-12-20): an
      update from the System page would bring only the web app.
- [x] Install guide: how the operator changes the Pi's address in its folder
      after a move (D1), and which networks work (install guide, section 7).
- [x] Pull request `develop` → `main` (owner approves the merge).
- [x] Tag `v1.0.0` on the commit of the accepted candidate (owner approves the
      `release` environment); Docker `latest` moves to 1.0.0. Decided
      (owner, 2026-12-20): on the merge commit of the release PR on `main`, as
      the [release procedure](../documentation/docker-image-release.md#procedure)
      describes. It contains `13c352f`; everything after it on `develop` changes
      only documentation, which is not part of the images.
- [x] Check: a Pi on Stable with a candidate is offered `1.0.0` and installs
      it; the reference Pi on Development moves to Stable once `develop` has a
      commit after `v1.0.0`.
      The first half passed on 2026-12-20 (card 3). On Development (after
      #256 merged `main` back) card 3 says "Newer installed": no development
      build after `v1.0.0` existed yet. The plan closings of step 7 touch code
      comments and publish one; card 3 should be offered it. It was
      (`dev-2df788b`, 2026-12-20) and installed it: passed.

### 6. Final app version

After `v1.0.0`, because the app relies on its API, and after the owner's test
on a real Android phone (D4). That test found one thing: the reconnect screen
flashed for a moment when the app started. Fixed in MusicPi `1.0.0-rc.5`,
which worked well on Android; then `1.0.0`.

- [x] Version number per [D2](#open-decisions), `versionCode` raised, tag
      without a suffix, so GitHub does not mark it as a pre-release:
      `v1.0.0` (`versionCode` 6, MusicPi `651098a`), marked Latest.
- [x] Release notes on the GitHub release.
- [x] The app's [Android guide](https://github.com/itcorner/MusicPi/blob/main/docs/install-android.md):
      "so far there are only release candidates" replaced; Obtainium without
      "Include prereleases" now finds the release.
- [x] iPhone per [D3](#open-decisions).

### 7. After the release

- [x] **No plan stays `open`** (owner, 2026-12-19). Each one is renamed to
      `done` (`git mv`, status line, links); what is left of it goes into a
      `new` or `idea` plan first. `new` and `idea` plans stay as they are.

      | Open plan | Closes when | What is left goes to |
      |---|---|---|
      | [Installer](general_done_installer.md) | **Closed 2026-12-20** | [Follow-ups after 1.0.0](general_new_follow-ups-after-1-0-0.md) (moved 2026-12-19) |
      | [Guided first-time setup](general_done_guided-first-time-setup.md) | **Closed 2026-12-20**; G6 reviewed through I7 (owner) | [Recoverable configuration saves and a preview](web_new_recoverable-config-saves-and-preview.md) (I0 rest, I2, I3 rest; moved 2026-12-19) |
      | [Wi-Fi bootstrap](general_done_wifi-bootstrap.md) | **Closed 2026-12-20** | Certificate renewal on a network change: [follow-ups](general_new_follow-ups-after-1-0-0.md#network-changes) |
      | [Network relocation](general_done_network-relocation.md) | **Closed 2026-12-20** | [Networks beyond a normal home network](general_idea_networks-beyond-a-home-network.md) (aspects 4 to 8, per-interface routing) |
      | [Backup and restore](general_done_backup-and-restore.md) | **Closed 2026-12-20** | B3 and B8, not tested (owner): [follow-ups](general_new_follow-ups-after-1-0-0.md#tests-not-done-for-100); [automatic backups](general_new_automatic-backups.md) exists |
      | [The app finds its Pi](general_done_app-finds-its-pi.md) | **Closed 2026-12-31**, after the owner's test on a real Android phone (D4) | A4: [follow-ups](general_new_follow-ups-after-1-0-0.md#tests-not-done-for-100); [MusicPi #1](https://github.com/itcorner/MusicPi/issues/1) |
      | This plan | **Closed 2026-12-31** with step 6 | Follow-ups after 1.0.0 |

      Already closed: [safe configuration changes](web_done_safe-configuration-changes.md)
      (2026-12-19). The open checkboxes of done plans were resolved the same
      day.
- [x] Known follow-ups have a home (2026-12-19): the Pi's journal in the
      [follow-ups after 1.0.0](general_new_follow-ups-after-1-0-0.md); clock
      and network problems in the [guided diagnostics idea](general_idea_guided-diagnostics.md);
      the app's "This Pi" mark (A7) as [MusicPi #1](https://github.com/itcorner/MusicPi/issues/1).

## Open decisions

| # | Question | Recommendation |
|---|---|---|
| D1 | Network relocation: which of the undecided points belong in 1.0.0? Docker ranges against the new LAN (4), clock (5), operator and user access (6), special networks (7), interaction with the hotspot (8). The web certificate, the agent by name and the egress DNS resolver are implemented. | **Decided 2026-12-19 (owner): none.** 1.0.0 supports delivery to a normal home network (WPA2/WPA3-Personal, a range outside Docker's `172.17.0.0/16` and `172.18.0.0/16`, internet with NTP, mDNS allowed), as tested in step 3. Aspects 4 to 8 and per-interface routing (the cable finding of step 3) go into a new `idea` plan after 1.0.0. For 1.0.0 only documentation: the limits in the release notes (step 5) and, in the install guide, how the operator changes the Pi's address in its folder after a move. |
| D2 | App version number of the final version: `0.9.0` as so far, or `1.0.0` together with the Pi? | **Decided 2026-12-20 (owner): `1.0.0`.** |
| D3 | iPhone: only through Xcode (with a free Apple ID the app runs for 7 days, then has to be installed again), or TestFlight or the App Store (needs the paid Apple developer account)? | **Decided 2026-12-20 (owner): Xcode only.** Enough for the owner's own phones; for customers' iPhones it is not. |
| D4 | Android has only run in the emulator, which cannot see the network's announcements. A real Android phone for rc.5 (discovery, finding the Pi again, app lock)? | **Decided 2026-12-20 (owner): the app release waits until the owner has tried it on a real Android phone.** Done 2026-12-23, see the log. |

## Log

| Date | Step | Result |
|---|---|---|
| 2026-12-13 | Plan written | State as above. |
| 2026-12-19 | 1, B1 | Passed. Backup from the reference Pi (development build `8a00dc5`), 1487 bytes, four members: zones, inputs with their outputs, five favorites, each output's station, release channel. No password hash, keys, tokens or Wi-Fi data; sizes and SHA-256 match the manifest; installation ID as in the API and the announcement. `software_version` is `null` on a development build: checked again in step 3. |
| 2026-12-19 | 1, B4 | Passed, through `POST /api/admin/backup/check` (the check the System page uses; how the page shows the messages belongs to B6). One byte changed: "config.json does not match its checksum"; cut in half: "not a backup of this Pi, or it is damaged"; extra or missing member: "parts of it are missing or unexpected"; newer format and newer configuration schema: `newer`, "made by a newer version … Update this Pi first". The intact backup passed ("The same configuration as now"). Installation ID, zones, inputs, favorites and configuration revision unchanged afterwards. Finding: "not a backup of this Pi" reads as if another Pi's backup were refused, which B3 and B10 allow. |
| 2026-12-19 | 1, B7 | Passed, through the API as the System page does it (check, password again, save with the restore token). A test backup with zone 1 renamed: restored, then "Undo the last restore" brought the current configuration back, a second undo the older one again, a third the current one. Each restore wrote a safety copy; release channel and installation ID unchanged; certificate (SHA-256 `6C:9F:…:64:A8`) and password unchanged. |
| 2026-12-19 | 1, B10 | Passed. A test backup with another installation ID and name, zone 2 renamed, restored with "keep this Pi separate": the configuration came from the backup, the installation ID stayed `86eae0dc…` (API and announcement); undone afterwards. At the end zones, inputs, favorites, configuration revision, installation ID and certificate were as before, all three outputs playing. B9 (setup opened and left) is a browser test: with B6. |
| 2026-12-19 | 1, A8 | Passed, iPhone with the app from `main` (`0.9.0-rc.4`). The Mac announced a second Pi (`dns-sd -R`, another `id`): it appeared in the search while the screen was open and went when the announcement stopped; Settings → Change Pi listed both, the app stayed with musicpi. |
| 2026-12-19 | 1, A7 | Passed. The Mac announced musicpi's `id` and answered on the LAN with its own certificate (the test environment behind a TCP forward): the app stayed on musicpi without a question and never connected to it (the forward logged no connection from the phone). Finding for after 1.0.0: Settings → Change Pi marked the impostor "This Pi" as well, because the list marks by `id` only; it has no Connect button, so nothing can go wrong, but two entries marked "This Pi" confuse. |
| 2026-12-19 | 1, A5, A3, Wi-Fi bootstrap | Passed. The app saved as `192.168.1.97`, cable unplugged: the hotspot `musicpi-setup` appeared, the phone chose the home Wi-Fi, the Pi joined it as `192.168.1.105`. The app found it again in under a second, no question, and now uses `musicpi.local`. The web certificate was reissued for the new address (`.105` and `.97`, same CA `2026-12-03`), which needs no question because the app trusts the CA. |
| 2026-12-19 | 1, A2 | Passed. Cable plugged in again: both addresses answer with the same certificate, `musicpi.local` resolves to both, Ethernet preferred; app and playback without interruption. |
| 2026-12-19 | 1, A1 | Passed. Wi-Fi switched off (`nmcli device disconnect wlan0`), only the cable left: the app kept working. The radio streams had been started over Wi-Fi, so they stopped; the MPD watchdog restarted both outputs "after a network change" within 25 to 35 s and they played again over the cable. Wi-Fi connected again afterwards. |
| 2026-12-19 | 1, B6 | Passed on the iPhone in Safari: the Backup and restore panel, the download, a restore up to "Review and restore" ("The same configuration as now"), then Discard; configuration unchanged. Screen reader checked in the code, not on a device: focus moves to each step's heading, the current step is marked, errors are alerts, results and the panel are live regions, every field and button has a name. Notes: panel headings inside `<summary>` are read as buttons, not headings (all panels); the save bar's name "Unsaved configuration changes" also during a restore. Finding for rc.5: the admin frame ends above Safari's toolbar (step 2). |
| 2026-12-19 | 1, B9 | Passed. "Go through the setup again", a zone renamed on the way, Cancel: the old values shown; zones, inputs, favorites, configuration revision and installation ID unchanged. |
| 2026-12-19 | 1, app | Passed on the iPhone: first connection with the fingerprint, "Switching to …" on a station change, the title bar icons and System off, the license list in light and dark, the demo from the welcome screen. Update notice: with the Pi's CA not trusted (the phone had only the CA of an earlier card, switched off) the dialog warned, correctly; after installing and trusting the current CA it did not. |
| 2026-12-19 | 2, fixes | Passed on the iPhone (Safari and Chrome), reference Pi on `99931fb`: no admin frame on phones, only the strip; no zoom when tapping a field in the guided setup; the login sheet stays above the keyboard. Configuration unchanged by both updates. |
| 2026-12-19 | 3, installer | Passed twice, on card 1 and card 2: all 12 steps in about 12 minutes, no failures; images `1.0.0-rc.5` (`54be207`), certificate from a new CA, announcement `musicpi`. Findings, fixed in #250 (after rc.5): the closing lines named the folder (`musicpi-rc.local`, `musicpi-rc-setup`) instead of the Pi's host name; install-pi.yml called the tooling "installer step 3". |
| 2026-12-19 | 3, B2 and A6 | Passed. Card 1, from the backup of the old card through "Restore from a backup" on the welcome step, "This Pi replaces the one in the backup": installation ID `86eae0dc…` in the API and the announcement, zones, inputs, favorites and configuration identical, channel Development, all three outputs playing. The app asked the "reinstalled" question with the new CA's fingerprint and worked after confirming; again on card 2. |
| 2026-12-19 | 3, channels | Passed on card 1. Development with no newer build: up to date. Stable: up to date, `0.9.1` listed but not offered, tooling and audio `ahead`. After #250 (`2dc94f4`), Stable → Development offered tooling and the web app (audio unchanged); both installed through the reviews, the tooling kept `54be207` to restore. #233: the details said "Newer installed", the step overview "Up to date": fixed in #250. |
| 2026-12-19 | 3, delivery | Passed with a known limit. Cable pulled: hotspot `musicpi-setup` within 2 s; the Mac chose the iPhone's hotspot, the Pi joined it as `172.20.10.3`, the stream filter followed its DNS, `https://musicpi.local` worked and radio played over mobile data. Cable back in: no hotspot. Phone hotspot off: back on the cable. **Limit (accepted by the owner):** plugging the cable in while the streams ran over the other network stopped them for 30 to 45 s until the watchdog restarted them (the cable's default route takes over and their packets leave through it); see D1. The certificate never got `172.20.10.3` (the 5-minute renewal ran before and after): renew on a network change is a follow-up. |
| 2026-12-19 | 3, B5 | Passed on card 1: with the USB serial adapter unplugged ("controller not responding"), a restore completed and the System page kept reporting the missing controller; adapter back in, controller responding, restore undone. |
| 2026-12-19 | 3, I7, #232, #234 | Passed on card 2: the guided setup by hand, a guest browser asked to sign in before the setup shutdown once the password was set (#232), all three outputs playing right after the save (#234). Then the backup restored on the installed Pi with "replaces": installation ID back to `86eae0dc…`, configuration identical. A backup from card 2 names `software_version` `1.0.0-rc.5`. The app (card 2): "reinstalled" question, station change, update notice for `dev-2dc94f4`. |
| 2026-12-20 | 4, rc.6 fixes | Passed on the reference Pi (card 2), development build `106ea60` (#250, #251) installed through the reviews: tooling `54be207` → `106ea60`, then the web app; configuration unchanged, all three outputs playing. The app's source dropdown showed a changed station's name at once; each station change sent one `state-change`. |
| 2026-12-20 | 4, rc.6 acceptance | Passed on card 3, freshly flashed. `v1.0.0-rc.6` (`13c352f`) tagged, approved and published (web and ser2net, amd64 and arm64). Installer: all 12 steps in 12 minutes, no failures; the closing lines name `musicpi.local` and the hotspot `musicpi-setup` (#250). Backup of the old card restored through the guided setup with "replaces": configuration identical, installation ID `86eae0dc…`, channel Development, all three outputs playing. Stable: step 3 and the web row say "Newer installed" (#250). The app asked the "reinstalled" question with a matching fingerprint; the source dropdown followed a station change at once (#251). |
| 2026-12-20 | 5, documentation | Install guide section 7: which networks work, and the Pi's new address after a move (#254). Owner decisions: a Pi on `0.9.1` is installed new; `v1.0.0` on the release PR's merge commit. |
| 2026-12-20 | 5, release | Release PR #255 (`release/1.0.0` → `main`, merge commit `15488f5`; only documentation after `13c352f`). Its CI failed once on a timing race in a test of the system updates (a background thread wrote into the temporary folder while it was removed) and passed when re-run. `v1.0.0` tagged on `15488f5`, approved and published: web and ser2net `1.0.0`, `1.0` and `latest` (amd64 and arm64), revision `15488f5`. GitHub release `v1.0.0` with the notes of #255, marked Latest. |
| 2026-12-20 | 5, check | Card 3 (Stable, `1.0.0-rc.6`) was offered `1.0.0` (`15488f5`) after "Check now" and installed it from the System page; controller, playback agent and all three outputs fine. |
| 2026-12-20 | 5, check | After #256 (`main` merged back into `develop`), card 3 on Development: "Newer installed", nothing offered; the newest development build was still `dev-106ea60`. |
| 2026-12-20 | 6, decisions | D2: the app becomes `1.0.0`; D3: iPhone through Xcode only; D4: the app release waits for the owner's test on a real Android phone. |
| 2026-12-20 | 5, check | `develop` after #258: card 3 on Development was offered `dev-2df788b` and installed it from the System page (tooling and web app). |
| 2026-12-20 | 7 | Installer, guided first-time setup, Wi-Fi bootstrap, network relocation, and backup and restore renamed to `done`. New: [networks idea](general_idea_networks-beyond-a-home-network.md); B3 and B8 to the follow-ups. Open: the app finds its Pi, and this plan (both wait for the Android test). |
| 2026-12-23 | 6, Android | The first installation for a customer, with `1.0.0` and the installer, went through without problems. The app (`1.0.0`, prepared) on a real Android phone worked against it, except that the reconnect screen often flashed for a moment when the app started: the first request failed and the next one answered right away, and the screen showed at once. |
| 2026-12-24 | 6, rc.5 | MusicPi `v1.0.0-rc.5` (`9928997`, pre-release): the reconnect screen shows only after half a second without an answer (a second while the app is still checking) and then stays until the Pi answers. Reported working well on Android. |
| 2026-12-31 | 6, 7 | MusicPi `v1.0.0` (`651098a`, `versionCode` 6) published, marked Latest, with the release notes. This plan and the app plan renamed to `done`. |

## Related

- [Installer](general_done_installer.md)
- [Guided first-time setup](general_done_guided-first-time-setup.md)
- [Wi-Fi bootstrap](general_done_wifi-bootstrap.md)
- [Moving the installation to another network](general_done_network-relocation.md)
- [Backup and restore](general_done_backup-and-restore.md)
- [The app finds its Pi again](general_done_app-finds-its-pi.md)
- [Release channels](general_done_release-channels.md)
- [Docker image release](../documentation/docker-image-release.md)
