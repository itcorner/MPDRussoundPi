"""The reason an update stopped, from the target to the System page (follow-up of the image updates plan)."""

from __future__ import annotations

import io
import json
from pathlib import Path
import struct
import tempfile
import unittest
from uuid import uuid4

from tool.deployment_audio import AudioError
from tool.deployment_channel import (REASON_LIMIT, Channel, ChannelError, error_event, public_reason,
                                     received_reason)
from tool.deployment_compose import ComposeError
from tool.deployment_operator import controller


def frames(*events):
    return b"".join(struct.pack("!Q", len(raw)) + raw
                    for raw in ((json.dumps(event, sort_keys=True) + "\n").encode() for event in events))


class PublicReasonTests(unittest.TestCase):
    def test_only_the_tools_own_refusals_are_public(self):
        refusal = "Service identity lacks required access to runtime data or protected inputs"
        self.assertEqual(error_event(ComposeError(refusal)), {"event": "error", "reason": refusal})
        self.assertEqual(public_reason(AudioError("The proxy port 8443 is used by something else")),
                         "The proxy port 8443 is used by something else")
        for foreign in (OSError("/etc/shadow: permission denied"), ValueError("raw json detail"),
                        KeyError("x"), RuntimeError("boom")):
            with self.subTest(error=foreign):
                self.assertIsNone(public_reason(foreign))
                self.assertEqual(error_event(foreign), {"event": "error"})

    def test_paths_are_shortened_and_texts_bounded(self):
        text = public_reason(ComposeError("The secrets directory /srv/russound/secrets is missing;\nsee /home/u/x.json"))
        self.assertEqual(text, "The secrets directory …/secrets is missing; see …/x.json")
        self.assertNotIn("/srv", text)
        long = public_reason(ComposeError("x" * 1000))
        self.assertEqual(len(long), REASON_LIMIT)
        self.assertTrue(long.endswith("…"))
        self.assertIsNone(public_reason(ComposeError("   ")))

    def test_a_received_reason_is_checked_again(self):
        self.assertEqual(received_reason({"reason": "a\x1b[31m red\nline"}), "a[31m red line")
        self.assertIsNone(received_reason({"reason": 5}))
        self.assertIsNone(received_reason({}))
        self.assertEqual(len(received_reason({"reason": "y" * 5000})), REASON_LIMIT)


class ControllerTests(unittest.TestCase):
    def test_the_target_reason_reaches_the_error(self):
        evidence = Path(tempfile.mkdtemp())
        refusal = "Service identity lacks required access to runtime data or protected inputs"
        for event, reason in (({"event": "error", "reason": refusal}, refusal), ({"event": "error"}, None)):
            with self.subTest(reason=reason):
                channel = Channel(io.BytesIO(frames(event)), io.BytesIO())
                with self.assertRaises(ChannelError) as raised:
                    controller(channel, {"action": "deploy", "operation": str(uuid4())}, evidence, lambda review: None)
                self.assertEqual(raised.exception.reason, reason)
                self.assertIn("Target operation failed", str(raised.exception))
                if reason:
                    self.assertIn(refusal, str(raised.exception))


if __name__ == "__main__":
    unittest.main()
