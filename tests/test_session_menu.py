"""Unit tests for session/waybar-session-menu."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "common"))

_loader = importlib.machinery.SourceFileLoader(
    "waybar_session_menu", str(ROOT / "session" / "waybar-session-menu")
)
_spec = importlib.util.spec_from_loader(_loader.name, _loader)
assert _spec is not None
session_module = importlib.util.module_from_spec(_spec)
sys.modules[_loader.name] = session_module
_loader.exec_module(session_module)
_GTK_READY = bool(session_module.Gtk.init_check())


def _fake_which(available: set[str]):
    return lambda name: f"/usr/bin/{name}" if name in available else None


class SessionMenuActionTests(unittest.TestCase):
    def test_defaults_with_hyprshutdown_on_hyprland(self) -> None:
        env = {"HYPRLAND_INSTANCE_SIGNATURE": "sig-123"}
        which = _fake_which({"loginctl", "systemctl", "hyprctl", "hyprshutdown"})
        actions = session_module.build_actions(which=which, env=env)

        self.assertEqual(actions["lock"].command, ("loginctl", "lock-session"))
        self.assertIsNone(actions["lock"].confirmation)
        self.assertEqual(actions["lock"].hint, "SUPER+L")
        self.assertEqual(actions["sleep"].command, ("systemctl", "suspend"))
        self.assertIsNone(actions["sleep"].confirmation)

        self.assertEqual(actions["logout"].command[:3], ("hyprctl", "dispatch", "exec"))
        self.assertIn("hyprshutdown", actions["logout"].command[3])
        self.assertEqual(actions["logout"].confirmation, "Log out?")

        self.assertIn("systemctl reboot", actions["restart"].command[3])
        self.assertEqual(actions["restart"].confirmation, "Restart?")

        self.assertIn("systemctl poweroff", actions["shutdown"].command[3])
        self.assertEqual(actions["shutdown"].confirmation, "Shut down?")

    def test_defaults_without_hyprshutdown_on_hyprland(self) -> None:
        env = {"HYPRLAND_INSTANCE_SIGNATURE": "sig-123"}
        which = _fake_which({"loginctl", "systemctl", "hyprctl"})
        actions = session_module.build_actions(which=which, env=env)

        self.assertEqual(actions["logout"].command, ("hyprctl", "dispatch", "exit"))
        self.assertEqual(actions["restart"].command, ("systemctl", "reboot"))
        self.assertEqual(actions["shutdown"].command, ("systemctl", "poweroff"))
        self.assertEqual(actions["logout"].requires, ())

    def test_defaults_outside_hyprland_and_without_loginctl(self) -> None:
        env = {"XDG_SESSION_ID": "42"}
        which = _fake_which({"systemctl", "hyprlock"})
        actions = session_module.build_actions(which=which, env=env)

        self.assertEqual(actions["lock"].command, ("hyprlock",))
        self.assertEqual(actions["logout"].command, ("loginctl", "terminate-session", "42"))
        self.assertEqual(actions["restart"].command, ("systemctl", "reboot"))
        self.assertEqual(actions["shutdown"].command, ("systemctl", "poweroff"))

    def test_env_command_overrides(self) -> None:
        env = {
            "WAYBAR_SESSION_LOCK_CMD": "hyprlock --immediate",
            "WAYBAR_SESSION_SLEEP_CMD": "loginctl suspend",
            "WAYBAR_SESSION_LOGOUT_CMD": "swaymsg exit",
            "WAYBAR_SESSION_RESTART_CMD": "loginctl reboot",
            "WAYBAR_SESSION_SHUTDOWN_CMD": "loginctl poweroff",
            "WAYBAR_SESSION_LOCK_HINT": "",
        }
        actions = session_module.build_actions(which=_fake_which(set()), env=env)
        self.assertEqual(actions["lock"].command, ("hyprlock", "--immediate"))
        self.assertEqual(actions["lock"].hint, "")
        self.assertEqual(actions["sleep"].command, ("loginctl", "suspend"))
        self.assertEqual(actions["logout"].command, ("swaymsg", "exit"))
        self.assertEqual(actions["restart"].command, ("loginctl", "reboot"))
        self.assertEqual(actions["shutdown"].command, ("loginctl", "poweroff"))

    def test_session_lock_cmd_alias(self) -> None:
        env = {"SESSION_LOCK_CMD": "swaylock -f"}
        actions = session_module.build_actions(which=_fake_which({"loginctl"}), env=env)
        self.assertEqual(actions["lock"].command, ("swaylock", "-f"))

    def test_find_missing_executable(self) -> None:
        action = session_module.Action(
            label="Test",
            icon="x",
            command=("systemctl", "reboot"),
            requires=("hyprshutdown",),
        )
        self.assertEqual(
            session_module._find_missing_executable(action, which=_fake_which({"systemctl"})),
            "hyprshutdown",
        )
        self.assertIsNone(
            session_module._find_missing_executable(
                action, which=_fake_which({"systemctl", "hyprshutdown"})
            )
        )


@unittest.skipUnless(_GTK_READY, "No display available for GTK 4 widget tests")
class SessionMenuWidgetTests(unittest.TestCase):
    def test_destructive_action_opens_confirmation_and_cancel_returns(self) -> None:
        app = session_module.SessionMenu(
            actions=session_module.build_actions(
                which=_fake_which({"loginctl", "systemctl"}),
                env={},
            )
        )
        window = session_module.Gtk.Window()
        stack = session_module.Gtk.Stack()
        stack.add_named(app.build_action_page(), "actions")
        stack.add_named(app.build_confirmation_page(), "confirmation")
        stack.set_visible_child_name("actions")
        window.set_child(stack)
        app.window = window
        app.stack = stack
        self.assertEqual(app.stack.get_visible_child_name(), "actions")

        app.on_action_clicked(None, "restart")
        self.assertEqual(app.pending_action, "restart")
        self.assertEqual(app.stack.get_visible_child_name(), "confirmation")
        self.assertEqual(app.confirm_title.get_label(), "Restart?")
        self.assertEqual(app.confirm_button.get_label(), "Restart")

        app.cancel_confirmation()
        self.assertIsNone(app.pending_action)
        self.assertEqual(app.stack.get_visible_child_name(), "actions")

        window.destroy()


if __name__ == "__main__":
    unittest.main()
