"""Small PulseAudio-compatible control layer for PipeWire/PulseAudio servers."""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
from dataclasses import dataclass
from typing import Callable


class AudioError(RuntimeError):
    pass


@dataclass(frozen=True)
class Device:
    index: int
    name: str
    label: str
    detail: str
    muted: bool
    channels: tuple[int, ...]
    available: bool

    @property
    def volume(self) -> float:
        # Match PulseAudio's maximum-channel volume, preserving the balance.
        return max(self.channels, default=0) * 100 / 65536


@dataclass(frozen=True)
class Snapshot:
    outputs: tuple[Device, ...]
    inputs: tuple[Device, ...]
    default_output: str
    default_input: str

    def devices(self, kind: str) -> tuple[Device, ...]:
        return self.outputs if kind == "sink" else self.inputs

    def selected(self, kind: str) -> Device | None:
        name = self.default_output if kind == "sink" else self.default_input
        return next((item for item in self.devices(kind) if item.name == name), None)


def parse_device(raw: dict) -> Device:
    properties = raw.get("properties", {})
    label = properties.get("node.nick") or properties.get("device.description")
    label = label or raw.get("description") or raw["name"]
    active_port = next(
        (port for port in raw.get("ports", []) if port["name"] == raw.get("active_port")),
        {},
    )
    detail = active_port.get("description", "")
    if properties.get("device.bus") == "usb":
        detail = f"USB · {detail}" if detail else "USB audio"
    if properties.get("media.class") == "Audio/Source/Virtual":
        detail = "Virtual input"
    return Device(
        index=int(raw["index"]),
        name=raw["name"],
        label=label,
        detail=detail,
        muted=bool(raw.get("mute", False)),
        channels=tuple(int(channel["value"]) for channel in raw.get("volume", {}).values()),
        available=active_port.get("availability") != "not available",
    )


def parse_snapshot(info: dict, sinks: list, sources: list) -> Snapshot:
    default_input = info.get("default_source_name", "")
    inputs = []
    for raw in sources:
        properties = raw.get("properties", {})
        if raw["name"].endswith(".monitor") or properties.get("device.class") == "monitor":
            continue
        # Screen-share mixes are not microphones. Retain one if the user
        # explicitly selected it elsewhere, so the default is never misreported.
        if properties.get("media.class") == "Audio/Source/Virtual" and raw["name"] != default_input:
            continue
        inputs.append(parse_device(raw))
    return Snapshot(
        outputs=tuple(parse_device(raw) for raw in sinks),
        inputs=tuple(inputs),
        default_output=info.get("default_sink_name", ""),
        default_input=default_input,
    )


class Backend:
    def __init__(self, runner: Callable | None = None) -> None:
        self.runner = runner or subprocess.run

    def command(self, *arguments: str, json_output: bool = False):
        command = [shutil.which("pactl") or "/usr/bin/pactl"]
        if json_output:
            command.extend(("--format=json",))
        command.extend(arguments)
        try:
            result = self.runner(
                command,
                capture_output=True,
                text=True,
                timeout=3,
                env={**os.environ, "LC_ALL": "C"},
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise AudioError("The audio service did not respond.") from error
        if result.returncode:
            raise AudioError(result.stderr.strip() or "The audio command failed.")
        if not json_output:
            return result.stdout
        try:
            return json.loads(result.stdout)
        except (TypeError, json.JSONDecodeError) as error:
            raise AudioError("The audio service returned an invalid response.") from error

    def snapshot(self) -> Snapshot:
        return parse_snapshot(
            self.command("info", json_output=True),
            self.command("list", "sinks", json_output=True),
            self.command("list", "sources", json_output=True),
        )

    @staticmethod
    def check_kind(kind: str) -> None:
        if kind not in ("sink", "source"):
            raise AudioError("Unknown audio device type.")

    def set_volume(self, kind: str, name: str, percent: float) -> None:
        self.check_kind(kind)
        if not math.isfinite(percent):
            raise AudioError("Invalid volume.")
        # Never amplify above 100%. Read live channels rather than cached state.
        devices = self.command("list", f"{kind}s", json_output=True)
        device = next((parse_device(raw) for raw in devices if raw["name"] == name), None)
        if device is None:
            raise AudioError("This audio device is no longer connected.")
        target = round(max(0, min(100, percent)) * 65536 / 100)
        peak = max(device.channels, default=0)
        values = [round(value * target / peak) if peak else target for value in device.channels]
        if not values:
            raise AudioError("This audio device has no volume control.")
        self.command(f"set-{kind}-volume", name, *(str(value) for value in values))

    def toggle_mute(self, kind: str, name: str) -> None:
        self.check_kind(kind)
        self.command(f"set-{kind}-mute", name, "toggle")

    def select_device(self, kind: str, name: str) -> str:
        self.check_kind(kind)
        snapshot = self.snapshot()
        target = next((device for device in snapshot.devices(kind) if device.name == name), None)
        if target is None or not target.available:
            raise AudioError("This audio device is no longer available.")
        old = snapshot.selected(kind)
        if old is not None and old.name == name:
            return ""
        stream_type = "sink-inputs" if kind == "sink" else "source-outputs"
        move_command = "move-sink-input" if kind == "sink" else "move-source-output"
        streams = self.command("list", stream_type, json_output=True) if old else []
        self.command(f"set-default-{kind}", name)
        failures = 0
        for stream in streams:
            # Follow the old default only. Preserve intentionally separate routes,
            # such as dedicated screen-share or recording audio inputs.
            if stream.get(kind) == old.index:
                try:
                    self.command(move_command, str(stream["index"]), name)
                except AudioError:
                    failures += 1
        return "Device selected. Some apps kept their previous device." if failures else ""
