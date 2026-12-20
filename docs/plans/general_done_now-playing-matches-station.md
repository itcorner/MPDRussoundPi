# The song shown belongs to the station shown

Status: **done** (2026-12-12): agent, web server, web page and docs merged as
#241 (`8a00dc5`) and installed on the reference Pi through the System page's
guided update; app on MusicPi `main` (`bab85c1`). Accepted on the Pi (see
Acceptance below). The points marked *decided* were decided by the owner. Covers the playback agent, the
web page and the phone app ([MusicPi](https://github.com/itcorner/MusicPi)).

## Goal

Right after a station change, no client shows the new station together with the
song of the old one. While the output switches, clients say so ("Switching to
FM4…"), and the new song appears as soon as MPD reports it.

## Finding

Switching the output "Stereo Rear" on the reference Pi from LoungeFM to ENERGY
ÖSTERREICH and back, with `GET /api/playback` read every 0.5 s:

| After the tap | `selection.label` | MPD `song_id` | `now_playing.title` |
|---|---|---|---|
| 0 s | LoungeFM Wien | 4 | Hollie Cook - 99 |
| ~0 s | **ENERGY ÖSTERREICH** | 4 | **Hollie Cook - 99** (LoungeFM's song) |
| ~2 s | ENERGY ÖSTERREICH | 5 | TATE MCRAE - Housewife |
| (back) ~0 s | **LoungeFM Wien** | 5 → 6 | **(Energy's song)**, then none |
| ~2 s | LoungeFM Wien | 6 | Hollie Cook - 99 |

- **On the Pi** the wrong pair lasts one observation cycle, about 2 s. The web
  page shows it for as long.
- **In the app** (v0.9.0-rc.2) it lasted 6 s and more: the app loads right when
  its own operation finishes, which falls inside that window, and then waits at
  least 5 s (`MIN_REFRESH_MS` in `RadioViewModel.kt`) before loading again.

## Cause

The agent publishes each output from two observations that are not taken
together:

- **the chosen station** (`selection`), read from `playback.json` every 2 s
  (`AgentObserver.tick` → `PlaybackCollector.apply_state`), and
- **what MPD plays** (`playback`), read from MPD every 2 s
  (`PlaybackCollector._collect_playback`).

A station change (`MPDBackend._set_station`) first writes the station, its
resolved stream URL and the play intention to `playback.json` in one write, and
only then switches MPD (`_start_managed_stream`: stop, delete, `addid`,
`playid`). For up to one cycle the agent therefore publishes the new `selection`
with the previous `playback`, including its `now_playing`.

The redacted `selection.source` and `playback.value.current_source` cannot tell
the two apart reliably: they keep only scheme and host, and ORF Hitradio Ö3,
ORF Radio FM4 and ORF Radio Wien all stream from the same host.

## Design

### Agent: does the song belong to the chosen station?

The exact marker exists on the Pi: the station write stores the full resolved
URL, MPD is given that URL with `addid`, and MPD's current song reports it back
as `file`.

- `read_playback` also keeps MPD's full `file`, for comparing only. It is never
  published, so the URL redaction rules stay as they are.
- The collector compares it with the chosen station's full URL (`stream.url`,
  which it already holds) and publishes a new field in the output's playback
  object, next to `status` and `stale`. It is not part of `value`, which stays
  MPD's observation alone; the field compares that observation with the
  selection:

  ```json
  "playback": {
    "status": "ok",
    "matches_selection": false,
    "value": {
      "state": "play",
      "now_playing": { "title": null, "artist": null, "album": null, "station": null },
      "...": "..."
    }
  }
  ```

  - `true`: MPD plays the chosen station; `now_playing` belongs to it.
  - `false`: MPD's current song is not the chosen station's stream (in practice
    the second or two of a switch). The agent publishes `now_playing` empty
    (*decided*), so clients that do not know the field yet, such as app
    v0.9.0-rc.1/rc.2 and older web pages, show "Playing" rather than a wrong song.
  - `null`: nothing to compare (no station chosen, no observation, empty queue).
- Only `web/static/playback.js` reads `now_playing` today (cards and the player
  dialog), so hiding it loses no diagnostics.

### Agent: observe at once after a station change (*decided*: part of this work)

The operation worker (`OperationManager`) and the observer (`AgentObserver`) run
in the same agent process (`russound/playbackagent.py`). When an operation that
changes the station finishes, the worker asks the observer for an immediate
`playback.json` read and MPD observation of that output, instead of waiting for
the next 2 s cycle. That keeps "Switching…" about as short as the switch itself
and also closes the opposite gap (MPD already switched, `selection` not yet
re-read).

### Web page

`playback.js`, output cards and player dialog: when `matches_selection` is
`false` and the state is `play`, show "Switching to <station>…" (*decided*)
instead of the song. Without the field (older agent) it behaves as today.

### Phone app

- `PlaybackValue` reads `matches_selection`; the card and the station sheet show
  "Switching to <station>…" (German "Wechsle zu <Sender>…") while it is `false`.
- After its own station change the app keeps the card's spinner until the Pi
  reports `matches_selection: true` (bounded, a few seconds), so the card
  appears with the right song.
- `MIN_REFRESH_MS` goes from 5 s to about 1 s. Its reason (the Pi reporting radio
  changes every few seconds without a change) went away with #238; changes made
  by other phones or the web page then show within about a second.

### API

`web/API.md` documents `matches_selection` in the playback value. It stays API
version 1 (additive). Agents on other hosts may run an older version, so the web
page and the app treat a missing field as "unknown" and keep today's behavior.

## Tests

- Agent: a switch where the station is written before MPD switched
  (`false`, empty `now_playing`); same host, other stream (Ö3 → FM4); a TuneIn
  station whose stream URL was resolved again; a failed switch (MPD stopped:
  "Stopped", not "Switching"); no station (`null`).
- Agent: a finished station operation triggers an immediate observation of that
  output.
- Web server: a change of `matches_selection` causes a `playback-change` event
  (it is not one of the volatile fields in `_meaningful_snapshot`).
- Web page: the switching text in card and dialog.
- App: recorded Pi answers for `true`, `false` and a missing field; the spinner
  stays until `true`.
- On the reference Pi: the measurement above repeated; no wrong pair is seen.

## Rollout

1. Agent, web server and web page in one backend PR to `develop`; deployed to the
   test Pi with the owner's OK.
2. App release after that (rc.3); it keeps working with Pis that do not have the
   change yet.

## Acceptance (2026-12-12)

On the reference Pi, after the guided update to `8a00dc5`, with `GET /api/playback`
read every 0.25 s while switching "Stereo Rear" from the app:

| Switch | What the Pi reported |
|---|---|
| LoungeFM → ENERGY ÖSTERREICH | LoungeFM with its song, then at once ENERGY on the new song with `matches_selection: true`; the in-between state was too short for the web server's 2-second poll to see. |
| ENERGY → LoungeFM | For about 2 s LoungeFM selected while MPD still played ENERGY's song: `matches_selection: false` and an empty `now_playing`; then LoungeFM on its own song with its title. |

In both directions no answer paired the new station with the previous station's
song. The app (debug build against the Pi) kept the previous station and its song
with a spinner until the switch was done, then showed the new station with its
own song. ENERGY sends its first title several seconds after the stream starts;
until then the Pi rightly reports no song. The web page's "Switching to …" text
was not caught on screen in this short window; the JavaScript tests cover it.
