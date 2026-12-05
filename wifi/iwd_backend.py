"""Pure Gio/D-Bus iwd backend and passphrase agent for waybar-wifi-panel."""

from __future__ import annotations

import fcntl
import json
import re
import shutil
import socket
import struct
import subprocess
from dataclasses import dataclass
from typing import Any, Callable

import gi

gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

IWD_BUS_NAME = "net.connman.iwd"
OBJECT_MANAGER_IFACE = "org.freedesktop.DBus.ObjectManager"
PROPERTIES_IFACE = "org.freedesktop.DBus.Properties"
ADAPTER_IFACE = "net.connman.iwd.Adapter"
DEVICE_IFACE = "net.connman.iwd.Device"
STATION_IFACE = "net.connman.iwd.Station"
DIAGNOSTIC_IFACE = "net.connman.iwd.StationDiagnostic"
NETWORK_IFACE = "net.connman.iwd.Network"
KNOWN_NETWORK_IFACE = "net.connman.iwd.KnownNetwork"
AGENT_MANAGER_IFACE = "net.connman.iwd.AgentManager"
AGENT_IFACE = "net.connman.iwd.Agent"
AGENT_PATH = "/org/waybar/WifiPanel/agent"
QR_HELPER_PATH = "/usr/local/libexec/waybar-iwd-qr-payload"

AGENT_INTROSPECTION_XML = """
<node>
  <interface name="net.connman.iwd.Agent">
    <method name="Release"/>
    <method name="RequestPassphrase">
      <arg name="network" type="o" direction="in"/>
      <arg name="passphrase" type="s" direction="out"/>
    </method>
    <method name="RequestPrivateKeyPassphrase">
      <arg name="network" type="o" direction="in"/>
      <arg name="passphrase" type="s" direction="out"/>
    </method>
    <method name="RequestUserNameAndPassword">
      <arg name="network" type="o" direction="in"/>
      <arg name="username" type="s" direction="out"/>
      <arg name="password" type="s" direction="out"/>
    </method>
    <method name="RequestUserPassword">
      <arg name="network" type="o" direction="in"/>
      <arg name="username" type="s" direction="in"/>
      <arg name="password" type="s" direction="out"/>
    </method>
    <method name="Cancel">
      <arg name="reason" type="s" direction="in"/>
    </method>
  </interface>
</node>
"""


class WifiError(RuntimeError):
    """Human-readable iwd error."""


@dataclass(frozen=True)
class WifiDeviceState:
    path: str
    adapter_path: str
    name: str
    address: str
    powered: bool
    state: str
    scanning: bool
    connected_network_path: str | None
    ip_address: str = ""
    frequency_mhz: int | None = None
    security_label: str = ""
    rx_mode: str = ""


@dataclass(frozen=True)
class WifiNetwork:
    path: str
    name: str
    net_type: str  # "psk", "open", "8021x"
    connected: bool
    known_path: str | None
    signal_dbm: int | None  # e.g. -45
    hidden: bool = False

    @property
    def is_saved(self) -> bool:
        return self.known_path is not None

    @property
    def is_secured(self) -> bool:
        return self.net_type != "open"

    @property
    def signal_percent(self) -> int | None:
        if self.signal_dbm is None:
            return None
        return dbm_to_percent(self.signal_dbm)

    @property
    def signal_glyph(self) -> str:
        return signal_to_glyph(self.signal_dbm, secured=self.is_secured)


@dataclass(frozen=True)
class SavedOnlyNetwork:
    path: str
    name: str
    net_type: str
    hidden: bool
    last_connected: str


@dataclass(frozen=True)
class WifiSnapshot:
    device: WifiDeviceState | None
    connected: WifiNetwork | None
    available: tuple[WifiNetwork, ...]
    saved_out_of_range: tuple[SavedOnlyNetwork, ...]


@dataclass(frozen=True)
class PassphrasePrompt:
    kind: str  # "passphrase", "user_pass"
    network_path: str
    network_name: str
    respond: Callable[[bool, str, str], None]


def dbm_to_percent(dbm: int) -> int:
    """Convert Wi-Fi RSSI in dBm to a 0-100 quality percentage."""
    if dbm >= -50:
        return 100
    if dbm <= -100:
        return 0
    return max(0, min(100, 2 * (dbm + 100)))


def signal_to_glyph(dbm: int | None, *, secured: bool = False) -> str:
    """Return a Nerd Font Wi-Fi strength glyph."""
    if dbm is None:
        return "󰤫" if secured else "󰤯"
    if dbm >= -55:
        return "󰤪" if secured else "󰤨"
    if dbm >= -67:
        return "󰤧" if secured else "󰤥"
    if dbm >= -78:
        return "󰤤" if secured else "󰤢"
    return "󰤡" if secured else "󰤟"


def format_frequency_band(freq_mhz: int | None) -> str:
    """Convert Wi-Fi frequency in MHz to human band label."""
    if freq_mhz is None:
        return ""
    if 2400 <= freq_mhz < 2500:
        return "2.4 GHz"
    if 5000 <= freq_mhz < 5925:
        return "5 GHz"
    if 5925 <= freq_mhz < 7200:
        return "6 GHz"
    return f"{freq_mhz} MHz"


def format_wifi_generation(mode: str) -> str:
    """Convert iwd RxMode/TxMode strings to concise Wi-Fi labels."""
    low = mode.lower()
    if "be" in low:
        return "Wi-Fi 7"
    if "ax" in low:
        return "Wi-Fi 6"
    if "ac" in low:
        return "Wi-Fi 5"
    return ""


def format_security_type(net_type: str, diag_security: str = "") -> str:
    if diag_security:
        return diag_security
    if net_type == "open":
        return "Open"
    if net_type == "8021x":
        return "WPA-Enterprise"
    return "WPA-Personal"


def format_iwd_error(error: Exception | str, action: str = "") -> str:
    """Translate raw iwd D-Bus errors into concise user messages."""
    text = str(error)
    lower = text.lower()
    if "aborted" in lower or "canceled" in lower or "cancelled" in lower:
        return "Connection was canceled."
    if "invalidformat" in lower or "passphrase" in lower:
        return "Invalid Wi-Fi password. WPA passphrases must be 8–63 characters."
    if "inprogress" in lower:
        return "Another Wi-Fi action is already in progress."
    if "busy" in lower:
        return "Wi-Fi adapter is busy. Try again in a moment."
    if "notfound" in lower:
        return "Network is no longer in range."
    if "notconfigured" in lower:
        return "This network requires additional security configuration."
    if "notconnected" in lower:
        return "Wi-Fi is already disconnected."
    if "failed" in lower:
        if action == "connect":
            return "Could not connect. Check the password and signal strength."
        if action == "scan":
            return "Could not start Wi-Fi scan right now."
        return "Wi-Fi action failed."
    cleaned = re.sub(r"^GDBus\.Error:[^:]+:\s*", "", text).strip()
    return cleaned or "Wi-Fi action failed."


def get_interface_ipv4(ifname: str) -> str:
    """Read the interface's IPv4 address via SIOCGIFADDR without spawning a subprocess."""
    if not ifname:
        return ""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        packed = struct.pack("256s", ifname.encode("utf-8")[:15])
        res = fcntl.ioctl(sock.fileno(), 0x8915, packed)  # SIOCGIFADDR
        return socket.inet_ntoa(res[20:24])
    except OSError:
        return ""
    finally:
        sock.close()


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
    ordered_networks: list[tuple[str, int]],
    *,
    diagnostics: dict[str, Any] | None = None,
    ip_address: str = "",
) -> WifiSnapshot:
    """Build a sorted WifiSnapshot from iwd GetManagedObjects and GetOrderedNetworks data."""
    station_entries: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
    for path, ifaces in sorted(managed_objects.items()):
        if DEVICE_IFACE in ifaces and STATION_IFACE in ifaces:
            station_entries.append(
                (path, _unpack_props(ifaces[DEVICE_IFACE]), _unpack_props(ifaces[STATION_IFACE]))
            )

    if not station_entries:
        # Check if there is a powered-off device without Station interface yet
        for path, ifaces in sorted(managed_objects.items()):
            if DEVICE_IFACE in ifaces:
                dev_props = _unpack_props(ifaces[DEVICE_IFACE])
                device = WifiDeviceState(
                    path=path,
                    adapter_path=str(dev_props.get("Adapter", "")),
                    name=str(dev_props.get("Name", "wlan0")),
                    address=str(dev_props.get("Address", "")),
                    powered=bool(dev_props.get("Powered", False)),
                    state="off",
                    scanning=False,
                    connected_network_path=None,
                )
                return WifiSnapshot(device=device, connected=None, available=(), saved_out_of_range=())
        return WifiSnapshot(device=None, connected=None, available=(), saved_out_of_range=())

    dev_path, dev_props, st_props = station_entries[0]
    diag = diagnostics or {}
    freq_raw = diag.get("Frequency")
    freq_mhz = int(freq_raw) if freq_raw is not None else None
    conn_net_path = st_props.get("ConnectedNetwork")
    conn_net_path = str(conn_net_path) if conn_net_path else None

    device = WifiDeviceState(
        path=dev_path,
        adapter_path=str(dev_props.get("Adapter", "")),
        name=str(dev_props.get("Name", "wlan0")),
        address=str(dev_props.get("Address", "")),
        powered=bool(dev_props.get("Powered", False)),
        state=str(st_props.get("State", "disconnected")),
        scanning=bool(st_props.get("Scanning", False)),
        connected_network_path=conn_net_path,
        ip_address=ip_address,
        frequency_mhz=freq_mhz,
        security_label=str(diag.get("Security", "")),
        rx_mode=str(diag.get("RxMode", "")),
    )

    known_map: dict[str, dict[str, Any]] = {}
    for path, ifaces in managed_objects.items():
        if KNOWN_NETWORK_IFACE in ifaces:
            known_map[path] = _unpack_props(ifaces[KNOWN_NETWORK_IFACE])

    signal_by_path: dict[str, int] = {}
    rank_by_path: dict[str, int] = {}
    for idx, (net_path, sig_hundredths) in enumerate(ordered_networks):
        signal_by_path[net_path] = round(int(sig_hundredths) / 100)
        rank_by_path[net_path] = idx

    connected_net: WifiNetwork | None = None
    available: list[WifiNetwork] = []
    seen_known_paths: set[str] = set()

    for path, ifaces in managed_objects.items():
        if NETWORK_IFACE not in ifaces:
            continue
        props = _unpack_props(ifaces[NETWORK_IFACE])
        if str(props.get("Device", "")) not in ("", dev_path):
            continue
        known_path_raw = props.get("KnownNetwork")
        known_path = str(known_path_raw) if known_path_raw else None
        if known_path:
            seen_known_paths.add(known_path)
        hidden = bool(known_map.get(known_path, {}).get("Hidden", False)) if known_path else False
        sig_dbm = signal_by_path.get(path)
        if sig_dbm is None and path == conn_net_path and diag.get("RSSI") is not None:
            sig_dbm = int(diag["RSSI"])

        net = WifiNetwork(
            path=path,
            name=str(props.get("Name", "")),
            net_type=str(props.get("Type", "psk")),
            connected=bool(props.get("Connected", False)) or path == conn_net_path,
            known_path=known_path,
            signal_dbm=sig_dbm,
            hidden=hidden,
        )
        if net.connected:
            connected_net = net
        else:
            available.append(net)

    # Sort available: saved networks first (by signal), then other networks (by signal)
    available.sort(
        key=lambda n: (
            0 if n.is_saved else 1,
            rank_by_path.get(n.path, 9999),
            -(n.signal_dbm if n.signal_dbm is not None else -999),
            n.name.lower(),
        )
    )

    saved_out: list[SavedOnlyNetwork] = []
    for kpath, kprops in known_map.items():
        if kpath in seen_known_paths:
            continue
        saved_out.append(
            SavedOnlyNetwork(
                path=kpath,
                name=str(kprops.get("Name", "")),
                net_type=str(kprops.get("Type", "psk")),
                hidden=bool(kprops.get("Hidden", False)),
                last_connected=str(kprops.get("LastConnectedTime", "")),
            )
        )
    saved_out.sort(key=lambda s: (s.last_connected or "", s.name.lower()), reverse=True)

    return WifiSnapshot(
        device=device,
        connected=connected_net,
        available=tuple(available),
        saved_out_of_range=tuple(saved_out),
    )


def fetch_qr_credential_via_pkexec(ssid: str, net_type: str) -> tuple[dict[str, object] | None, str | None, bool]:
    """Run the root-owned Polkit helper to read a saved iwd credential.

    Returns (data, error_message, was_canceled).
    """
    if net_type == "open":
        return (
            {"ssid": ssid, "security": "open", "secret": "", "hidden": False, "is_hex_psk": False},
            None,
            False,
        )
    pkexec = shutil.which("pkexec") or "/usr/bin/pkexec"
    try:
        result = subprocess.run(
            [pkexec, QR_HELPER_PATH, "--ssid", ssid, "--type", net_type],
            capture_output=True,
            text=True,
            timeout=90,
        )
    except FileNotFoundError:
        return (None, "The Polkit Wi-Fi QR helper is not installed.", False)
    except subprocess.TimeoutExpired:
        return (None, "Authentication timed out.", True)
    except OSError as error:
        return (None, f"Could not run authentication helper: {error.strerror}", False)

    if result.returncode in (126, 127):
        # 126 = user dismissed the polkit dialog; 127 = auth failed/not authorized
        return (None, None, True)
    if result.returncode != 0:
        msg = result.stderr.strip() or "Could not read saved Wi-Fi password."
        return (None, msg, False)
    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError:
        return (None, "Invalid response from Wi-Fi QR helper.", False)
    return (data, None, False)


class IwdClient:
    """Event-driven System D-Bus iwd controller with built-in net.connman.iwd.Agent."""

    def __init__(
        self,
        on_change: Callable[[], None] | None = None,
        on_passphrase_prompt: Callable[[PassphrasePrompt | None], None] | None = None,
    ) -> None:
        self.on_change = on_change
        self.on_passphrase_prompt = on_passphrase_prompt
        self.bus: Gio.DBusConnection | None = None
        self.objects: dict[str, dict[str, dict[str, Any]]] = {}
        self.ordered_networks: list[tuple[str, int]] = []
        self.diagnostics: dict[str, Any] = {}
        self._signal_subs: list[int] = []
        self._agent_reg_id: int = 0
        self._agent_registered: bool = False
        self._pending_invocation: Gio.DBusMethodInvocation | None = None
        self._notify_scheduled: bool = False

    def connect_sync(self) -> None:
        if self.bus is not None:
            return
        try:
            self.bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        except GLib.Error as error:
            raise WifiError("Could not connect to the system D-Bus.") from error
        self._subscribe_signals()
        self.reload_sync()

    def _subscribe_signals(self) -> None:
        if self.bus is None:
            return
        self._signal_subs.append(
            self.bus.signal_subscribe(
                IWD_BUS_NAME,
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
                IWD_BUS_NAME,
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
                IWD_BUS_NAME,
                PROPERTIES_IFACE,
                "PropertiesChanged",
                None,
                None,
                Gio.DBusSignalFlags.NONE,
                self._on_properties_changed,
            )
        )

    def reload_sync(self) -> None:
        if self.bus is None:
            raise WifiError("Wi-Fi service is not connected.")
        try:
            result = self.bus.call_sync(
                IWD_BUS_NAME,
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
            raise WifiError("The Wi-Fi service (iwd) is unavailable.") from error
        raw_objects = result.unpack()[0]
        self.objects = {
            path: {iface: _unpack_props(props) for iface, props in ifaces.items()}
            for path, ifaces in raw_objects.items()
        }
        self._refresh_station_extras_sync()

    def _station_path(self) -> str | None:
        for path, ifaces in sorted(self.objects.items()):
            if STATION_IFACE in ifaces:
                return path
        return None

    def _refresh_station_extras_sync(self) -> None:
        self.ordered_networks = []
        self.diagnostics = {}
        st_path = self._station_path()
        if self.bus is None or st_path is None:
            return
        try:
            res = self.bus.call_sync(
                IWD_BUS_NAME,
                st_path,
                STATION_IFACE,
                "GetOrderedNetworks",
                None,
                GLib.VariantType("(a(on))"),
                Gio.DBusCallFlags.NONE,
                2000,
                None,
            )
            self.ordered_networks = [(str(p), int(sig)) for p, sig in res.unpack()[0]]
        except GLib.Error:
            pass

        st_props = self.objects.get(st_path, {}).get(STATION_IFACE, {})
        if st_props.get("State") == "connected":
            try:
                res = self.bus.call_sync(
                    IWD_BUS_NAME,
                    st_path,
                    DIAGNOSTIC_IFACE,
                    "GetDiagnostics",
                    None,
                    GLib.VariantType("(a{sv})"),
                    Gio.DBusCallFlags.NONE,
                    2000,
                    None,
                )
                self.diagnostics = _unpack_props(res.unpack()[0])
            except GLib.Error:
                pass

    def _refresh_station_extras_async(self) -> None:
        st_path = self._station_path()
        if self.bus is None or st_path is None:
            self.ordered_networks = []
            self.diagnostics = {}
            self._schedule_notify()
            return

        def on_ordered(conn, result) -> None:
            try:
                res = conn.call_finish(result)
                self.ordered_networks = [(str(p), int(sig)) for p, sig in res.unpack()[0]]
            except GLib.Error:
                self.ordered_networks = []
            self._schedule_notify()

        self.bus.call(
            IWD_BUS_NAME,
            st_path,
            STATION_IFACE,
            "GetOrderedNetworks",
            None,
            GLib.VariantType("(a(on))"),
            Gio.DBusCallFlags.NONE,
            2000,
            None,
            on_ordered,
        )

        st_props = self.objects.get(st_path, {}).get(STATION_IFACE, {})
        if st_props.get("State") == "connected":
            def on_diag(conn, result) -> None:
                try:
                    res = conn.call_finish(result)
                    self.diagnostics = _unpack_props(res.unpack()[0])
                except GLib.Error:
                    self.diagnostics = {}
                self._schedule_notify()

            self.bus.call(
                IWD_BUS_NAME,
                st_path,
                DIAGNOSTIC_IFACE,
                "GetDiagnostics",
                None,
                GLib.VariantType("(a{sv})"),
                Gio.DBusCallFlags.NONE,
                2000,
                None,
                on_diag,
            )
        else:
            self.diagnostics = {}

    def snapshot(self) -> WifiSnapshot:
        st_path = self._station_path()
        ifname = ""
        if st_path is not None:
            ifname = str(self.objects.get(st_path, {}).get(DEVICE_IFACE, {}).get("Name", ""))
        ip_addr = get_interface_ipv4(ifname) if ifname else ""
        return build_snapshot(
            self.objects,
            self.ordered_networks,
            diagnostics=self.diagnostics,
            ip_address=ip_addr,
        )

    def network_name(self, network_path: str) -> str:
        props = self.objects.get(network_path, {}).get(NETWORK_IFACE, {})
        return str(props.get("Name") or "Wi-Fi network")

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
        if any(i in ifaces for i in (NETWORK_IFACE, STATION_IFACE, KNOWN_NETWORK_IFACE)):
            self._refresh_station_extras_async()
        else:
            self._schedule_notify()

    def _on_interfaces_removed(self, _conn, _sender, _path, _iface, _signal, params) -> None:
        obj_path, iface_names = params.unpack()
        target = self.objects.get(obj_path)
        if target is not None:
            for iface_name in iface_names:
                target.pop(iface_name, None)
            if not target:
                self.objects.pop(obj_path, None)
        if any(i in iface_names for i in (NETWORK_IFACE, STATION_IFACE, KNOWN_NETWORK_IFACE)):
            self._refresh_station_extras_async()
        else:
            self._schedule_notify()

    def _on_properties_changed(self, _conn, _sender, obj_path, _iface, _signal, params) -> None:
        iface_name, changed, invalidated = params.unpack()
        if iface_name not in (ADAPTER_IFACE, DEVICE_IFACE, STATION_IFACE, NETWORK_IFACE, KNOWN_NETWORK_IFACE):
            return
        target = self.objects.setdefault(obj_path, {}).setdefault(iface_name, {})
        changed_dict = _unpack_props(changed)
        for key, value in changed_dict.items():
            target[key] = value
        for key in invalidated:
            target.pop(key, None)
        if iface_name == STATION_IFACE and any(
            k in changed_dict for k in ("Scanning", "State", "ConnectedNetwork")
        ):
            self._refresh_station_extras_async()
        else:
            self._schedule_notify()

    # ---- Async iwd Operations ----

    def set_powered(self, device_path: str, powered: bool, callback: Callable[[str | None], None]) -> None:
        if self.bus is None:
            callback("Wi-Fi service is unavailable.")
            return

        def done(conn, result) -> None:
            try:
                conn.call_finish(result)
                callback(None)
            except GLib.Error as error:
                callback(format_iwd_error(error, action="power"))

        self.bus.call(
            IWD_BUS_NAME,
            device_path,
            PROPERTIES_IFACE,
            "Set",
            GLib.Variant("(ssv)", (DEVICE_IFACE, "Powered", GLib.Variant("b", powered))),
            None,
            Gio.DBusCallFlags.NONE,
            5000,
            None,
            done,
        )

    def scan(self, station_path: str, callback: Callable[[str | None], None]) -> None:
        if self.bus is None:
            callback("Wi-Fi service is unavailable.")
            return

        def done(conn, result) -> None:
            try:
                conn.call_finish(result)
                callback(None)
            except GLib.Error as error:
                if "InProgress" in str(error):
                    callback(None)
                else:
                    callback(format_iwd_error(error, action="scan"))

        self.bus.call(
            IWD_BUS_NAME,
            station_path,
            STATION_IFACE,
            "Scan",
            None,
            None,
            Gio.DBusCallFlags.NONE,
            5000,
            None,
            done,
        )

    def disconnect_station(self, station_path: str, callback: Callable[[str | None], None]) -> None:
        if self.bus is None:
            callback("Wi-Fi service is unavailable.")
            return

        def done(conn, result) -> None:
            try:
                conn.call_finish(result)
                callback(None)
            except GLib.Error as error:
                callback(format_iwd_error(error, action="disconnect"))

        self.bus.call(
            IWD_BUS_NAME,
            station_path,
            STATION_IFACE,
            "Disconnect",
            None,
            None,
            Gio.DBusCallFlags.NONE,
            10000,
            None,
            done,
        )

    def forget_known_network(self, known_path: str, callback: Callable[[str | None], None]) -> None:
        if self.bus is None:
            callback("Wi-Fi service is unavailable.")
            return

        def done(conn, result) -> None:
            try:
                conn.call_finish(result)
                callback(None)
            except GLib.Error as error:
                callback(format_iwd_error(error, action="forget"))

        self.bus.call(
            IWD_BUS_NAME,
            known_path,
            KNOWN_NETWORK_IFACE,
            "Forget",
            None,
            None,
            Gio.DBusCallFlags.NONE,
            8000,
            None,
            done,
        )

    def connect_network(self, network_path: str, callback: Callable[[str | None], None]) -> None:
        """Register iwd Agent and connect to a visible network."""
        if self.bus is None:
            callback("Wi-Fi service is unavailable.")
            return
        try:
            self.register_agent()
        except WifiError as error:
            callback(str(error))
            return

        def done(conn, result) -> None:
            self._clear_pending_prompt()
            self.unregister_agent()
            try:
                conn.call_finish(result)
                self._refresh_station_extras_async()
                callback(None)
            except GLib.Error as error:
                callback(format_iwd_error(error, action="connect"))

        self.bus.call(
            IWD_BUS_NAME,
            network_path,
            NETWORK_IFACE,
            "Connect",
            None,
            None,
            Gio.DBusCallFlags.NONE,
            45000,
            None,
            done,
        )

    def connect_hidden_network(
        self, station_path: str, ssid: str, callback: Callable[[str | None], None]
    ) -> None:
        """Register iwd Agent and connect to a hidden SSID."""
        if self.bus is None:
            callback("Wi-Fi service is unavailable.")
            return
        try:
            self.register_agent()
        except WifiError as error:
            callback(str(error))
            return

        def done(conn, result) -> None:
            self._clear_pending_prompt()
            self.unregister_agent()
            try:
                conn.call_finish(result)
                self._refresh_station_extras_async()
                callback(None)
            except GLib.Error as error:
                callback(format_iwd_error(error, action="connect"))

        self.bus.call(
            IWD_BUS_NAME,
            station_path,
            STATION_IFACE,
            "ConnectHiddenNetwork",
            GLib.Variant("(s)", (ssid,)),
            None,
            Gio.DBusCallFlags.NONE,
            45000,
            None,
            done,
        )

    # ---- net.connman.iwd.Agent Implementation ----

    def register_agent(self) -> None:
        if self.bus is None:
            raise WifiError("Wi-Fi service is unavailable.")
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
                IWD_BUS_NAME,
                "/net/connman/iwd",
                AGENT_MANAGER_IFACE,
                "RegisterAgent",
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
                raise WifiError("Could not register Wi-Fi passphrase agent.") from error

    def unregister_agent(self) -> None:
        self._clear_pending_prompt()
        if self.bus is None:
            return
        if self._agent_registered:
            self._agent_registered = False
            try:
                self.bus.call_sync(
                    IWD_BUS_NAME,
                    "/net/connman/iwd",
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

    def cancel_pending_prompt(self) -> None:
        if self._pending_invocation is not None:
            inv = self._pending_invocation
            self._pending_invocation = None
            inv.return_dbus_error("net.connman.iwd.Agent.Error.Canceled", "Canceled by user")
        if self.on_passphrase_prompt is not None:
            self.on_passphrase_prompt(None)

    def _clear_pending_prompt(self) -> None:
        self._pending_invocation = None
        if self.on_passphrase_prompt is not None:
            self.on_passphrase_prompt(None)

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
        net_path = str(args[0]) if args else ""
        net_name = self.network_name(net_path)

        if self.on_passphrase_prompt is None:
            invocation.return_dbus_error("net.connman.iwd.Agent.Error.Canceled", "No UI available")
            return

        if method_name in ("RequestPassphrase", "RequestPrivateKeyPassphrase", "RequestUserPassword"):
            self._pending_invocation = invocation

            def respond(accepted: bool, secret: str, _user: str = "") -> None:
                if self._pending_invocation is not invocation:
                    return
                self._pending_invocation = None
                if self.on_passphrase_prompt is not None:
                    self.on_passphrase_prompt(None)
                if not accepted:
                    invocation.return_dbus_error("net.connman.iwd.Agent.Error.Canceled", "Canceled")
                    return
                invocation.return_value(GLib.Variant("(s)", (secret,)))

            self.on_passphrase_prompt(
                PassphrasePrompt(
                    kind="passphrase",
                    network_path=net_path,
                    network_name=net_name,
                    respond=respond,
                )
            )
            return

        if method_name == "RequestUserNameAndPassword":
            self._pending_invocation = invocation

            def respond_up(accepted: bool, secret: str, username: str = "") -> None:
                if self._pending_invocation is not invocation:
                    return
                self._pending_invocation = None
                if self.on_passphrase_prompt is not None:
                    self.on_passphrase_prompt(None)
                if not accepted:
                    invocation.return_dbus_error("net.connman.iwd.Agent.Error.Canceled", "Canceled")
                    return
                invocation.return_value(GLib.Variant("(ss)", (username, secret)))

            self.on_passphrase_prompt(
                PassphrasePrompt(
                    kind="user_pass",
                    network_path=net_path,
                    network_name=net_name,
                    respond=respond_up,
                )
            )
            return

        invocation.return_dbus_error("net.connman.iwd.Agent.Error.Canceled", "Unsupported request")

    def shutdown(self) -> None:
        self.cancel_pending_prompt()
        self.unregister_agent()
        if self.bus is not None:
            for sub_id in self._signal_subs:
                self.bus.signal_unsubscribe(sub_id)
            self._signal_subs.clear()
