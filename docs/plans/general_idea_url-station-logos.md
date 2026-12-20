# Idea: logos for plain URL stations

Status: **idea, not scheduled** (noted 2026-11-29 during the installer acceptance).

## Observation

The Playback page shows a logo only for TuneIn stations: `web/static/playback.js`
builds it from the TuneIn station ID on TuneIn's CDN. Stations of type `url`
(for example "Radio 88.6" in the reference profile) have no image source, so
their cards and favorites show none.

## Possible approach

- An optional `image` field per `url` station (HTTPS, public address only,
  checked like stream URLs), shown like the TuneIn logos with the same
  one-attempt caching.
- Or the station's favicon or a stream metadata image; both need a fetch
  through the agent and its egress rules, so the explicit field is simpler.

Needs a decision on where the image is fetched (browser or agent) and how it is
validated.
