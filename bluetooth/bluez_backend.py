"""Pure Gio/D-Bus BlueZ backend and pairing agent for waybar-bluetooth-panel."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable

import gi

gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

BLUEZ_BUS_NAME = "org.bluez"
OBJECT_MANAGER_IFACE = "org.freedesktop.DBus.ObjectManager"
PROPERTIES_IFACE = "org.freedesktop.DBus.Properties"
ADAPTER_IFACE = "org.bluez.Adapter1"
DEVICE_IFACE = "org.bluez.Device1"
BATTERY_IFACE = "org.bluez.Battery1"
AGENT_MANAGER_IFACE = "org.bluez.AgentManager1"
AGENT_IFACE = "org.bluez.Agent1"
AGENT_PATH = "/org/waybar/BluetoothPanel/agent"

AGENT_INTROSPECTION_XML = """
<node>
  <interface name="org.bluez.Agent1">
    <method name="Release"/>
    <method name="RequestPinCode">
      <arg name="device" type="o" direction="in"/>
      <arg name="pincode" type="s" direction="out"/>
    </method>
    <method name="DisplayPinCode">
      <arg name="device" type="o" direction="in"/>
      <arg name="pincode" type="s" direction="in"/>
    </method>
    <method name="RequestPasskey">
      <arg name="device" type="o" direction="in"/>
      <arg name="passkey" type="u" direction="out"/>
    </method>
    <method name="DisplayPasskey">
      <arg name="device" type="o" direction="in"/>
      <arg name="passkey" type="u" direction="in"/>
      <arg name="entered" type="q" direction="in"/>
    </method>
    <method name="RequestConfirmation">
      <arg name="device" type="o" direction="in"/>
      <arg name="passkey" type="u" direction="in"/>
    </method>
    <method name="RequestAuthorization">
      <arg name="device" type="o" direction="in"/>
    </method>
    <method name="AuthorizeService">
      <arg name="device" type="o" direction="in"/>
      <arg name="uuid" type="s" direction="in"/>
    </method>
    <method name="Cancel"/>
  </interface>
</node>
"""

_MAC_LIKE_RE = re.compile(r"^[0-9A-Fa-f]{2}(?:[:-][0-9A-Fa-f]{2}){5}$")

ICON_MAP: dict[str, str] = {
    "input-gaming": "input-gaming-symbolic",
    "input-keyboard": "input-keyboard-symbolic",
    "input-mouse": "input-mouse-symbolic",
    "input-tablet": "input-tablet-symbolic",
    "input-touchpad": "input-touchpad-symbolic",
    "audio-headphones": "audio-headphones-symbolic",
    "audio-headset": "audio-headset-symbolic",
    "audio-card": "audio-speakers-symbolic",
    "audio-speakers": "audio-speakers-symbolic",
    "phone": "phone-symbolic",
    "computer": "computer-symbolic",
    "network-wireless": "network-wireless-symbolic",
    "printer": "printer-network-symbolic",
    "camera-photo": "camera-photo-symbolic",
    "camera-video": "camera-web-symbolic",
}

GLYPH_MAP: dict[str, str] = {
    "input-gaming": "󰊴",
    "input-keyboard": "󰌌",
    "input-mouse": "󰍽",
    "input-tablet": "󰓶",
    "input-touchpad": "󰟸",
    "audio-headphones": "󰋋",
    "audio-headset": "󰋎",
    "audio-card": "󰓃",
    "audio-speakers": "󰓃",
    "phone": "󰏲",
    "computer": "󰌢",
    "network-wireless": "󰖩",
    "printer": "󰐪",
    "camera-photo": "󰄀",
    "camera-video": "󰄀",
}


class BluetoothError(RuntimeError):
    """Human-readable BlueZ error."""


@dataclass(frozen=True)
class AdapterState:
    path: str
    address: str
    alias: str
    powered: bool
    discovering: bool
    pairable: bool


@dataclass(frozen=True)
class BluetoothDevice:
    path: str
    adapter_path: str
    address: str
    name: str
    alias: str
    icon: str
    paired: bool
    bonded: bool
    trusted: bool
    connected: bool
    blocked: bool
    rssi: int | None
    battery: int | None

    @property
    def display_name(self) -> str:
        return (self.alias or self.name or self.address).strip()

    @property
    def is_named(self) -> bool:
        candidate = (self.name or self.alias or "").strip()
        if not candidate:
            return False
        return not is_mac_like_name(candidate, self.address)

    @property
    def symbolic_icon(self) -> str:
        return map_icon_name(self.icon)

    @property
    def icon_glyph(self) -> str:
        return map_icon_glyph(self.icon)


@dataclass(frozen=True)
class PanelSnapshot:
    adapter: AdapterState | None
    connected: tuple[BluetoothDevice, ...]
    paired: tuple[BluetoothDevice, ...]
    nearby: tuple[BluetoothDevice, ...]
    unnamed_nearby_count: int


@dataclass(frozen=True)
class AgentPrompt:
    kind: str  # "confirm", "display_passkey", "display_pin", "pin", "passkey", "authorize"
    device_path: str
    device_name: str
    code: str = ""
    respond: Callable[[bool, str | None], None] | None = None


def is_mac_like_name(label: str, address: str = "") -> bool:
    """Return True when a Bluetooth label is just a raw MAC address."""
    cleaned = label.strip()
    if not cleaned:
        return True
    if _MAC_LIKE_RE.match(cleaned):
        return True
    if address:
        norm_label = re.sub(r"[:-]", "", cleaned).lower()
        norm_addr = re.sub(r"[:-]", "", address).lower()
        if norm_label == norm_addr:
            return True
    return False


def map_icon_name(bluez_icon: str) -> str:
    """Map a BlueZ icon property to a guaranteed Adwaita symbolic icon."""
    if not bluez_icon:
        return "bluetooth-symbolic"
    if bluez_icon in ICON_MAP:
        return ICON_MAP[bluez_icon]
    for prefix, symbolic in ICON_MAP.items():
        if bluez_icon.startswith(prefix):
            return symbolic
    return "bluetooth-symbolic"


def map_icon_glyph(bluez_icon: str) -> str:
    """Map a BlueZ icon property to a theme-independent Nerd Font glyph."""
    if not bluez_icon:
        return "󰂯"
    if bluez_icon in GLYPH_MAP:
        return GLYPH_MAP[bluez_icon]
    for prefix, glyph in GLYPH_MAP.items():
        if bluez_icon.startswith(prefix):
            return glyph
    return "󰂯"


def format_rssi(rssi: int | None) -> str:
    """Return a concise signal strength hint from an RSSI dBm reading."""
    if rssi is None:
        return ""
    if rssi >= -58:
        return "Very close"
    if rssi >= -72:
        return "Strong signal"
    if rssi >= -85:
        return "Nearby"
    return "Weak signal"


def format_bluez_error(error: Exception | str, action: str = "") -> str:
    """Translate raw BlueZ D-Bus errors into concise user messages."""
    text = str(error)
    lower = text.lower()
    if "authenticationfailed" in lower:
        return "Pairing failed. Put the device in pairing mode and try again."
    if "authenticationcanceled" in lower or "canceled" in lower or "cancelled" in lower:
        return "Pairing was canceled."
    if "authenticationrejected" in lower:
        return "The device rejected the pairing request."
    if "authenticationtimeout" in lower:
        return "Pairing timed out before confirmation."
    if "alreadyexists" in lower:
        return "This device is already paired."
    if "inprogress" in lower:
        return "Another Bluetooth action is already in progress."
    if "notready" in lower:
        return "Bluetooth adapter is turned off."
    if "page timeout" in lower or "br-connection-page-timeout" in lower:
        return "Device did not respond. Make sure it is powered on and nearby."
    if "le-connection-abort" in lower or "connection-abort" in lower:
        return "Connection timed out. Make sure the device is awake and in range."
    if "profile-unavailable" in lower or "br-connection-profile-unavailable" in lower:
        return "No supported Bluetooth profile is available on this device."
    if "failed to connect" in lower or "org.bluez.error.failed" in lower:
        if action == "connect":
            return "Could not connect. Make sure the device is on and in range."
        if action == "pair":
            return "Could not pair. Make sure the device is in pairing mode."
        return "Bluetooth action failed. Check that the device is awake and nearby."
    if "notavailable" in lower or "doesnotexist" in lower:
        return "Device is no longer available."
    cleaned = re.sub(r"^GDBus\.Error:[^:]+:\s*", "", text).strip()
    return cleaned or "Bluetooth action failed."


def _unpack_props(raw_props: Any) -> dict[str, Any]:
    if isinstance(raw_props, GLib.Variant):
        raw_props = raw_props.unpack()
    if not isinstance(raw_props, dict):
        return {}
    result: dict[str, Any] = {}
    for key, value in raw_props.items():
        if isinstance(value, GLib.Variant):
            result[key] = value.unpack()
        else:
            result[key] = value
    return result


def build_snapshot(
    managed_objects: dict[str, dict[str, dict[str, Any]]],
    *,
    show_unnamed: bool = False,
    preferred_adapter: str | None = None,
) -> PanelSnapshot:
    """Build a sorted, filtered PanelSnapshot from BlueZ GetManagedObjects data."""
    adapters: list[AdapterState] = []
    for path, ifaces in sorted(managed_objects.items()):
        if ADAPTER_IFACE not in ifaces:
            continue
        props = _unpack_props(ifaces[ADAPTER_IFACE])
        adapters.append(
            AdapterState(
                path=path,
                address=str(props.get("Address", "")),
                alias=str(props.get("Alias") or props.get("Name") or path.rsplit("/", 1)[-1]),
                powered=bool(props.get("Powered", False)),
                discovering=bool(props.get("Discovering", False)),
                pairable=bool(props.get("Pairable", False)),
            )
        )

    adapter: AdapterState | None = None
    if preferred_adapter:
        adapter = next((a for a in adapters if a.path == preferred_adapter or a.alias == preferred_adapter), None)
    if adapter is None and adapters:
        adapter = next((a for a in adapters if a.powered), adapters[0])

    if adapter is None:
        return PanelSnapshot(None, (), (), (), 0)

    connected: list[BluetoothDevice] = []
    paired: list[BluetoothDevice] = []
    nearby_named: list[BluetoothDevice] = []
    nearby_unnamed: list[BluetoothDevice] = []

    for path, ifaces in managed_objects.items():
        if DEVICE_IFACE not in ifaces:
            continue
        props = _unpack_props(ifaces[DEVICE_IFACE])
        dev_adapter = str(props.get("Adapter", ""))
        if dev_adapter and dev_adapter != adapter.path:
            continue

        battery_val: int | None = None
        if BATTERY_IFACE in ifaces:
            bat_props = _unpack_props(ifaces[BATTERY_IFACE])
            if "Percentage" in bat_props and bat_props["Percentage"] is not None:
                battery_val = int(bat_props["Percentage"])

        rssi_raw = props.get("RSSI")
        rssi_val = int(rssi_raw) if rssi_raw is not None else None

        device = BluetoothDevice(
            path=path,
            adapter_path=dev_adapter or adapter.path,
            address=str(props.get("Address", "")),
            name=str(props.get("Name", "")),
            alias=str(props.get("Alias", "")),
            icon=str(props.get("Icon", "")),
            paired=bool(props.get("Paired", False)),
            bonded=bool(props.get("Bonded", False)),
            trusted=bool(props.get("Trusted", False)),
            connected=bool(props.get("Connected", False)),
            blocked=bool(props.get("Blocked", False)),
            rssi=rssi_val,
            battery=battery_val,
        )

        if device.connected:
            connected.append(device)
        elif device.paired or device.bonded:
            paired.append(device)
        elif not device.blocked:
            if device.is_named:
                nearby_named.append(device)
            else:
                nearby_unnamed.append(device)

    connected.sort(key=lambda d: d.display_name.lower())
    paired.sort(key=lambda d: d.display_name.lower())
    nearby_named.sort(key=lambda d: (-(d.rssi if d.rssi is not None else -999), d.display_name.lower()))
    nearby_unnamed.sort(key=lambda d: (-(d.rssi if d.rssi is not None else -999), d.address.lower()))

    nearby = nearby_named + (nearby_unnamed if show_unnamed else [])

    return PanelSnapshot(
        adapter=adapter,
        connected=tuple(connected),
        paired=tuple(paired),
        nearby=tuple(nearby),
        unnamed_nearby_count=len(nearby_unnamed),
    )


class BlueZClient:
    """Event-driven System D-Bus BlueZ controller with built-in org.bluez.Agent1."""

    def __init__(
        self,
        on_change: Callable[[], None] | None = None,
        on_agent_prompt: Callable[[AgentPrompt | None], None] | None = None,
    ) -> None:
        self.on_change = on_change
        self.on_agent_prompt = on_agent_prompt
        self.bus: Gio.DBusConnection | None = None
        self.objects: dict[str, dict[str, dict[str, Any]]] = {}
        self._signal_subs: list[int] = []
        self._agent_reg_id: int = 0
        self._agent_registered: bool = False
        self._discovering_by_us: bool = False
        self._pairing_path: str | None = None
        self._pending_invocation: Gio.DBusMethodInvocation | None = None
        self._pending_prompt_kind: str | None = None
        self._notify_scheduled: bool = False

    def connect_sync(self) -> None:
        if self.bus is not None:
            return
        try:
            self.bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        except GLib.Error as error:
            raise BluetoothError("Could not connect to the system D-Bus.") from error
        self._subscribe_signals()
        self.reload_objects_sync()

    def _subscribe_signals(self) -> None:
        if self.bus is None:
            return
        self._signal_subs.append(
            self.bus.signal_subscribe(
                BLUEZ_BUS_NAME,
                OBJECT_MANAGER_IFACE,
                "InterfacesAdded",
                None,
                None,
                Gio.DBusSignalFlags.NONE,
                self._on_interfaces_added,
            )
        )
        self._signal_subs.append(
            self.bus.signal_subscribe(
                BLUEZ_BUS_NAME,
                OBJECT_MANAGER_IFACE,
                "InterfacesRemoved",
                None,
                None,
                Gio.DBusSignalFlags.NONE,
                self._on_interfaces_removed,
            )
        )
        self._signal_subs.append(
            self.bus.signal_subscribe(
                BLUEZ_BUS_NAME,
                PROPERTIES_IFACE,
                "PropertiesChanged",
                None,
                None,
                Gio.DBusSignalFlags.NONE,
                self._on_properties_changed,
            )
        )

    def reload_objects_sync(self) -> None:
        if self.bus is None:
            raise BluetoothError("Bluetooth service is not connected.")
        try:
            result = self.bus.call_sync(
                BLUEZ_BUS_NAME,
                "/",
                OBJECT_MANAGER_IFACE,
                "GetManagedObjects",
                None,
                GLib.VariantType("(a{oa{sa{sv}}})"),
                Gio.DBusCallFlags.NONE,
                3000,
                None,
            )
        except GLib.Error as error:
            raise BluetoothError("The Bluetooth service (bluetoothd) is unavailable.") from error
        raw_objects = result.unpack()[0]
        self.objects = {
            path: {iface: _unpack_props(props) for iface, props in ifaces.items()}
            for path, ifaces in raw_objects.items()
        }

    def snapshot(self, *, show_unnamed: bool = False) -> PanelSnapshot:
        return build_snapshot(self.objects, show_unnamed=show_unnamed)

    def device_name(self, device_path: str) -> str:
        ifaces = self.objects.get(device_path, {})
        props = ifaces.get(DEVICE_IFACE, {})
        return str(props.get("Alias") or props.get("Name") or props.get("Address") or "Bluetooth device")

    def _schedule_notify(self) -> None:
        if self.on_change is None or self._notify_scheduled:
            return
        self._notify_scheduled = True

        def fire() -> bool:
            self._notify_scheduled = False
            if self.on_change is not None:
                self.on_change()
            return GLib.SOURCE_REMOVE

        GLib.idle_add(fire)

    def _on_interfaces_added(self, _conn, _sender, _path, _iface, _signal, params) -> None:
        obj_path, ifaces = params.unpack()
        target = self.objects.setdefault(obj_path, {})
        for iface_name, props in ifaces.items():
            target[iface_name] = _unpack_props(props)
        self._schedule_notify()

    def _on_interfaces_removed(self, _conn, _sender, _path, _iface, _signal, params) -> None:
        obj_path, iface_names = params.unpack()
        target = self.objects.get(obj_path)
        if target is not None:
            for iface_name in iface_names:
                target.pop(iface_name, None)
            if not target:
                self.objects.pop(obj_path, None)
        self._schedule_notify()

    def _on_properties_changed(self, _conn, _sender, obj_path, _iface, _signal, params) -> None:
        iface_name, changed, invalidated = params.unpack()
        if iface_name not in (ADAPTER_IFACE, DEVICE_IFACE, BATTERY_IFACE):
            return
        target = self.objects.setdefault(obj_path, {}).setdefault(iface_name, {})
        for key, value in _unpack_props(changed).items():
            target[key] = value
        for key in invalidated:
            target.pop(key, None)
        self._schedule_notify()

    # ---- Adapter & Device Operations (non-blocking async D-Bus) ----

    def set_powered(self, adapter_path: str, powered: bool, callback: Callable[[str | None], None]) -> None:
        if self.bus is None:
            callback("Bluetooth service is unavailable.")
            return
        if not powered:
            self.stop_discovery()
        self._set_property_async(
            adapter_path,
            ADAPTER_IFACE,
            "Powered",
            GLib.Variant("b", powered),
            callback,
            action="power",
        )

    def start_discovery(self, adapter_path: str, callback: Callable[[str | None], None] | None = None) -> None:
        if self.bus is None:
            if callback:
                callback("Bluetooth service is unavailable.")
            return
        if self._discovering_by_us:
            if callback:
                callback(None)
            return

        def done(conn, result) -> None:
            try:
                conn.call_finish(result)
                self._discovering_by_us = True
                if callback:
                    callback(None)
            except GLib.Error as error:
                if "InProgress" in str(error):
                    self._discovering_by_us = True
                    if callback:
                        callback(None)
                elif callback:
                    callback(format_bluez_error(error, action="scan"))

        self.bus.call(
            BLUEZ_BUS_NAME,
            adapter_path,
            ADAPTER_IFACE,
            "StartDiscovery",
            None,
            None,
            Gio.DBusCallFlags.NONE,
            5000,
            None,
            done,
        )

    def stop_discovery(self, adapter_path: str | None = None) -> None:
        if self.bus is None or not self._discovering_by_us:
            return
        self._discovering_by_us = False
        target = adapter_path
        if target is None:
            snap = self.snapshot()
            target = snap.adapter.path if snap.adapter else None
        if not target:
            return
        self.bus.call(
            BLUEZ_BUS_NAME,
            target,
            ADAPTER_IFACE,
            "StopDiscovery",
            None,
            None,
            Gio.DBusCallFlags.NONE,
            2000,
            None,
            lambda conn, res: _finish_quietly(conn, res),
        )

    @property
    def is_scanning(self) -> bool:
        return self._discovering_by_us

    def connect_device(self, device_path: str, callback: Callable[[str | None], None]) -> None:
        if self.bus is None:
            callback("Bluetooth service is unavailable.")
            return

        def done(conn, result) -> None:
            try:
                conn.call_finish(result)
                callback(None)
            except GLib.Error as error:
                callback(format_bluez_error(error, action="connect"))

        self.bus.call(
            BLUEZ_BUS_NAME,
            device_path,
            DEVICE_IFACE,
            "Connect",
            None,
            None,
            Gio.DBusCallFlags.NONE,
            25000,
            None,
            done,
        )

    def disconnect_device(self, device_path: str, callback: Callable[[str | None], None]) -> None:
        if self.bus is None:
            callback("Bluetooth service is unavailable.")
            return

        def done(conn, result) -> None:
            try:
                conn.call_finish(result)
                callback(None)
            except GLib.Error as error:
                callback(format_bluez_error(error, action="disconnect"))

        self.bus.call(
            BLUEZ_BUS_NAME,
            device_path,
            DEVICE_IFACE,
            "Disconnect",
            None,
            None,
            Gio.DBusCallFlags.NONE,
            10000,
            None,
            done,
        )

    def remove_device(self, adapter_path: str, device_path: str, callback: Callable[[str | None], None]) -> None:
        if self.bus is None:
            callback("Bluetooth service is unavailable.")
            return

        def done(conn, result) -> None:
            try:
                conn.call_finish(result)
                callback(None)
            except GLib.Error as error:
                callback(format_bluez_error(error, action="remove"))

        self.bus.call(
            BLUEZ_BUS_NAME,
            adapter_path,
            ADAPTER_IFACE,
            "RemoveDevice",
            GLib.Variant("(o)", (device_path,)),
            None,
            Gio.DBusCallFlags.NONE,
            10000,
            None,
            done,
        )

    def pair_device(self, device_path: str, callback: Callable[[str | None], None]) -> None:
        """Register Agent1, pair, trust, and connect a discovered device."""
        if self.bus is None:
            callback("Bluetooth service is unavailable.")
            return
        if self._pairing_path is not None:
            callback("Another pairing request is already in progress.")
            return

        self._pairing_path = device_path
        try:
            self.register_agent()
        except BluetoothError as error:
            self._pairing_path = None
            callback(str(error))
            return

        def finish_pair(err: str | None) -> None:
            self._pairing_path = None
            self._clear_pending_prompt()
            self.unregister_agent()
            callback(err)

        def on_connect_done(conn_err: str | None) -> None:
            # If the device connected automatically during Pair(), treat success cleanly.
            dev_props = self.objects.get(device_path, {}).get(DEVICE_IFACE, {})
            if conn_err and dev_props.get("Connected"):
                finish_pair(None)
            else:
                finish_pair(conn_err)

        def on_trust_done(_trust_err: str | None) -> None:
            dev_props = self.objects.get(device_path, {}).get(DEVICE_IFACE, {})
            if dev_props.get("Connected"):
                finish_pair(None)
            else:
                self.connect_device(device_path, on_connect_done)

        def on_pair_done(conn, result) -> None:
            try:
                conn.call_finish(result)
            except GLib.Error as error:
                if "AlreadyExists" not in str(error):
                    finish_pair(format_bluez_error(error, action="pair"))
                    return
            self._set_property_async(
                device_path,
                DEVICE_IFACE,
                "Trusted",
                GLib.Variant("b", True),
                on_trust_done,
                action="trust",
            )

        self.bus.call(
            BLUEZ_BUS_NAME,
            device_path,
            DEVICE_IFACE,
            "Pair",
            None,
            None,
            Gio.DBusCallFlags.NONE,
            45000,
            None,
            on_pair_done,
        )

    def cancel_active_pairing(self) -> None:
        """Cancel any in-flight pairing or pending agent prompt."""
        if self._pending_invocation is not None:
            inv = self._pending_invocation
            self._pending_invocation = None
            self._pending_prompt_kind = None
            inv.return_dbus_error("org.bluez.Error.Canceled", "Pairing canceled")
        if self.on_agent_prompt is not None:
            self.on_agent_prompt(None)
        if self.bus is not None and self._pairing_path is not None:
            self.bus.call(
                BLUEZ_BUS_NAME,
                self._pairing_path,
                DEVICE_IFACE,
                "CancelPairing",
                None,
                None,
                Gio.DBusCallFlags.NONE,
                3000,
                None,
                lambda conn, res: _finish_quietly(conn, res),
            )

    def _set_property_async(
        self,
        obj_path: str,
        iface_name: str,
        prop_name: str,
        value: GLib.Variant,
        callback: Callable[[str | None], None],
        *,
        action: str = "",
    ) -> None:
        if self.bus is None:
            callback("Bluetooth service is unavailable.")
            return

        def done(conn, result) -> None:
            try:
                conn.call_finish(result)
                callback(None)
            except GLib.Error as error:
                callback(format_bluez_error(error, action=action))

        self.bus.call(
            BLUEZ_BUS_NAME,
            obj_path,
            PROPERTIES_IFACE,
            "Set",
            GLib.Variant("(ssv)", (iface_name, prop_name, value)),
            None,
            Gio.DBusCallFlags.NONE,
            5000,
            None,
            done,
        )

    # ---- BlueZ Agent1 Implementation ----

    def register_agent(self) -> None:
        if self.bus is None:
            raise BluetoothError("Bluetooth service is unavailable.")
        if self._agent_registered:
            return
        if not self._agent_reg_id:
            node_info = Gio.DBusNodeInfo.new_for_xml(AGENT_INTROSPECTION_XML)
            self._agent_reg_id = self.bus.register_object(
                AGENT_PATH,
                node_info.interfaces[0],
                self._on_agent_method_call,
                None,
                None,
            )
        try:
            self.bus.call_sync(
                BLUEZ_BUS_NAME,
                "/org/bluez",
                AGENT_MANAGER_IFACE,
                "RegisterAgent",
                GLib.Variant("(os)", (AGENT_PATH, "KeyboardDisplay")),
                None,
                Gio.DBusCallFlags.NONE,
                3000,
                None,
            )
            self.bus.call_sync(
                BLUEZ_BUS_NAME,
                "/org/bluez",
                AGENT_MANAGER_IFACE,
                "RequestDefaultAgent",
                GLib.Variant("(o)", (AGENT_PATH,)),
                None,
                Gio.DBusCallFlags.NONE,
                3000,
                None,
            )
            self._agent_registered = True
        except GLib.Error as error:
            if "AlreadyExists" in str(error):
                self._agent_registered = True
            else:
                raise BluetoothError("Could not register Bluetooth pairing agent.") from error

    def unregister_agent(self) -> None:
        self._clear_pending_prompt()
        if self.bus is None:
            return
        if self._agent_registered:
            self._agent_registered = False
            try:
                self.bus.call_sync(
                    BLUEZ_BUS_NAME,
                    "/org/bluez",
                    AGENT_MANAGER_IFACE,
                    "UnregisterAgent",
                    GLib.Variant("(o)", (AGENT_PATH,)),
                    None,
                    Gio.DBusCallFlags.NONE,
                    2000,
                    None,
                )
            except GLib.Error:
                pass
        if self._agent_reg_id:
            self.bus.unregister_object(self._agent_reg_id)
            self._agent_reg_id = 0

    def _clear_pending_prompt(self) -> None:
        self._pending_invocation = None
        self._pending_prompt_kind = None
        if self.on_agent_prompt is not None:
            self.on_agent_prompt(None)

    def _on_agent_method_call(
        self,
        _connection: Gio.DBusConnection,
        _sender: str,
        _object_path: str,
        _interface_name: str,
        method_name: str,
        parameters: GLib.Variant,
        invocation: Gio.DBusMethodInvocation,
    ) -> None:
        if method_name == "Release":
            self._agent_registered = False
            self._clear_pending_prompt()
            invocation.return_value(None)
            return

        if method_name == "Cancel":
            self._clear_pending_prompt()
            invocation.return_value(None)
            return

        args = parameters.unpack()
        device_path = str(args[0]) if args else ""
        dev_name = self.device_name(device_path)
        is_our_pair = self._pairing_path == device_path

        if method_name == "AuthorizeService":
            if is_our_pair:
                invocation.return_value(None)
            else:
                self._prompt_user("authorize", device_path, dev_name, "", invocation)
            return

        if method_name == "RequestAuthorization":
            if is_our_pair:
                invocation.return_value(None)
            else:
                self._prompt_user("authorize", device_path, dev_name, "", invocation)
            return

        if method_name == "RequestConfirmation":
            passkey = int(args[1])
            # Passkey 0 is BlueZ's Just Works confirmation hint for peripherals
            # like gamepads and headphones that have no screen or keypad.
            if is_our_pair and passkey == 0:
                invocation.return_value(None)
                return
            self._prompt_user("confirm", device_path, dev_name, f"{passkey:06d}", invocation)
            return

        if method_name == "DisplayPasskey":
            passkey = int(args[1])
            invocation.return_value(None)
            if self.on_agent_prompt is not None:
                self.on_agent_prompt(
                    AgentPrompt(
                        kind="display_passkey",
                        device_path=device_path,
                        device_name=dev_name,
                        code=f"{passkey:06d}",
                    )
                )
            return

        if method_name == "DisplayPinCode":
            pincode = str(args[1])
            invocation.return_value(None)
            if self.on_agent_prompt is not None:
                self.on_agent_prompt(
                    AgentPrompt(
                        kind="display_pin",
                        device_path=device_path,
                        device_name=dev_name,
                        code=pincode,
                    )
                )
            return

        if method_name == "RequestPinCode":
            self._prompt_user("pin", device_path, dev_name, "", invocation)
            return

        if method_name == "RequestPasskey":
            self._prompt_user("passkey", device_path, dev_name, "", invocation)
            return

        invocation.return_dbus_error("org.bluez.Error.Rejected", f"Unsupported method {method_name}")

    def _prompt_user(
        self,
        kind: str,
        device_path: str,
        device_name: str,
        code: str,
        invocation: Gio.DBusMethodInvocation,
    ) -> None:
        if self.on_agent_prompt is None:
            invocation.return_dbus_error("org.bluez.Error.Rejected", "No UI available")
            return

        self._pending_invocation = invocation
        self._pending_prompt_kind = kind

        def respond(accepted: bool, value: str | None = None) -> None:
            if self._pending_invocation is not invocation:
                return
            self._pending_invocation = None
            self._pending_prompt_kind = None
            if self.on_agent_prompt is not None:
                self.on_agent_prompt(None)
            if not accepted:
                invocation.return_dbus_error("org.bluez.Error.Rejected", "Rejected by user")
                return
            if kind == "pin":
                invocation.return_value(GLib.Variant("(s)", (value or "",)))
            elif kind == "passkey":
                try:
                    num = int((value or "").strip())
                except ValueError:
                    invocation.return_dbus_error("org.bluez.Error.Rejected", "Invalid passkey")
                    return
                invocation.return_value(GLib.Variant("(u)", (num,)))
            else:
                invocation.return_value(None)

        self.on_agent_prompt(
            AgentPrompt(
                kind=kind,
                device_path=device_path,
                device_name=device_name,
                code=code,
                respond=respond,
            )
        )

    def shutdown(self) -> None:
        self.cancel_active_pairing()
        self.stop_discovery()
        self.unregister_agent()
        if self.bus is not None:
            for sub_id in self._signal_subs:
                self.bus.signal_unsubscribe(sub_id)
            self._signal_subs.clear()


def _finish_quietly(conn: Gio.DBusConnection, result: Gio.AsyncResult) -> None:
    try:
        conn.call_finish(result)
    except GLib.Error:
        pass
