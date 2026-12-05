"""Unit tests for common/panel_common.py."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "common"))

from panel_common import (  # noqa: E402
    find_layer_shell_library,
    panel_config_dir,
    resolve_popup_position,
    resolve_style_path,
    suite_config_dir,
)


class PanelCommonTests(unittest.TestCase):
    def test_config_dirs_respect_xdg_config_home(self) -> None:
        env = {"XDG_CONFIG_HOME": "/tmp/custom-xdg"}
        self.assertEqual(suite_config_dir(env), Path("/tmp/custom-xdg/waybar-system-panels"))
        self.assertEqual(panel_config_dir("wifi", env), Path("/tmp/custom-xdg/waybar-system-panels/wifi"))

    def test_resolve_style_path_prefers_installed_over_local(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            xdg = base / "xdg"
            local_dir = base / "repo" / "wifi"
            local_dir.mkdir(parents=True)
            local_css = local_dir / "style.css"
            local_css.write_text("/* local */", encoding="utf-8")

            env = {"XDG_CONFIG_HOME": str(xdg)}
            self.assertEqual(resolve_style_path("wifi", local_dir, env), local_css)

            installed_dir = xdg / "waybar-system-panels" / "wifi"
            installed_dir.mkdir(parents=True)
            installed_css = installed_dir / "style.css"
            installed_css.write_text("/* installed */", encoding="utf-8")
            self.assertEqual(resolve_style_path("wifi", local_dir, env), installed_css)

    def test_find_layer_shell_library_respects_override(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_lib = Path(td) / "libgtk4-layer-shell.so"
            fake_lib.write_bytes(b"")
            self.assertEqual(
                find_layer_shell_library({"WAYBAR_LAYER_SHELL_LIB": str(fake_lib)}),
                str(fake_lib),
            )
            self.assertIsNone(
                find_layer_shell_library({"WAYBAR_LAYER_SHELL_LIB": str(Path(td) / "missing.so")})
            )

    def test_resolve_popup_position_centers_on_top_bar_cursor(self) -> None:
        def fake_ipc(cmd: str):
            if cmd == "j/monitors":
                return [{"focused": True, "x": 0, "y": 0, "width": 2560, "scale": 1.0, "reserved": [0, 38, 0, 0]}]
            if cmd == "j/cursorpos":
                return {"x": 2000, "y": 20}
            return None

        margin_start, margin_top = resolve_popup_position(390, 400, ipc_query=fake_ipc)
        self.assertEqual(margin_start, 2000 - 195)
        self.assertEqual(margin_top, 8)

    def test_resolve_popup_position_falls_back_when_cursor_is_below_bar(self) -> None:
        def fake_ipc(cmd: str):
            if cmd == "j/monitors":
                return [{"focused": True, "x": 0, "y": 0, "width": 1920, "scale": 1.0, "reserved": [0, 36, 0, 0]}]
            if cmd == "j/cursorpos":
                return {"x": 900, "y": 500}
            return None

        margin_start, margin_top = resolve_popup_position(390, 400, ipc_query=fake_ipc)
        self.assertEqual(margin_start, (1920 - 400) - 195)
        self.assertEqual(margin_top, 8)

    def test_resolve_popup_position_handles_missing_hyprland(self) -> None:
        margin_start, margin_top = resolve_popup_position(390, 355, ipc_query=lambda _cmd: None)
        self.assertEqual(margin_start, (1920 - 355) - 195)
        self.assertEqual(margin_top, 8)


if __name__ == "__main__":
    unittest.main()
