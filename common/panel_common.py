"""Shared pure-stdlib helpers for waybar-system-panels."""

from __future__ import annotations

import json
import os
import socket
import sys
from pathlib import Path
from typing import Any

SUITE_NAME = "waybar-system-panels"

_LAYER_SHELL_CANDIDATES: tuple[str, ...] = (
    "/usr/lib/libgtk4-layer-shell.so",
    "/usr/lib/libgtk4-layer-shell.so.0",
    "/usr/lib64/libgtk4-layer-shell.so",
    "/usr/lib64/libgtk4-layer-shell.so.0",
    "/usr/lib/x86_64-linux-gnu/libgtk4-layer-shell.so",
    "/usr/lib/x86_64-linux-gnu/libgtk4-layer-shell.so.0",
    "/usr/lib/aarch64-linux-gnu/libgtk4-layer-shell.so",
    "/usr/lib/aarch64-linux-gnu/libgtk4-layer-shell.so.0",
    "/usr/local/lib/libgtk4-layer-shell.so",
    "/usr/local/lib/libgtk4-layer-shell.so.0",
)


def suite_config_dir(env: dict[str, str] | os._Environ[str] | None = None) -> Path:
    """Return $XDG_CONFIG_HOME/waybar-system-panels (default ~/.config/waybar-system-panels)."""
    source = os.environ if env is None else env
    xdg = source.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else (Path.home() / ".config")
    return base / SUITE_NAME


def panel_config_dir(panel_name: str, env: dict[str, str] | os._Environ[str] | None = None) -> Path:
    """Return the per-panel config directory under the shared suite config base."""
    return suite_config_dir(env) / panel_name


def resolve_style_path(
    panel_name: str,
    script_dir: Path,
    env: dict[str, str] | os._Environ[str] | None = None,
) -> Path:
    """Resolve style.css from the installed config dir first, then the script directory."""
    installed = panel_config_dir(panel_name, env) / "style.css"
    local = script_dir / "style.css"
    for candidate in (installed, local):
        if candidate.is_file():
            return candidate
    return installed


def find_layer_shell_library(env: dict[str, str] | os._Environ[str] | None = None) -> str | None:
    """Locate libgtk4-layer-shell.so across standard Linux library directories."""
    source = os.environ if env is None else env
    override = source.get("WAYBAR_LAYER_SHELL_LIB", "").strip()
    if override:
        return override if os.path.isfile(override) else None
    for candidate in _LAYER_SHELL_CANDIDATES:
        if os.path.isfile(candidate):
            return candidate
    return None


def ensure_layer_shell(env_var: str, prog: str, script_file: str, argv: list[str]) -> None:
    """Re-exec once with libgtk4-layer-shell.so preloaded before PyGObject loads Wayland."""
    if os.environ.get(env_var) == "1":
        return
    library = find_layer_shell_library()
    if library is None:
        raise SystemExit(
            f"{prog}: missing libgtk4-layer-shell.so "
            "(install gtk4-layer-shell or set WAYBAR_LAYER_SHELL_LIB)"
        )
    environment = os.environ.copy()
    preload = environment.get("LD_PRELOAD", "")
    environment["LD_PRELOAD"] = f"{library}:{preload}" if preload else library
    environment[env_var] = "1"
    os.execve(sys.executable, [sys.executable, os.path.abspath(script_file), *argv], environment)


def hypr_ipc_json(command: str) -> Any | None:
    """Query Hyprland's UNIX IPC socket for JSON data, returning None outside Hyprland."""
    xdg = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"
    sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
    sock_path: Path | None = None
    if sig:
        candidate = Path(xdg) / "hypr" / sig / ".socket.sock"
        if candidate.exists():
            sock_path = candidate
    if sock_path is None:
        hypr_dir = Path(xdg) / "hypr"
        if hypr_dir.is_dir():
            candidates = sorted(
                hypr_dir.glob("*/.socket.sock"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            if candidates:
                sock_path = candidates[0]
    if sock_path is None:
        return None
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.2)
            sock.connect(str(sock_path))
            sock.sendall(command.encode("utf-8"))
            chunks: list[bytes] = []
            while True:
                data = sock.recv(65536)
                if not data:
                    break
                chunks.append(data)
        return json.loads(b"".join(chunks).decode("utf-8"))
    except (OSError, ValueError):
        return None


def resolve_popup_position(
    card_width: int,
    fallback_right_offset: int,
    *,
    ipc_query=hypr_ipc_json,
) -> tuple[int, int]:
    """Return (margin_start, margin_top) aligned under the clicked Waybar icon on Hyprland."""
    mon_x, mon_y, mon_w, top_reserved = 0, 0, 1920, 37
    monitors = ipc_query("j/monitors")
    if isinstance(monitors, list) and monitors:
        focused = next((m for m in monitors if m.get("focused")), monitors[0])
        scale = float(focused.get("scale") or 1.0) or 1.0
        mon_x = int(focused.get("x") or 0)
        mon_y = int(focused.get("y") or 0)
        mon_w = max(card_width + 28, int(round(float(focused.get("width") or 1920) / scale)))
        reserved = focused.get("reserved") or [0, 37, 0, 0]
        if isinstance(reserved, list) and len(reserved) >= 2 and int(reserved[1]) > 0:
            top_reserved = int(reserved[1])
    margin_top = 8
    max_start = max(14, mon_w - card_width - 14)
    pos = ipc_query("j/cursorpos")
    if isinstance(pos, dict) and "x" in pos and "y" in pos:
        cx = int(pos["x"]) - mon_x
        cy = int(pos["y"]) - mon_y
        if 0 <= cx <= mon_w and 0 <= cy <= max(56, top_reserved + 18):
            target = cx - (card_width // 2)
            return (max(14, min(max_start, target)), margin_top)
    target = (mon_w - fallback_right_offset) - (card_width // 2)
    return (max(14, min(max_start, target)), margin_top)
