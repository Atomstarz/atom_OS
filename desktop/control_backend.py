"""Bounded hardware and notification operations for the Atom control center."""
from dataclasses import dataclass
import os
from pathlib import Path
import re
import shutil
import subprocess

from gi.repository import Gio, GLib

import atom_profile as prefs

AUDIO = {"sound": "@DEFAULT_AUDIO_SINK@", "mic": "@DEFAULT_AUDIO_SOURCE@"}
LIGHT = Path("/sys/class/backlight")
NM = "org.freedesktop.NetworkManager"
MANAGER = "/org/freedesktop/NetworkManager"
PROPS = "org.freedesktop.DBus.Properties"
BLUE = "org.bluez"
ADAPTER = "org.bluez.Adapter1"
QUIET = "atom-quiet"


class Unavailable(Exception):
    """Report one device without disabling the rest of the panel."""


@dataclass(frozen=True)
class State:
    description: str = ""
    level: int | None = None
    enabled: bool | None = None
    device: str = ""
    messages: tuple = ()


@dataclass(frozen=True)
class Notice:
    ident: int
    app: str
    summary: str
    body: str
    critical: bool
    active: bool


def command(*args):
    try:
        proc = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, timeout=3,
                              env=dict(os.environ, LC_ALL="C"), check=True)
    except FileNotFoundError as err:
        package = {"wpctl": "wireplumber", "brightnessctl": "brightnessctl"}[args[0]]
        raise Unavailable("Нужен пакет " + package) from err
    except subprocess.TimeoutExpired as err:
        raise Unavailable("Устройство не отвечает") from err
    except (subprocess.CalledProcessError, OSError) as err:
        raise Unavailable("Проверь PipeWire и WirePlumber" if args[0] == "wpctl"
                          else "Нет доступа к подсветке") from err
    return proc.stdout.decode("utf-8", "replace").strip()


def bus(service, path, interface, method, params=None, *, session=False):
    # Don't start services just to display a switch.
    conn = Gio.bus_get_sync(Gio.BusType.SESSION if session else Gio.BusType.SYSTEM, None)
    value = conn.call_sync(service, path, interface, method, params, None,
                           Gio.DBusCallFlags.NO_AUTO_START, 2000, None)
    items = value.unpack()
    return items[0] if items else None


def get_prop(service, path, interface, key):
    return bus(service, path, PROPS, "Get", GLib.Variant("(ss)", (interface, key)))


def set_switch(service, path, interface, key, enabled):
    value = GLib.Variant("(ssv)", (interface, key, GLib.Variant("b", enabled)))
    bus(service, path, PROPS, "Set", value)


def audio(key):
    text = command("wpctl", "get-volume", AUDIO[key])
    result = re.fullmatch(r"Volume:\s*([0-9]+(?:\.[0-9]+)?)(?:\s+(\[MUTED\]))?", text)
    if not result:
        raise Unavailable("Не удалось прочитать громкость")
    return State(level=round(float(result[1])*100), enabled=not result[2])


def light(root=LIGHT):
    try:
        devices = sorted(root.iterdir())
    except OSError:
        devices = []
    for path in devices:
        try:
            maximum = int((path/"max_brightness").read_text())
            value = int((path/"brightness").read_text())
        except (OSError, ValueError):
            continue
        if maximum > 0 and 0 <= value <= maximum and re.fullmatch(r"[a-zA-Z0-9_.:-]+", path.name):
            return State(level=round(100*value/maximum), device=path.name), maximum
    raise Unavailable("Подсветка экрана не найдена")


def set_level(key, level):
    if type(level) is not int or not (5 if key == "brightness" else 0) <= level <= 100:
        raise ValueError("Недопустимый уровень")
    if key in AUDIO:
        command("wpctl", "set-volume", "-l", "1", AUDIO[key], f"{level}%")
    elif key == "brightness":
        state, maximum = light()
        raw = max(1, round(maximum*level/100))
        try:
            bus("org.freedesktop.login1", "/org/freedesktop/login1/session/auto",
                "org.freedesktop.login1.Session", "SetBrightness",
                GLib.Variant("(ssu)", ("backlight", state.device, raw)))
        except GLib.Error as err:
            if not shutil.which("brightnessctl"):
                raise Unavailable("Нет доступа к подсветке. Можно установить brightnessctl.") from err
            command("brightnessctl", "-c", "backlight", "-d", state.device, "set", str(raw))
    else:
        raise ValueError("Неизвестный регулятор")


def wifi():
    devices = bus(NM, MANAGER, NM, "GetDevices")
    radios = [path for path in devices if get_prop(NM, path, NM + ".Device", "DeviceType") == 2]
    if not radios:
        raise Unavailable("Нет Wi-Fi адаптера")
    if not get_prop(NM, MANAGER, NM, "WirelessHardwareEnabled"):
        raise Unavailable("Wi-Fi заблокирован аппаратно")
    enabled = get_prop(NM, MANAGER, NM, "WirelessEnabled")
    if enabled:
        for path in radios:
            active = get_prop(NM, path, NM + ".Device", "ActiveConnection")
            if active != "/":
                name = get_prop(NM, active, NM + ".Connection.Active", "Id")
                return State(name, enabled=True)
    return State("Включён" if enabled else "Выключен", enabled=enabled)


def bluetooth():
    objects = bus(BLUE, "/", "org.freedesktop.DBus.ObjectManager", "GetManagedObjects")
    for path, obj in sorted(objects.items()):
        if ADAPTER not in obj:
            continue
        enabled = obj[ADAPTER]["Powered"]
        names = []
        for item in objects.values():
            dev = item.get("org.bluez.Device1", {})
            if dev.get("Adapter") == path and dev.get("Connected"):
                names.append(dev.get("Alias") or "Устройство")
        info = ", ".join(names) or ("Включён" if enabled else "Выключен")
        return State(info, enabled=enabled, device=path)
    raise Unavailable("Нет Bluetooth-адаптера")


def mako(method, params=None):
    if not prefs.runtime():
        raise Unavailable("Уведомления доступны внутри Atom")
    return bus("org.freedesktop.Notifications", "/fr/emersion/Mako", "fr.emersion.Mako",
               method, params, session=True)


def notifications():
    quiet = QUIET in mako("ListModes")
    rows = []
    for method, active in (("ListNotifications", True), ("ListHistory", False)):
        for entry in mako(method)[:40]:
            ident = entry.get("id")
            if type(ident) is not int or ident <= 0:
                continue
            rows.append(Notice(ident, entry.get("app-name", "")[:120], entry.get("summary", "")[:512],
                               entry.get("body", "")[:4096], entry.get("urgency") == 2, active))
    return State(enabled=quiet, messages=tuple(rows))


def dismiss(ident):
    # Mako interprets zero as the most recent notification. Require an exact ID.
    if type(ident) is not int or not 1 <= ident <= 0xffffffff:
        raise ValueError("Выбери активное уведомление")
    mako("DismissNotifications", GLib.Variant("(a{sv})", ({"id": GLib.Variant("u", ident)},)))


def set_enabled(key, enabled, confirmed=False, device=""):
    if type(enabled) is not bool:
        raise ValueError("Некорректное состояние")
    if key in ("wifi", "bluetooth") and not enabled and confirmed is not True:
        raise ValueError("Сначала подтверди отключение")
    if key in AUDIO:
        command("wpctl", "set-mute", AUDIO[key], "0" if enabled else "1")
    elif key == "wifi":
        set_switch(NM, MANAGER, NM, "WirelessEnabled", enabled)
    elif key == "bluetooth":
        if not re.fullmatch(r"/org/bluez/hci[0-9]+", device):
            raise ValueError("Обнови список устройств")
        set_switch(BLUE, device, ADAPTER, "Powered", enabled)
    elif key == "notifications":
        modes = [mode for mode in mako("ListModes") if mode != QUIET]
        if enabled:
            modes.append(QUIET)
        mako("SetModes", GLib.Variant("(as)", (modes,)))
    else:
        raise ValueError("Неизвестный переключатель")


READ = {"sound": lambda: audio("sound"), "mic": lambda: audio("mic"),
        "brightness": lambda: light()[0], "wifi": wifi, "bluetooth": bluetooth,
        "notifications": notifications}
FAILURE = {"wifi": "Проверь NetworkManager и доступ к сети",
           "bluetooth": "Проверь BlueZ и доступ к Bluetooth",
           "notifications": "Служба уведомлений Atom недоступна"}


def operate(key, action="read", value=None, confirmed=False, device=""):
    try:
        if action == "switch":
            set_enabled(key, value, confirmed, device)
        elif action == "level":
            set_level(key, value)
        elif action == "dismiss" and key == "notifications":
            dismiss(value)
        elif action != "read":
            raise ValueError("Неизвестное действие")
        return READ[key]()
    except GLib.Error as err:
        raise Unavailable(FAILURE.get(key, "Служба недоступна")) from err
