"""Unit tests for audio/audio_backend.py. All server responses and writes are simulated."""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "audio"))

from audio_backend import AudioError, Backend  # noqa: E402


def raw_device(index=1, name="speakers", channels=(65536, 65536), **properties):
    return {
        "index": index,
        "name": name,
        "description": name,
        "mute": False,
        "volume": {str(i): {"value": volume} for i, volume in enumerate(channels)},
        "properties": properties,
        "ports": [],
    }


class AudioBackendTests(unittest.TestCase):
    def setUp(self):
        self.commands = []
        self.info = {"default_sink_name": "speakers", "default_source_name": "mic"}
        self.sinks = [raw_device(), raw_device(2, "headphones")]
        self.sources = [raw_device(3, "mic"), raw_device(4, "usb-mic")]
        self.streams = []
        self.fail_command = None
        self.backend = Backend(self.runner)

    def runner(self, command, **_kwargs):
        self.commands.append(command)
        args = command[1:]
        if args[0] == "--format=json":
            args = args[1:]
        payload = {
            ("info",): self.info,
            ("list", "sinks"): self.sinks,
            ("list", "sources"): self.sources,
            ("list", "sink-inputs"): self.streams,
            ("list", "source-outputs"): self.streams,
        }.get(tuple(args), "")
        failed = args[0] == self.fail_command
        return subprocess.CompletedProcess(
            command, int(failed), json.dumps(payload), "Simulated failure" if failed else ""
        )

    def writes(self):
        return [command[1:] for command in self.commands if command[1] != "--format=json"]

    def test_snapshot_is_read_only(self):
        state = self.backend.snapshot()
        self.assertEqual(state.selected("sink").name, "speakers")
        self.assertEqual(state.selected("source").name, "mic")
        self.assertEqual(self.writes(), [])

    def test_monitor_and_screen_share_sources_are_not_microphones(self):
        self.sources += [
            raw_device(5, "speakers.monitor"),
            raw_device(6, "monitor", **{"device.class": "monitor"}),
            raw_device(7, "virtual-screen-share", **{"media.class": "Audio/Source/Virtual"}),
        ]
        self.assertEqual([device.name for device in self.backend.snapshot().inputs], ["mic", "usb-mic"])

    def test_explicit_virtual_default_is_retained(self):
        self.info["default_source_name"] = "virtual-mic"
        self.sources += [raw_device(7, "virtual-mic", **{"media.class": "Audio/Source/Virtual"})]
        self.assertEqual(self.backend.snapshot().selected("source").name, "virtual-mic")

    def test_unknown_default_has_no_fake_fallback(self):
        self.info["default_sink_name"] = "disconnected"
        self.assertIsNone(self.backend.snapshot().selected("sink"))

    def test_friendly_name_uses_node_nick(self):
        self.sinks[0]["properties"] = {"node.nick": "USB DAC", "device.description": "Long name"}
        self.assertEqual(self.backend.snapshot().selected("sink").label, "USB DAC")

    def test_volume_preserves_channel_balance(self):
        self.sinks[0]["volume"]["1"]["value"] = 32768
        self.backend.set_volume("sink", "speakers", 50)
        self.assertEqual(self.writes(), [["set-sink-volume", "speakers", "32768", "16384"]])

    def test_volume_has_a_100_percent_cap(self):
        self.backend.set_volume("sink", "speakers", 200)
        self.assertEqual(self.writes()[0][-2:], ["65536", "65536"])

    def test_volume_cannot_be_negative(self):
        self.backend.set_volume("sink", "speakers", -10)
        self.assertEqual(self.writes()[0][-2:], ["0", "0"])

    def test_zero_volume_can_increase(self):
        self.sinks[0]["volume"] = {"left": {"value": 0}, "right": {"value": 0}}
        self.backend.set_volume("sink", "speakers", 25)
        self.assertEqual(self.writes()[0][-2:], ["16384", "16384"])

    def test_microphone_volume_uses_source_command(self):
        self.backend.set_volume("source", "mic", 50)
        self.assertEqual(self.writes(), [["set-source-volume", "mic", "32768", "32768"]])

    def test_missing_device_does_not_write(self):
        with self.assertRaises(AudioError):
            self.backend.set_volume("sink", "gone", 50)
        self.assertEqual(self.writes(), [])

    def test_nonfinite_volume_does_not_write(self):
        with self.assertRaises(AudioError):
            self.backend.set_volume("sink", "speakers", float("nan"))
        self.assertEqual(self.commands, [])

    def test_invalid_device_type_does_not_write(self):
        with self.assertRaises(AudioError):
            self.backend.toggle_mute("card", "something")
        self.assertEqual(self.commands, [])

    def test_mutes_are_separate(self):
        self.backend.toggle_mute("sink", "speakers")
        self.backend.toggle_mute("source", "mic")
        self.assertEqual(
            self.writes(),
            [
                ["set-sink-mute", "speakers", "toggle"],
                ["set-source-mute", "mic", "toggle"],
            ],
        )

    def test_same_default_selection_does_not_write(self):
        self.backend.select_device("sink", "speakers")
        self.assertEqual(self.writes(), [])

    def test_output_selection_only_moves_streams_on_old_default(self):
        self.streams = [{"index": 10, "sink": 1}, {"index": 11, "sink": 2}]
        self.backend.select_device("sink", "headphones")
        self.assertEqual(
            self.writes(),
            [
                ["set-default-sink", "headphones"],
                ["move-sink-input", "10", "headphones"],
            ],
        )

    def test_microphone_selection_does_not_move_screen_share(self):
        self.streams = [{"index": 10, "source": 3}, {"index": 11, "source": 295}]
        self.backend.select_device("source", "usb-mic")
        self.assertEqual(
            self.writes(),
            [
                ["set-default-source", "usb-mic"],
                ["move-source-output", "10", "usb-mic"],
            ],
        )

    def test_default_error_does_not_move_streams(self):
        self.fail_command = "set-default-sink"
        self.streams = [{"index": 10, "sink": 1}]
        with self.assertRaises(AudioError):
            self.backend.select_device("sink", "headphones")
        self.assertEqual(self.writes(), [["set-default-sink", "headphones"]])

    def test_partial_move_error_is_reported(self):
        self.fail_command = "move-sink-input"
        self.streams = [{"index": 10, "sink": 1}]
        self.assertIn("Some apps", self.backend.select_device("sink", "headphones"))

    def test_unavailable_device_cannot_be_selected(self):
        self.sinks[1]["ports"] = [{"name": "headphones", "availability": "not available"}]
        self.sinks[1]["active_port"] = "headphones"
        with self.assertRaises(AudioError):
            self.backend.select_device("sink", "headphones")
        self.assertEqual(self.writes(), [])

    def test_timeout_has_readable_error(self):
        backend = Backend(Mock(side_effect=subprocess.TimeoutExpired("pactl", 3)))
        with self.assertRaisesRegex(AudioError, "did not respond"):
            backend.snapshot()

    def test_bad_json_has_readable_error(self):
        backend = Backend(Mock(return_value=subprocess.CompletedProcess([], 0, "invalid", "")))
        with self.assertRaisesRegex(AudioError, "invalid response"):
            backend.snapshot()


if __name__ == "__main__":
    unittest.main()
