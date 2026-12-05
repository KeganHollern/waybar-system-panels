"""GTK control tests for audio/waybar-audio-panel with a simulated panel and no real audio writes."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "audio"))
sys.path.insert(0, str(ROOT / "common"))
sys.path.insert(0, str(ROOT / "tests"))

from audio_backend import parse_snapshot  # noqa: E402
from test_audio_backend import raw_device  # noqa: E402


_loader = importlib.machinery.SourceFileLoader(
    "waybar_audio_panel", str(ROOT / "audio" / "waybar-audio-panel")
)
_spec = importlib.util.spec_from_loader(_loader.name, _loader)
assert _spec is not None
panel_module = importlib.util.module_from_spec(_spec)
_loader.exec_module(panel_module)
_GTK_READY = bool(panel_module.Gtk.init_check())


@unittest.skipUnless(_GTK_READY, "No display available for GTK 4 widget tests")
class AudioControlTests(unittest.TestCase):
    def setUp(self):
        self.panel = Mock()
        self.panel.controls = {}
        self.panel.volume_pending = {}
        self.panel.run_operation.side_effect = lambda work: work()
        self.controls = panel_module.AudioControls(
            self.panel, "sink", "Output", "audio-volume-high-symbolic"
        )
        self.panel.controls["sink"] = self.controls
        self.sinks = [raw_device(), raw_device(2, "headphones")]
        self.sources = [raw_device(3, "mic")]
        self.info = {"default_sink_name": "speakers", "default_source_name": "mic"}

    def render(self):
        self.controls.render(parse_snapshot(self.info, self.sinks, self.sources))

    def test_render_does_not_change_audio(self):
        self.render()
        self.panel.queue_volume.assert_not_called()
        self.panel.run_operation.assert_not_called()
        self.assertEqual(self.controls.scale.get_value(), 100)

    def test_external_volume_change_does_not_write_back(self):
        self.render()
        self.sinks[0]["volume"] = {"left": {"value": 32768}}
        self.render()
        self.assertEqual(self.controls.scale.get_value(), 50)
        self.panel.queue_volume.assert_not_called()

    def test_external_device_change_does_not_write(self):
        self.render()
        self.info["default_sink_name"] = "headphones"
        self.render()
        self.assertEqual(self.controls.name, "headphones")
        self.panel.queue_volume.assert_not_called()
        self.panel.run_operation.assert_not_called()

    def test_slider_callback_targets_selected_device(self):
        self.render()
        self.controls.scale.set_value(65)
        self.panel.queue_volume.assert_called_once_with("sink", "speakers", 65)

    def test_refresh_does_not_pull_a_dragging_slider_back(self):
        self.render()
        self.controls.begin_drag()
        self.controls.scale.set_value(65)
        self.render()
        self.assertEqual(self.controls.scale.get_value(), 65)

    def test_pending_volume_stays_on_slider(self):
        self.render()
        self.controls.scale.set_value(65)
        self.panel.volume_pending["sink"] = ("speakers", 65)
        self.render()
        self.assertEqual(self.controls.scale.get_value(), 65)

    def test_mute_callback_uses_selected_device(self):
        self.render()
        self.controls.toggle_mute()
        self.panel.backend.toggle_mute.assert_called_once_with("sink", "speakers")

    def test_device_callback_does_not_change_volume_or_mute(self):
        self.render()
        self.controls.choose_device(None, "headphones")
        self.panel.backend.select_device.assert_called_once_with("sink", "headphones")
        self.panel.backend.toggle_mute.assert_not_called()
        self.panel.queue_volume.assert_not_called()

    def test_muted_state_has_a_separate_visual_state(self):
        self.sinks[0]["mute"] = True
        self.render()
        self.assertTrue(self.controls.mute_button.has_css_class("muted"))
        self.assertEqual(self.controls.status.get_label(), "Muted")
        self.panel.run_operation.assert_not_called()

    def test_missing_default_disables_audio_writes(self):
        self.info["default_sink_name"] = "disconnected"
        self.render()
        self.assertFalse(self.controls.scale.get_sensitive())
        self.assertFalse(self.controls.mute_button.get_sensitive())
        self.controls.scale.set_value(50)
        self.controls.toggle_mute()
        self.panel.queue_volume.assert_not_called()
        self.panel.run_operation.assert_not_called()


if __name__ == "__main__":
    unittest.main()
