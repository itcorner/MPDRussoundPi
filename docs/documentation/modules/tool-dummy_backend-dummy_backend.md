# `tool/dummy_backend/dummy_backend.py`

## Documentation

Provides a TCP Russound simulator with configurable zone/keypad state, RNET request parsing, state persistence, unsolicited updates, display handling, and optional terminal UI support.

## Requirements

- Python 3.11+.
- Local TCP sockets; curses is needed only for the optional TUI.
- State JSON matching the simulator's zone and keypad schema.

## Test Cases

[Dummy backend tests](../../../tests/test_dummy_backend.py) compare replies, change messages and keypad events with frames recorded from a CAA66, and cover missing controllers, the ignored all-zones frame, persistence with and without the TUI, change messages through the real connector, broadcast and targeted keypad displays, and ignored unsimulated keypads.

## Blind Spots

Many parser branches, malformed frames, all zone fields, TUI behavior, concurrent client failures, and command-line startup/shutdown paths are untested.
