# Idea: networks beyond a normal home network

Status: **idea, not scheduled** (2026-12-20): after 1.0.0. 1.0.0 supports
delivery to a normal home network (decision D1 of the
[release plan](./general_open_release-1-0-0.md#open-decisions), owner
2026-12-19): Wi-Fi with WPA2- or WPA3-Personal, addresses outside Docker's
`172.17.0.0/16` and `172.18.0.0/16`, Internet with NTP, mDNS allowed. The
[install guide](../documentation/install-new-pi.md#which-networks-work) states
these limits. This idea collects what the
[network relocation plan](./general_done_network-relocation.md) left undecided,
and the cable finding of the 1.0.0 acceptance.

## Per-interface routing (cable plugged in while playing over Wi-Fi)

Found in the delivery test on 2026-12-19: with the Pi on Wi-Fi and the radio
playing, plugging in the Ethernet cable stopped the streams for 30 to 45 s.
The cable's default route takes over, the streams' packets leave through it,
and the connections stall until the playback watchdog restarts them.
Accepted for 1.0.0 as a known limit. Directions: route each connection out of
the interface it started on (source-based routing per interface), or restart
the streams at once when the default route changes rather than waiting for
the watchdog.

## Undecided aspects of the relocation plan

Details and directions are in the
[relocation plan](./general_done_network-relocation.md#aspects-in-detail).

| Aspect | Question |
|---|---|
| 4. Docker ranges versus the new LAN | Remove the unused Docker networks, choose a less common address pool, and check for overlaps whenever the network changes, not only at deploy time. |
| 5. Time | Order services after time synchronization, show the clock state, a local time source for networks that block NTP. |
| 6. Operator and user access | One place per site for the Pi's address on the controller (today two files, see the install guide); client isolation on guest networks; the web UI on networks that are not trusted. |
| 7. Special networks | Captive portals (hotels), WPA-Enterprise, client isolation, IPv6 only. |
| 8. The Wi-Fi hotspot | What may fail quietly while `musicpi-setup` is up; its subnet against the Docker ranges. |

## Related

- [Follow-ups after 1.0.0](./general_new_follow-ups-after-1-0-0.md#network-changes):
  renew the web certificate on a network change.
- [Guided diagnostics](./general_idea_guided-diagnostics.md): explaining clock
  and network problems to the user.
- [Wi-Fi bootstrap](./general_done_wifi-bootstrap.md).
