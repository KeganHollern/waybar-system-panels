# waybar-system-panels

A cohesive suite of four warm **GTK 4 layer-shell** control panels for
[Waybar](https://github.com/Alexays/Waybar) on Wayland compositors (Hyprland and
other `wlr-layer-shell` compositors): **Wi-Fi**, **Bluetooth**, **Audio**, and
**Session / Power**.

Install all four panels together or pick and choose only the ones you want. Each
panel runs as an independent D-Bus-activated GTK 4 application (`--gapplication-service`)
so clicking a Waybar icon toggles the card open without a cold-start delay.

<table>
  <tr>
    <td align="center" width="50%">
      <img src="screenshots/wifi.png" alt="Wi-Fi panel" width="380"><br>
      <strong>Wi-Fi</strong> (<code>iwd</code> + QR sharing)
    </td>
    <td align="center" width="50%">
      <img src="screenshots/bluetooth.png" alt="Bluetooth panel" width="380"><br>
      <strong>Bluetooth</strong> (<code>BlueZ</code> + inline pairing agent)
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <img src="screenshots/audio.png" alt="Audio panel" width="380"><br>
      <strong>Audio</strong> (PipeWire / PulseAudio)
    </td>
    <td align="center" width="50%">
      <img src="screenshots/session.png" alt="Session menu" width="380"><br>
      <strong>Session</strong> (Lock, Sleep, Log out, Restart, Shut down)
    </td>
  </tr>
</table>

## Panels

### Wi-Fi (`wifi/`)
- Event-driven `net.connman.iwd` D-Bus backend (no polling subprocesses).
- Power toggle, live scan, signal quality, Wi-Fi generation (`Wi-Fi 5/6/7`),
  frequency band (`2.4/5/6 GHz`), IPv4 address, hidden network join, and two-click
  confirm to forget saved networks.
- Built-in `net.connman.iwd.Agent` for inline WPA-PSK and username/password prompts.
- Built-in zero-dependency ISO/IEC 18004 QR code generator to share the active
  network with phones, paired with an optional read-only Polkit helper for saved
  `/var/lib/iwd` credentials.

### Bluetooth (`bluetooth/`)
- Event-driven `org.bluez` D-Bus backend with battery percentages, signal strength
  hints, and optional unnamed-device filter.
- Power toggle, timed 30-second discovery scan, connect/disconnect, two-click
  forget, and an inline `org.bluez.Agent1` supporting Just Works, passkey
  confirmation, passkey/PIN entry, and display-code pairing.

### Audio (`audio/`)
- Fast PipeWire / PulseAudio control panel backed by `pactl --format=json`.
- Inline expandable output and microphone pickers (no unthemed native popovers),
  independent mute buttons, and 0–100% channel-balance-preserving sliders.
- Switching the default output or microphone moves only streams following the old
  default, preserving intentionally separate app routes.
- Shortcut to launch `pavucontrol` (or a custom mixer via `WAYBAR_AUDIO_MIXER_CMD`).

### Session (`session/`)
- Keyboard-first (`Esc`, arrow keys, `Enter`) overlay with Lock, Sleep, Log out,
  Restart, and Shut down.
- Destructive actions (Log out, Restart, Shut down) transition to an inline
  confirmation page with **Cancel** focused by default.
- Uses `hyprshutdown` automatically when installed for graceful app shutdown,
  falling back cleanly to `hyprctl dispatch exit` / `loginctl` and `systemctl`.
- Every action command can be overridden via environment variables.

## Architecture

- **Warm layer-shell services**: each panel binds its own D-Bus name
  (`org.waybar.WifiPanel`, `org.waybar.BluetoothPanel`, `org.waybar.AudioPanel`,
  `org.waybar.SessionMenu`) and exposes `toggle` and `close` GApplication actions.
- **Outside-click & Escape dismissal**: full-screen transparent overlay surface
  catches clicks outside the card while Hyprland blurs only the opaque card
  (`ignore_alpha 0.15`).
- **Smart bar alignment on Hyprland**: Wi-Fi, Bluetooth, and Audio read monitor
  and cursor geometry from Hyprland's IPC socket to center under the clicked
  Waybar icon, falling back cleanly on other compositors.
- **Optional SwayNC coordination**: if SwayNC is running, opening a panel
  temporarily hides notification popups without changing your Do Not Disturb
  setting and releases its own inhibitor on close.

## Requirements

### Shared (all panels)
- [Waybar](https://github.com/Alexays/Waybar)
- Python 3.10+ (stdlib only — no pip packages)
- GTK 4, PyGObject (`python-gobject`), and `gtk4-layer-shell`
- A Nerd Font (default CSS uses `JetBrainsMono Nerd Font`) and an Adwaita-compatible
  symbolic icon theme

### Per panel (install only what you use)
| Panel | Backend requirements | Optional |
|---|---|---|
| **Wi-Fi** | `iwd` (`iwd.service`) | `polkit` + a Polkit agent (e.g. `hyprpolkitagent`) for QR sharing of WPA passwords |
| **Bluetooth** | `bluez` (`bluetooth.service`) | — |
| **Audio** | `pactl` (PipeWire `pipewire-pulse` or PulseAudio) | `pavucontrol` for the "Advanced audio settings" button |
| **Session** | `systemd` (`loginctl`, `systemctl`) | `hyprshutdown`, `hyprlock` / `hypridle` |

On Arch Linux, the shared GTK 4 dependencies are:

```sh
sudo pacman -S gtk4 gtk4-layer-shell python-gobject adwaita-icon-theme ttf-jetbrains-mono-nerd
```

## Install

Clone the repository and install the shared `common/` assets first:

```sh
git clone https://github.com/KeganHollern/waybar-system-panels
cd waybar-system-panels

mkdir -p ~/.local/bin \
         ~/.config/waybar-system-panels/common \
         ~/.local/share/dbus-1/services \
         ~/.config/systemd/user

cp common/gradient-border.svg common/panel_common.py \
   ~/.config/waybar-system-panels/common/
```

Then install all four panels — or only the panels you want:

### Wi-Fi panel

```sh
mkdir -p ~/.config/waybar-system-panels/wifi
install -m 755 wifi/waybar-wifi-panel ~/.local/bin/
cp wifi/iwd_backend.py wifi/qr_encoder.py wifi/style.css \
   ~/.config/waybar-system-panels/wifi/
cp wifi/org.waybar.WifiPanel.service ~/.local/share/dbus-1/services/
cp wifi/waybar-wifi-panel.service ~/.config/systemd/user/
```

#### Optional: Wi-Fi QR Polkit helper

Saved `iwd` passphrases in `/var/lib/iwd` are root-readable only. To enable the
**Share QR** button for WPA-Personal networks, install the read-only root helper
and Polkit policy:

```sh
sudo wifi/install-polkit-helper.sh
```

This installs `/usr/local/libexec/waybar-iwd-qr-payload` (`0755`, `root:root`,
runs under `python3 -I` isolated mode, validates path containment, never writes)
and `/usr/share/polkit-1/actions/org.waybar.WifiPanel.policy` (`auth_self_keep`).
Open networks generate QR codes without authentication.

### Bluetooth panel

```sh
mkdir -p ~/.config/waybar-system-panels/bluetooth
install -m 755 bluetooth/waybar-bluetooth-panel ~/.local/bin/
cp bluetooth/bluez_backend.py bluetooth/style.css \
   ~/.config/waybar-system-panels/bluetooth/
cp bluetooth/org.waybar.BluetoothPanel.service ~/.local/share/dbus-1/services/
cp bluetooth/waybar-bluetooth-panel.service ~/.config/systemd/user/
```

### Audio panel

```sh
mkdir -p ~/.config/waybar-system-panels/audio
install -m 755 audio/waybar-audio-panel ~/.local/bin/
cp audio/audio_backend.py audio/style.css \
   ~/.config/waybar-system-panels/audio/
cp audio/org.waybar.AudioPanel.service ~/.local/share/dbus-1/services/
cp audio/waybar-audio-panel.service ~/.config/systemd/user/
```

### Session menu

```sh
mkdir -p ~/.config/waybar-system-panels/session
install -m 755 session/waybar-session-menu ~/.local/bin/
cp session/style.css ~/.config/waybar-system-panels/session/
cp session/org.waybar.SessionMenu.service ~/.local/share/dbus-1/services/
cp session/waybar-session-menu.service ~/.config/systemd/user/
```

### Reload systemd & sanity-check

```sh
systemctl --user daemon-reload
```

D-Bus will automatically activate each panel on first click, or you can pre-warm
them at session startup (after importing `WAYLAND_DISPLAY` / `HYPRLAND_INSTANCE_SIGNATURE`
into systemd) for zero-latency first opens:

```sh
systemctl --user start \
  waybar-wifi-panel.service \
  waybar-bluetooth-panel.service \
  waybar-audio-panel.service \
  waybar-session-menu.service
```

Sanity-check any panel from a terminal:

```sh
waybar-wifi-panel --check
waybar-bluetooth-panel --check
waybar-audio-panel --check
waybar-session-menu --dry-run
```

## Waybar & Hyprland setup

1. Merge the modules you use from [`waybar/config.jsonc`](waybar/config.jsonc)
   into `~/.config/waybar/config.jsonc` and add `"group/connectivity"` and/or
   `"custom/power"` to your bar (for example, `"modules-right"`).
2. Append [`waybar/style.css`](waybar/style.css) to `~/.config/waybar/style.css`
   (or adapt it to your existing bar theme).
3. Reload Waybar: `pkill -SIGUSR2 waybar`
4. On Hyprland, copy [`hyprland/layer-rules.conf`](hyprland/layer-rules.conf)
   into `~/.config/waybar-system-panels/hyprland/layer-rules.conf` and source it
   from `~/.config/hypr/hyprland.conf` so compositor blur applies only to the
   panel cards and not the full-screen backdrop:

   ```ini
   source = ~/.config/waybar-system-panels/hyprland/layer-rules.conf
   ```

   Optional keybind to toggle the session menu (e.g. `SUPER+M`):

   ```ini
   bind = SUPER, M, exec, gapplication action org.waybar.SessionMenu toggle
   ```

## Configuration

- **Config directory**: defaults to `$XDG_CONFIG_HOME/waybar-system-panels`
  (`~/.config/waybar-system-panels`). Each panel also falls back to its own
  repository directory so scripts can be run directly from a checkout.
- **Custom `gtk4-layer-shell` path**: set `WAYBAR_LAYER_SHELL_LIB` if your
  distribution installs `libgtk4-layer-shell.so` outside standard library paths.
- **Audio mixer command**: set `WAYBAR_AUDIO_MIXER_CMD` to override `pavucontrol`
  on the "Advanced audio settings" button.
- **Session action overrides**: override any session command via environment
  variables:
  - `WAYBAR_SESSION_LOCK_CMD` (default: `loginctl lock-session`, fallback `hyprlock`;
    `SESSION_LOCK_CMD` is also accepted as an alias)
  - `WAYBAR_SESSION_SLEEP_CMD` (default: `systemctl suspend`)
  - `WAYBAR_SESSION_LOGOUT_CMD` (default: `hyprshutdown`, fallback `hyprctl dispatch exit` or `loginctl`)
  - `WAYBAR_SESSION_RESTART_CMD` (default: `hyprshutdown --post-cmd 'systemctl reboot'`, fallback `systemctl reboot`)
  - `WAYBAR_SESSION_SHUTDOWN_CMD` (default: `hyprshutdown --post-cmd 'systemctl poweroff'`, fallback `systemctl poweroff`)
  - `WAYBAR_SESSION_LOCK_HINT` (default: `SUPER+L`; set empty to hide the badge)

## Theming

All four panels share the same dark glass visual language (`rgba(17, 17, 27, 0.88)`
surface, `#33ccff` cyan primary, `#00ff99` mint active/accent, `#ff6666` destructive
red):

- **Gradient border**: edit the two `<stop>` colors in
  `~/.config/waybar-system-panels/common/gradient-border.svg` to recolor the 2px
  rounded card border across all four panels at once.
- **Per-panel CSS**: each panel loads its own `@define-color` palette from
  `~/.config/waybar-system-panels/<panel>/style.css`.

## Tests

```sh
python3 -m unittest discover -s tests -v
```

## License

[MIT](LICENSE)
