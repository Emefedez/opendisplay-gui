#!/usr/bin/env python3
"""OpenDisplay: use an iPad as a display, through the opendisplay-linux sender.

Same look as the QEMU VM Manager and Render Mode: Omarchy-matched theme, device sidebar, tabs, EN/ES. The theme
layer is borrowed from ~/.local/lib/qemu-vm-manager (vmm_ui); without it the window falls back to plain ttk.

One flow for mirror and extend: Connect opens the normal screen-share picker. With "Add a screen for the iPad"
on, the picker also offers the iPad's own (virtual) screen: pick it to extend, or pick any other screen to mirror
it (the sender then drops the unused virtual screen). An iPad seen over USB and Wi-Fi is one device; Automatic
starts on USB and moves to Wi-Fi when the cable link drops. Scans run in background threads, so the window never
waits on them.
"""
import collections
import fcntl
import json
import os
from pathlib import Path
import queue
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk

sys.path.insert(0, str(Path.home() / ".local/lib/qemu-vm-manager"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    from receiver import ReceiverEngine, detect_screen_info
except Exception as _e:
    ReceiverEngine, detect_screen_info = None, lambda: (1920, 1080, 1.0)

try:
    import gi
    gi.require_version("AyatanaAppIndicator3", "0.1")
    gi.require_version("Gtk", "3.0")
    from gi.repository import AyatanaAppIndicator3 as AppIndicator
    from gi.repository import Gio, GLib, Gtk
    TRAY_OK = True
except (ImportError, ValueError) as error:  # no tray stack: the close button keeps quitting the app
    TRAY_OK = False
    print(f"opendisplay-gui: system tray disabled: {error}", file=sys.stderr)

try:
    from vmm_i18n import ES
    from vmm_ui import Flow, Icons, ScrollFrame, apply_theme, init_language, px
    from vmm_ui import _ as tr
    THEMED = True
except Exception:  # theme layer missing or broken: plain ttk
    THEMED = False
    ES = {}

    def tr(text):
        return text

    def px(n):
        return int(round(n))

    def init_language():
        return "en"

    class ScrollFrame(ttk.Frame):
        def __init__(self, parent, style="TFrame", padding=0, **kw):
            super().__init__(parent, **kw)
            self.inner = ttk.Frame(self, padding=padding)
            self.inner.pack(fill="both", expand=True)

    class Flow(ttk.Frame):
        def add(self, widget, gap_before=0):
            widget.pack(side="left", padx=(gap_before, 4), pady=2)
            return widget

ES.update({
    "OpenDisplay": "OpenDisplay", "Devices": "Dispositivos", "Rescan": "Buscar de nuevo", "Scanning…": "Buscando…",
    "Connect": "Conectar", "Disconnect": "Desconectar", "Log": "Registro", "Reset settings": "Restablecer ajustes",
    "Preferences": "Preferencias", "Open": "Abrir", "Quit": "Salir",
    "No USB-C ports found": "No se encontraron puertos USB-C",
    "Add": "Añadir", "Address (host or host:port)": "Dirección (host o host:port)",
    "Screen": "Pantalla", "Connection": "Conexión", "Video": "Vídeo", "Advanced": "Avanzado",
    "Not connected": "Sin conectar", "Connecting…": "Conectando…", "Disconnecting…": "Desconectando…",
    "Choose the screen in the picker": "Elige la pantalla en el selector",
    "Streaming": "Transmitiendo", "Reconnecting…": "Reconectando…", "Stopped": "Detenido",
    "offline": "sin conexión", "No devices yet. Open OpenDisplay on the iPad, then press Rescan.":
        "Aún no hay dispositivos. Abre OpenDisplay en el iPad y pulsa Buscar de nuevo.",
    "Select a device first.": "Elige un dispositivo primero.",
    "This iPad is not reachable over USB or Wi-Fi right now.": "Este iPad no está accesible por USB ni Wi-Fi ahora mismo.",
    "This iPad is not connected over USB right now.": "Este iPad no está conectado por USB ahora mismo.",
    "No Wi-Fi address for this iPad yet: open OpenDisplay on it and press Rescan.":
        "Aún no hay dirección Wi-Fi para este iPad: abre OpenDisplay en él y pulsa Buscar de nuevo.",
    "Add a screen for the iPad (extend)": "Añadir una pantalla para el iPad (extender)",
    "Connect opens the screen picker. Pick the iPad screen to extend your desktop, or any other screen to mirror it.":
        "Conectar abre el selector de pantallas. Elige la pantalla del iPad para extender el escritorio, u otra pantalla para duplicarla.",
    "Connect opens the screen picker: pick the screen to mirror on the iPad.":
        "Conectar abre el selector de pantallas: elige la pantalla que se duplicará en el iPad.",
    "Resolution": "Resolución", "Refresh rate": "Frecuencia", "Interface scale": "Escala de la interfaz",
    "Position": "Posición", "Reference screen": "Pantalla de referencia",
    "The iPad screen goes next to it, and the picker opens on it.":
        "La pantalla del iPad se coloca a su lado y el selector se abre en ella.",
    "You can move it later by dragging it in the Display Manager.":
        "Después puedes moverla arrastrándola en el Gestor de pantallas.",
    "Same as the iPad": "Igual que el iPad", "Same as the iPad ({})": "Igual que el iPad ({})",
    "Auto": "Automática", "Focused screen": "La pantalla activa",
    "Left of it": "A su izquierda", "Right of it": "A su derecha", "Above it": "Encima", "Below it": "Debajo",
    "aligned to the top": "alineada arriba", "aligned to the bottom": "alineada abajo", "centred": "centrada",
    "aligned left": "alineada a la izquierda", "aligned right": "alineada a la derecha",
    "Automatic: USB first, Wi-Fi if it drops": "Automática: primero USB, Wi-Fi si se cae",
    "Automatic: Wi-Fi first, USB if it drops": "Automática: primero Wi-Fi, USB si se cae", "USB only": "Solo USB",
    "USB-C ports": "Puertos USB-C",
    "Switch to the other connection when one keeps dropping":
        "Cambiar a la otra conexión cuando una se cae continuamente",
    "On: after a drop it reconnects over the other connection first, and starts on Wi-Fi if USB has been flapping. "
    "Off: it always retries your first choice first.":
        "Activado: tras un corte reconecta primero por la otra conexión, y empieza por Wi-Fi si el USB se ha estado "
        "cayendo. Desactivado: siempre reintenta primero tu opción preferida.", "Back (hinge)": "Atrás (bisagra)", "Front": "Delante",
    "Click a USB-C port to switch it between USB 3 and USB 2 only. Plugged straight into a normal port, the iPad "
    "reconnects every few seconds; on a USB 2 only port (or through a USB 2 hub) it stays connected.":
        "Pulsa un puerto USB-C para cambiarlo entre USB 3 y solo USB 2. Conectado directamente a un puerto normal, el iPad "
        "se reconecta cada pocos segundos; en un puerto solo USB 2 (o a través de un hub USB 2) se mantiene conectado.",
    "USB 2 only": "Solo USB 2", "empty": "vacío",
    "Install the port helper first:": "Instala antes el ayudante de puertos:",
    "Could not change the port: {}": "No se pudo cambiar el puerto: {}",
    "{} now runs at USB 2 only.": "{} funciona ahora solo a USB 2.", "{} is back to USB 3.": "{} vuelve a USB 3.",
    "USB-C Left Back": "USB-C izquierdo trasero", "USB-C Left Front": "USB-C izquierdo delantero",
    "USB-C Right": "USB-C derecho",
    "Wi-Fi only": "Solo Wi-Fi", "If the connection drops": "Si se corta la conexión",
    "Stop": "Detener", "Keep the screen and retry for {} s": "Mantener la pantalla y reintentar {} s",
    "USB": "USB", "Wi-Fi": "Wi-Fi", "not connected": "no conectado", "connected": "conectado",
    "not seen yet": "aún no detectado", "last seen at {}": "visto en {}",
    "USB keeps dropping ({} times in the last 2 minutes): switch its port to USB 2 only below, or use a USB 2 hub.":
        "El USB se cae continuamente ({} veces en los últimos 2 minutos): cambia su puerto a solo USB 2 abajo, o usa un hub USB 2.",
    "Quality": "Calidad", "Data saver (8 Mbit/s)": "Ahorro (8 Mbit/s)", "Balanced (18 Mbit/s)": "Equilibrada (18 Mbit/s)",
    "High (30 Mbit/s)": "Alta (30 Mbit/s)", "Custom": "Personalizada", "Bitrate (Mbit/s)": "Bitrate (Mbit/s)",
    "Encoded size": "Tamaño codificado", "Lower sizes use less CPU and bandwidth; the iPad scales it up.":
        "Tamaños menores usan menos CPU y ancho de banda; el iPad lo amplía.",
    "Encoder": "Codificador", "Software (recommended here)": "Software (recomendado aquí)",
    "Hardware (VA-API)": "Hardware (VA-API)", "Hardware (NVENC)": "Hardware (NVENC)",
    "Encoder speed": "Velocidad del codificador", "ultrafast (lowest latency)": "ultrafast (menor latencia)",
    "superfast": "superfast", "veryfast (sharper, more CPU)": "veryfast (más nítido, más CPU)",
    "Touch and Pencil control the pointer": "El táctil y el Pencil controlan el puntero",
    "Extra arguments": "Argumentos extra", "Command": "Comando", "Copy": "Copiar", "Copied.": "Copiado.",
    "The sender stopped.": "El emisor se detuvo.", "No log yet.": "Aún no hay registro.",
    "Mirroring {}": "Duplicando {}", "Extending to the iPad screen": "Extendiendo a la pantalla del iPad",
    "Pick {} to extend, or another screen to mirror it.": "Elige {} para extender, u otra pantalla para duplicarla.",
    "Pick the screen to mirror.": "Elige la pantalla que quieres duplicar.",
    "Link lost; keeping the screen and reconnecting…": "Conexión perdida; se mantiene la pantalla y se reconecta…",
    "over {}": "por {}", "USB unavailable, using Wi-Fi.": "USB no disponible, usando Wi-Fi.",
    "Aspect ratio": "Relación de aspecto", "Same as the iPad": "Igual que el iPad",
    "Best fit for iPad ({})": "Mejor ajuste para el iPad ({})", "Best fit for iPad": "Mejor ajuste para el iPad",
    "16:9 (Widescreen)": "16:9 (Panorámica)", "16:10 (Mac / PC)": "16:10 (Mac / PC)",
    "4:3 (Classic)": "4:3 (Clásica)", "3:2 (Modern / Surface)": "3:2 (Moderna / Surface)",
    "21:9 (Ultrawide)": "21:9 (Ultrapanorámica)",
    "This computer (virtual screen)": "Este equipo (pantalla virtual)",
    "This computer (virtual screen in window)": "Este equipo (pantalla virtual en ventana)",
    "Local": "Local", "Local loopback": "Bucle local",
    "Not applicable (Local)": "No aplicable (Local)",
    "Receiver": "Receptor",
    "Start Receiver": "Iniciar receptor", "Stop Receiver": "Detener receptor",
    "Receiver is stopped.": "El receptor está detenido.",
    "Receiver listening on port {} as '{}'": "Receptor a la escucha en el puerto {} como '{}'",
    "Act as an external display for another computer on your network.": "Actúa como pantalla externa para otro equipo en tu red.",
    "No hardware H.264 decoding needed (runs smoothly via CPU / mpv).": "No requiere decodificación H.264 por hardware (funciona fluido por CPU / mpv).",
    "Advertised device name": "Nombre anunciado del dispositivo",
    "Port": "Puerto",
    "Open in fullscreen": "Abrir a pantalla completa",
    "Reported resolution": "Resolución reportada",
    "Reported aspect ratio": "Relación de aspecto reportada",
    "Ready to receive connections": "Listo para recibir conexiones",
    "Connected: Streaming from {}": "Conectado: Transmitiendo desde {}",
    "Receiver stopped.": "Receptor detenido.",
    "Connect opens the screen picker. Pick the virtual screen to stream to this window, or any other screen to mirror it.":
        "Conectar abre el selector de pantallas. Elige la pantalla virtual para transmitirla a esta ventana, u otra pantalla para duplicarla.",
    "Connect opens the screen picker: pick the screen to mirror in this window.":
        "Conectar abre el selector de pantallas: elige la pantalla que se duplicará en esta ventana.",
    "Extending to the virtual screen": "Extendiendo a la pantalla virtual",
    "Add a virtual screen (extend)": "Añadir una pantalla virtual (extender)",
    "The virtual screen goes next to it, and the picker opens on it.": "La pantalla virtual se coloca a su lado y el selector se abre en ella.",
    "Sender": "Emisor",
    "Upstream (od-sender · no picker, auto-rotate)": "Upstream (od-sender · sin selector, rotación automática)",
    "Legacy (opendisplay-linux · mirror & custom resolution)": "Legado (opendisplay-linux · duplicar y resolución personalizada)",
    "Connect extends your desktop straight onto the iPad (no screen picker, auto-rotates).":
        "Conectar extiende tu escritorio directamente al iPad (sin selector de pantalla, rotación automática).",
    "Mirror mode uses the legacy sender.": "El modo duplicar usa el emisor legado.",
    "Apple Pencil hover moves the pointer": "El gesto hover del Apple Pencil mueve el puntero",
})

CLI = Path(os.environ.get("OPENDISPLAY_CLI", Path.home() / "src/opendisplay-linux/build/linux/opendisplay-linux"))
OD_SENDER = Path(os.environ.get("OPENDISPLAY_OD_SENDER", shutil.which("od-sender") or (Path.home() / ".local/bin/od-sender")))
CONF = Path.home() / ".config/opendisplay-gui/settings.json"
LOG = Path("/tmp/opendisplay-gui.log")
INSTANCE = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / f"opendisplay-gui-{os.getuid()}.sock"
INSTANCE_LOCK = INSTANCE.with_suffix(".lock")

DEFAULTS = {"engine": "upstream", "virtual": True, "vres": "", "vscale": "", "vaspect": "ipad", "fps": 60, "side": "right", "align": "bottom",
            "reference": "", "transport": "auto", "switch_flaky": True, "reconnect": 30, "quality": "balanced", "bitrate": 18,
            "scale": 100, "encoder": "software", "preset": "ultrafast", "input": True, "pencil_hover": True, "args": "",
            "device": "", "devices": {},
            "rx_port": 9000, "rx_name": "", "rx_fullscreen": False, "rx_aspect": "16:9", "rx_res": "1920x1080", "rx_fps": 60}

ENGINES = [("upstream", "Upstream (od-sender · no picker, auto-rotate)"),
           ("legacy", "Legacy (opendisplay-linux · mirror & custom resolution)")]
OD_POSITIONS = {"left": "auto-left", "right": "auto-right", "top": "auto-up", "bottom": "auto-down"}

ASPECTS = [("ipad", "Same as the iPad"), ("16:9", "16:9 (Widescreen)"), ("16:10", "16:10 (Mac / PC)"),
           ("4:3", "4:3 (Classic)"), ("3:2", "3:2 (Modern / Surface)"), ("21:9", "21:9 (Ultrawide)")]
ASPECT_RATIOS = {"ipad": None, "16:9": (16, 9), "16:10": (16, 10), "4:3": (4, 3), "3:2": (3, 2), "21:9": (21, 9)}
COMMON_ASPECT_SIZES = {
    "16:9": ["2560x1440", "1920x1080", "1600x900", "1366x768", "1280x720"],
    "16:10": ["2560x1600", "1920x1200", "1680x1050", "1440x900", "1280x800"],
    "4:3": ["2048x1536", "1920x1440", "1600x1200", "1400x1050", "1024x768"],
    "3:2": ["2400x1600", "2160x1440", "1920x1280", "1500x1000"],
    "21:9": ["2560x1080", "1920x822"],
}
TRANSPORTS = [("auto", "Automatic: USB first, Wi-Fi if it drops"), ("auto_wifi", "Automatic: Wi-Fi first, USB if it drops"),
              ("usb", "USB only"), ("wifi", "Wi-Fi only")]
RECONNECTS = [0, 10, 30, 60, 120]
RATES = [30, 60, 90, 120]
VSCALES = ["", "1", "1.25", "1.5", "2", "2.5", "3"]
SIDES = [("left", "Left of it"), ("right", "Right of it"), ("top", "Above it"), ("bottom", "Below it")]
ALIGNS_H = [("top", "aligned to the top"), ("center", "centred"), ("bottom", "aligned to the bottom")]
ALIGNS_V = [("left", "aligned left"), ("center", "centred"), ("right", "aligned right")]
QUALITIES = [("saver", "Data saver (8 Mbit/s)", 8), ("balanced", "Balanced (18 Mbit/s)", 18),
             ("high", "High (30 Mbit/s)", 30), ("custom", "Custom", None)]
SIZES = [100, 75, 67, 50]
ENCODERS = [("software", "Software (recommended here)"), ("vaapi", "Hardware (VA-API)"), ("nvenc", "Hardware (NVENC)")]
PRESETS = [("ultrafast", "ultrafast (lowest latency)"), ("superfast", "superfast"),
           ("veryfast", "veryfast (sharper, more CPU)")]
# Shown when the iPad's own size is not known yet (it is learnt from the first connection).
COMMON_SIZES = ["2732x2048", "2420x1668", "2388x1668", "2360x1640", "2048x1536", "1640x1180"]
USB_FLAP_WINDOW = 120

USB2_HELPER = Path("/usr/local/bin/opendisplay-usb2-only")
USB2_RULES = Path("/etc/udev/rules.d/91-opendisplay-usb2-only.rules")
USB2_INSTALL = Path(__file__).resolve().parent / "system/install-usb2-helper.sh"
# Where the labelled USB-C connectors sit on the 14"/16" MacBook Pro (2021 and later), seen from above:
# side, then 0 = back (hinge) … 1 = front. The other ports are drawn only for orientation.
PORT_PLACES = {"USB-C Left Back": ("left", 0.38), "USB-C Left Front": ("left", 0.60), "USB-C Right": ("right", 0.50)}
PORT_ORDER = {"USB-C Left Back": 0, "USB-C Left Front": 1, "USB-C Right": 2}
OTHER_PORTS = [("left", 0.16, "MagSafe"), ("left", 0.84, "Jack"), ("right", 0.22, "HDMI"), ("right", 0.78, "SD")]


def load_conf():
    try:
        conf = {**DEFAULTS, **json.loads(CONF.read_text())}
    except (OSError, ValueError):
        conf = json.loads(json.dumps(DEFAULTS))
    if "mode" in conf:  # settings from the previous GUI
        conf["virtual"] = conf.pop("mode") == "extend"
        if str(conf.get("vhz", "")).strip().isdigit():
            conf["fps"] = int(conf["vhz"])
        if not isinstance(conf.get("devices"), dict):
            conf["devices"] = {}
        conf["device"] = ""
        for old in ("vhz", "monitor", "manual"):
            conf.pop(old, None)
    if not isinstance(conf.get("devices"), dict):
        conf["devices"] = {}
    stale = [i for i, d in list(conf["devices"].items())
             if i.startswith("wifi:Este equipo")
             or ":9010" in str(d.get("wifi", ""))
             or "pantalla virtual" in str(d.get("name", "")).lower()
             or "pantalla virtual" in str(d.get("wifi_name", "")).lower()
             or "(opendisplay)" in str(d.get("name", "")).lower()
             or "(opendisplay)" in str(d.get("wifi_name", "")).lower()
             or socket.gethostname().lower() in str(d.get("name", "")).lower()
             or socket.gethostname().lower() in str(d.get("wifi_name", "")).lower()]
    for s in stale:
        conf["devices"].pop(s, None)
    if conf.get("device") in stale or not conf.get("device"):
        conf["device"] = "__self__"
    try:
        if float(conf["bitrate"]) <= 0:  # the previous GUI used 0 for "sender default"
            raise ValueError
    except (TypeError, ValueError):
        conf["bitrate"], conf["quality"] = DEFAULTS["bitrate"], "balanced"
    return conf


def save_conf(conf):
    CONF.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONF.with_suffix(".tmp")
    tmp.write_text(json.dumps(conf, indent=1))
    tmp.replace(CONF)


def run(cmd, timeout):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None


def claim_instance():
    handle = open(INSTANCE_LOCK, "w")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        return None
    return handle


def notify_running():
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    client.settimeout(0.5)
    try:
        client.connect(str(INSTANCE))
        client.sendall(b"show\n")
        return True
    except OSError:
        return False
    finally:
        client.close()


def hypr_monitors():
    r = run(["hyprctl", "monitors", "-j"], 3)
    try:
        return json.loads(r.stdout) if r else []
    except ValueError:
        return []


def usb_udids():
    r = run(["idevice_id", "-l"], 4)
    if not r or r.returncode:
        return set()
    return {line.strip() for line in r.stdout.splitlines() if line.strip()}


def usb_name(udid):
    r = run(["idevicename", "-u", udid], 4)
    return r.stdout.strip() if r and not r.returncode and r.stdout.strip() else None


def scan_wifi():
    """[(address, name, hostname)] of OpenDisplay receivers on the network. avahi-browse resolves in about a
    second and also gives the hostname (iPad-de-Mateo.local, which matches the USB name); the sender's own
    --list is the fallback."""
    found = {}
    r = run(["avahi-browse", "-tpr", "_opensidecar._tcp"], 8)
    for line in (r.stdout if r else "").splitlines():
        f = line.split(";")
        if len(f) >= 9 and f[0] == "=":
            name = re.sub(r"\\(\d{3})", lambda m: chr(int(m[1])), f[3])
            if name not in found or f[2] == "IPv4":  # prefer IPv4: link-local IPv6 needs a scope
                found[name] = (f"{f[7]}:{f[8]}", name, f[6].removesuffix(".local"))
    if not found:
        r = run([str(CLI), "--list"], 20)
        for line in ((r.stdout + r.stderr) if r else "").splitlines():
            parts = line.split(None, 2)
            if len(parts) == 3 and parts[0] == "wifi":
                found[parts[2].strip()] = (parts[1], parts[2].strip(), "")
    return list(found.values())


def same_name(a, b):
    def norm(text):
        return re.sub(r"[^0-9a-z]", "", (text or "").lower())
    return bool(norm(a)) and norm(a) == norm(b)


def usb_c_ports():
    """[(label, controller)] of the USB-C connectors, from the device tree's Type-C graph (Apple Silicon): each
    connector's port@0 endpoint points at the endpoint of its USB controller node usb@ADDR (ADDR.usb in sysfs)."""
    soc = Path("/proc/device-tree/soc")
    endpoints = {}
    for ep in soc.glob("usb@*/ports/port@*/endpoint*"):
        try:
            endpoints[(ep / "phandle").read_bytes()] = next(part for part in ep.parts if part.startswith("usb@"))
        except (OSError, StopIteration):
            pass
    ports = []
    for conn in sorted(soc.glob("i2c@*/usb-pd@*/connector")):
        try:
            label = (conn / "label").read_bytes().strip(b"\0").decode()
        except OSError:
            continue  # MagSafe has no label and no USB
        for remote in conn.glob("ports/port@0/endpoint*/remote-endpoint"):
            node = endpoints.get(remote.read_bytes())
            if node:
                ports.append((label, node.split("@", 1)[1] + ".usb"))
    return sorted(ports, key=lambda port: (PORT_ORDER.get(port[0], 9), port[0]))


def port_devices(controller):
    names = []
    for dev in sorted(Path("/sys/bus/usb/devices").glob("[0-9]*-*")):
        if ":" in dev.name:
            continue
        try:
            if f"/{controller}/" in str(dev.resolve()):
                names.append((dev / "product").read_text().strip())
        except OSError:
            pass
    # The iPad first; a dock's Billboard device (alt-mode info only) says nothing useful.
    return sorted((n for n in names if n != "Billboard"), key=lambda n: n != "iPad")


def usb2_only_ports():
    try:
        return set(re.findall(r'DEVPATH=="\*/([0-9a-f]+\.usb)/\*"', USB2_RULES.read_text()))
    except OSError:
        return set()


def cleanup_outputs():
    """A sender that was killed leaves its virtual screen and pinned monitor rules behind; undo both."""
    if OD_SENDER.exists():
        run([str(OD_SENDER), "clean"], 3)
    leftover = [m["name"] for m in hypr_monitors() if m["name"].startswith("OpenDisplay-")]
    for name in leftover:
        run(["hyprctl", "output", "remove", name], 3)
    if leftover:
        run(["hyprctl", "reload"], 5)


def even(n):
    return max(2, int(round(n / 2)) * 2)


class Tray:
    """Ayatana AppIndicator living on its own Gtk thread.

    Gtk objects are only touched on that thread. The app pushes snapshots into
    `queue`; callbacks post ordinary app events back to the tkinter thread.
    """

    def __init__(self, app):
        self.app = app
        self.ports = [(label, ctrl, ctrl in usb2_only_ports()) for label, ctrl in app.ports]
        self.queue = queue.Queue()
        self.available = False
        self.indicator = None
        self.menu = None
        self.items = {}
        self.thread = None
        self.bus = None
        self.bus_filter_id = None

    def start(self):
        self.thread = threading.Thread(target=self._gtk_main, name="opendisplay-tray", daemon=True)
        self.thread.start()

    def push(self, event):
        self.queue.put(event)

    def set_ports(self, state):
        self.push(("ports", [(label, ctrl, only2) for label, ctrl, only2, *_ in state]))

    def stop(self):
        self.push(("close",))
        if getattr(self, "bus_filter_id", None) and getattr(self, "bus", None):
            try:
                self.bus.remove_filter(self.bus_filter_id)
            except Exception:
                pass
            self.bus_filter_id = None
        if self.thread:
            self.thread.join(1.0)

    def setup_bus_filter(self):
        try:
            self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            self.bus_filter_id = self.bus.add_filter(self.dbus_filter, None)
        except Exception as error:
            print(f"opendisplay-gui: could not attach tray DBus filter: {error}", file=sys.stderr)

    def dbus_filter(self, connection, message, incoming, user_data):
        if incoming:
            if message.get_interface() == "org.freedesktop.DBus.Properties":
                member = message.get_member()
                path = message.get_path() or ""
                if "opendisplay" in path:
                    body = message.get_body()
                    args = body.unpack() if body else ()
                    if member == "GetAll" and args and args[0] == "org.kde.StatusNotifierItem":
                        title = self.indicator.get_title() if self.indicator else "OpenDisplay"
                        icon = self.indicator.get_icon() if self.indicator else "video-display-symbolic"
                        props = {
                            "Category": GLib.Variant("s", "ApplicationStatus"),
                            "Id": GLib.Variant("s", "opendisplay-gui"),
                            "Title": GLib.Variant("s", title),
                            "Status": GLib.Variant("s", "Active"),
                            "IconName": GLib.Variant("s", icon),
                            "IconThemePath": GLib.Variant("s", ""),
                            "Menu": GLib.Variant("o", "/org/ayatana/NotificationItem/opendisplay_gui/Menu"),
                            "ItemIsMenu": GLib.Variant("b", True),
                            "ToolTip": GLib.Variant("(sa(iiay)ss)", ("", [], title, "")),
                        }
                        reply = Gio.DBusMessage.new_method_reply(message)
                        reply.set_body(GLib.Variant("(a{sv})", (props,)))
                        connection.send_message(reply, Gio.DBusSendMessageFlags.NONE)
                        return None
                    elif member == "Get" and len(args) >= 2 and args[0] == "org.kde.StatusNotifierItem" and args[1] == "ItemIsMenu":
                        reply = Gio.DBusMessage.new_method_reply(message)
                        reply.set_body(GLib.Variant("(v)", (GLib.Variant("b", True),)))
                        connection.send_message(reply, Gio.DBusSendMessageFlags.NONE)
                        return None
            elif message.get_interface() == "org.kde.StatusNotifierItem" and message.get_member() == "Activate":
                reply = Gio.DBusMessage.new_method_reply(message)
                connection.send_message(reply, Gio.DBusSendMessageFlags.NONE)
                self.app.events.put(("tray", "open"))
                return None
        return message

    def _gtk_main(self):
        try:
            if not Gtk.init_check([])[0]:
                raise RuntimeError("no display for the tray")
            self.setup_bus_filter()
            self.indicator = AppIndicator.Indicator.new(
                "opendisplay-gui", "video-display-symbolic", AppIndicator.IndicatorCategory.APPLICATION_STATUS)
            self.indicator.set_title(tr("OpenDisplay"))
            self.build_menu()
            self.indicator.set_menu(self.menu)
            self.indicator.set_status(AppIndicator.IndicatorStatus.ACTIVE)
            self.available = True
            GLib.timeout_add(200, self.pump)
            Gtk.main()
        except Exception as error:  # no SNI host, no display, or a broken indicator
            self.available = False
            self.app.events.put(("tray", "failed", str(error)))

    def build_menu(self):
        menu = Gtk.Menu()
        prefs = Gtk.MenuItem(label=tr("Preferences"))
        prefs.connect("activate", lambda _item: self.app.events.put(("tray", "prefs")))
        menu.append(prefs)
        menu.append(Gtk.SeparatorMenuItem())

        if getattr(self.app, "rx_engine", None) and self.app.rx_engine.running:
            is_client = bool(getattr(self.app.rx_engine, "active_client", None))
            rx_status = tr("Streaming") if is_client else tr("Listening")
            rx_item = Gtk.MenuItem(label=f"📡 {tr('Receiver')}: {rx_status}")
            rx_item.set_sensitive(False)
            menu.append(rx_item)
            stop_rx = Gtk.MenuItem(label=tr("Stop Receiver"))
            stop_rx.connect("activate", lambda _item: self.app.events.put(("tray", "stop_rx")))
            menu.append(stop_rx)
            menu.append(Gtk.SeparatorMenuItem())
        elif getattr(self.app, "loopback_rx", None) and self.app.loopback_rx.running:
            loop_item = Gtk.MenuItem(label=f"🖥  {tr('This computer (virtual screen)')}: {tr('Streaming')}")
            loop_item.set_sensitive(False)
            menu.append(loop_item)
            disc_item = Gtk.MenuItem(label=tr("Disconnect"))
            disc_item.connect("activate", lambda _item: self.app.events.put(("tray", "disconnect")))
            menu.append(disc_item)
            menu.append(Gtk.SeparatorMenuItem())

        usb_menu = Gtk.Menu()
        self.items = {}
        for label, ctrl, only2 in self.ports:
            item = Gtk.CheckMenuItem(label=self.port_label(label, only2))
            item.set_active(only2)
            item.set_tooltip_text(ctrl)
            handler = item.connect("toggled", self.on_port_toggled, ctrl, label)
            self.items[ctrl] = item, handler, label
            usb_menu.append(item)
        if not self.ports:
            none = Gtk.MenuItem(label=tr("No USB-C ports found"))
            none.set_sensitive(False)
            usb_menu.append(none)
        usb_menu.show_all()
        usb = Gtk.MenuItem(label=tr("USB-C ports"))
        usb.set_submenu(usb_menu)
        menu.append(usb)
        menu.append(Gtk.SeparatorMenuItem())

        open_item = Gtk.MenuItem(label=tr("Open"))
        open_item.connect("activate", lambda _item: self.app.events.put(("tray", "open")))
        menu.append(open_item)
        menu.append(Gtk.SeparatorMenuItem())
        quit_item = Gtk.MenuItem(label=tr("Quit"))
        quit_item.connect("activate", lambda _item: self.app.events.put(("tray", "quit")))
        menu.append(quit_item)
        menu.show_all()
        self.menu = menu

    @staticmethod
    def port_label(label, only2):
        return f"{tr(label)} · {tr('USB 2 only') if only2 else 'USB 3'}"

    def on_port_toggled(self, item, ctrl, label):
        item.set_label(self.port_label(label, item.get_active()))
        self.app.events.put(("tray", "usb2", ctrl, label, item.get_active()))

    def apply_ports(self, state):
        for _label, ctrl, only2 in state:
            item, handler, label = self.items.get(ctrl, (None, None, None))
            if item is None:
                continue
            item.set_label(self.port_label(label, only2))
            if item.get_active() == only2:
                continue
            item.handler_block(handler)
            item.set_active(only2)
            item.handler_unblock(handler)

    def pump(self):
        try:
            while True:
                event = self.queue.get_nowait()
                if event[0] == "ports":
                    self.apply_ports(event[1])
                elif event[0] == "close":
                    if self.indicator:
                        self.indicator.set_status(AppIndicator.IndicatorStatus.PASSIVE)
                    Gtk.main_quit()
                    return False
        except queue.Empty:
            pass
        return True


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        init_language()
        self.colors, self.icons = {}, None
        if THEMED:
            self.colors = apply_theme(self)
            self.icons = Icons(self, px(16), self.colors["foreground"])
        else:
            self.tk.call("tk", "scaling", 2 * 96 / 72)
        self.title(tr("OpenDisplay"))
        self.geometry(f"{px(940)}x{px(640)}")
        self.minsize(px(720), px(480))
        self.conf = load_conf()
        self.events = queue.Queue()
        self.usb_online, self.usb_hist = set(), collections.defaultdict(collections.deque)
        self.wifi_seen, self.scanning = {}, False
        self.order = []
        self.proc, self.log_fh, self.log_pos, self.log_win = None, None, 0, None
        self.status, self.detail, self.via, self.sharing = tr("Not connected"), "", "", ""
        self.stopping = False
        self.closing = False
        self.combos = {}
        self.ports, self.port_state = usb_c_ports(), None
        self.rx_engine = None
        self.loopback_rx = None
        self.pause_discovery = False
        self.tray = Tray(self) if TRAY_OK else None

        self.build()
        self.fill_devices()
        self.show()
        self.rescan()
        threading.Thread(target=self.usb_watch, daemon=True).start()
        self.after(250, self.tick)
        self.protocol("WM_DELETE_WINDOW", self.window_closed)
        if self.tray:
            self.tray.start()

    # ------------------------------------------------------------------ widgets

    def icon(self, name):
        return self.icons.get(name) if self.icons else None

    def style(self, name):
        return name if THEMED else "TLabel"

    def button(self, parent, text, icon, command, style="TButton"):
        return ttk.Button(parent, text=tr(text), image=self.icon(icon), compound="left" if self.icons else "none",
                          command=command, style=style if THEMED else "TButton")

    def section(self, parent, text):
        label = ttk.Label(parent, text=tr(text), style=self.style("Section.TLabel"))
        label.pack(anchor="w", pady=(px(12), px(2)))
        return label

    def note(self, parent, text="", **kw):
        label = ttk.Label(parent, text=tr(text) if text else "", style=self.style("Muted.TLabel"),
                          wraplength=px(600), justify="left")
        label.pack(anchor="w", **kw)
        return label

    def combo(self, parent, key, width=34):
        """Read-only combobox whose entries are (value, label) pairs; choosing one saves conf[key]."""
        var = tk.StringVar()
        box = ttk.Combobox(parent, textvariable=var, state="readonly", width=width)
        box.pack(anchor="w")
        box.bind("<<ComboboxSelected>>", lambda _e: self.pick(key))
        self.combos[key] = (box, var, [])
        return box

    def set_choices(self, key, pairs):
        box, var, _ = self.combos[key]
        current = self.conf.get(key)
        pairs = list(pairs)
        if not any(str(value) == str(current) for value, _ in pairs):
            pairs.append((current, str(current)))
        self.combos[key] = (box, var, pairs)
        box.config(values=[label for _, label in pairs])
        var.set(next(label for value, label in pairs if str(value) == str(current)))

    def pick(self, key):
        box, var, pairs = self.combos[key]
        value = pairs[box.current()][0]
        self.set(key, value)

    def radios(self, parent, key, pairs):
        var = tk.StringVar(value=str(self.conf[key]))
        row = ttk.Frame(parent)
        row.pack(anchor="w")
        for value, label in pairs:
            ttk.Radiobutton(row, text=tr(label), value=str(value), variable=var,
                            command=lambda v=value: self.set(key, v)).pack(anchor="w")
        return var

    def entry(self, parent, key, width=30, fill=None):
        var = tk.StringVar(value=str(self.conf[key]))
        e = ttk.Entry(parent, textvariable=var, width=width)
        e.pack(anchor="w", fill=fill or "none")
        for ev in ("<FocusOut>", "<Return>"):
            e.bind(ev, lambda _e: self.set(key, var.get().strip()))
        return var

    # ------------------------------------------------------------------ layout

    def build(self):
        paned = ttk.PanedWindow(self, orient="horizontal")
        paned.pack(fill="both", expand=True)

        side = ttk.Frame(paned, style="Side.TFrame" if THEMED else "TFrame", padding=px(8))
        paned.add(side, weight=0)
        ttk.Label(side, text=tr("Devices"), style=self.style("AppTitle.TLabel")).pack(anchor="w")
        self.list = ttk.Treeview(side, show="tree", selectmode="browse", height=10)
        self.list.column("#0", width=px(240), stretch=True)
        self.list.pack(fill="both", expand=True, pady=(px(8), 0))
        self.list.tag_configure("offline", foreground=self.colors.get("muted", "gray"))
        self.list.bind("<<TreeviewSelect>>", lambda _e: self.select())
        self.count = ttk.Label(side, style=self.style("SideMuted.TLabel"), wraplength=px(230), justify="left")
        self.count.pack(anchor="w", pady=(px(4), 0))
        self.rescan_b = self.button(side, "Rescan", "refresh", self.rescan)
        self.rescan_b.pack(fill="x", pady=(px(6), 0))
        ttk.Label(side, text=tr("Address (host or host:port)"), style=self.style("SideMuted.TLabel")).pack(
            anchor="w", pady=(px(12), px(2)))
        row = ttk.Frame(side, style="Side.TFrame" if THEMED else "TFrame")
        row.pack(fill="x")
        self.manual = tk.StringVar()
        e = ttk.Entry(row, textvariable=self.manual, width=16)
        e.pack(side="left", fill="x", expand=True)
        e.bind("<Return>", lambda _e: self.add_manual())
        self.button(row, "Add", "plus", self.add_manual).pack(side="left", padx=(px(6), 0))

        main = ttk.Frame(paned, padding=px(12))
        paned.add(main, weight=1)
        head = ttk.Frame(main)
        head.pack(fill="x")
        self.title_l = ttk.Label(head, style=self.style("Title.TLabel"))
        self.title_l.pack(side="left")
        self.state_l = ttk.Label(head)
        self.state_l.pack(side="right")
        self.links_l = ttk.Label(main, style=self.style("Muted.TLabel"))
        self.links_l.pack(anchor="w")

        bar = Flow(main)
        bar.pack(fill="x", pady=(px(10), px(6)))
        self.connect_b = bar.add(self.button(bar, "Connect", "play", self.connect, "Accent.TButton"))
        self.stop_b = bar.add(self.button(bar, "Disconnect", "stop", self.disconnect), px(6))
        bar.add(self.button(bar, "Log", "console", self.show_log), px(6))

        card = ttk.Frame(main, style="Card.TFrame" if THEMED else "TFrame", padding=px(10))
        card.pack(fill="x", pady=(px(4), px(8)))
        self.status_l = ttk.Label(card, style=self.style("Card.TLabel"), font=("", 0, "bold"))
        self.status_l.pack(anchor="w")
        self.detail_l = ttk.Label(card, style=self.style("CardMuted.TLabel"), wraplength=px(620), justify="left")
        self.detail_l.pack(anchor="w")
        self.banner = ttk.Label(main, style=self.style("Error.TLabel"), wraplength=px(620), justify="left")

        self.tabs = ttk.Notebook(main)
        self.tabs.pack(fill="both", expand=True)
        for title, builder in (("Screen", self.build_screen), ("Connection", self.build_connection),
                               ("Video", self.build_video), ("Advanced", self.build_advanced),
                               ("Receiver", self.build_receiver)):
            page = ScrollFrame(self.tabs, padding=px(6))
            self.tabs.add(page, text=tr(title))
            builder(page.inner)
        self.refresh_choices()

    def build_screen(self, t):
        self.section(t, "Sender")
        self.combo(t, "engine", 44)
        self.v_virtual = tk.BooleanVar(value=bool(self.conf["virtual"]))
        self.chk_virtual = ttk.Checkbutton(t, text=tr("Add a screen for the iPad (extend)"), variable=self.v_virtual,
                                           command=lambda: self.set("virtual", bool(self.v_virtual.get())))
        self.chk_virtual.pack(anchor="w", pady=(px(6), 0))
        self.flow_note = self.note(t, pady=(px(2), 0))
        self.v_pencil_hover = tk.BooleanVar(value=bool(self.conf.get("pencil_hover", True)))
        ttk.Checkbutton(t, text=tr("Apple Pencil hover moves the pointer"), variable=self.v_pencil_hover,
                        command=lambda: self.set("pencil_hover", bool(self.v_pencil_hover.get()))).pack(
            anchor="w", pady=(px(6), 0))
        self.virtual_box = ttk.Frame(t)
        self.legacy_res_box = ttk.Frame(self.virtual_box)
        self.section(self.legacy_res_box, "Aspect ratio")
        self.combo(self.legacy_res_box, "vaspect", 24)
        self.section(self.legacy_res_box, "Resolution")
        self.combo(self.legacy_res_box, "vres")
        self.scale_anchor = ttk.Frame(self.virtual_box)
        self.scale_anchor.pack(anchor="w", fill="x")
        self.section(self.scale_anchor, "Interface scale")
        self.combo(self.scale_anchor, "vscale", 14)
        self.section(self.scale_anchor, "Position")
        self.combo(self.scale_anchor, "side", 20)
        self.align_combo = self.combo(self.scale_anchor, "align", 24)
        self.align_combo.pack_configure(pady=(px(4), 0))
        self.note(self.scale_anchor, "You can move it later by dragging it in the Display Manager.", pady=(px(2), 0))
        self.rate_anchor = ttk.Frame(t)
        self.rate_anchor.pack(anchor="w", fill="x")
        self.section(self.rate_anchor, "Refresh rate")
        self.combo(self.rate_anchor, "fps", 14)
        self.ref_box = ttk.Frame(self.rate_anchor)
        self.section(self.ref_box, "Reference screen")
        self.combo(self.ref_box, "reference", 24)
        self.ref_note = self.note(self.ref_box, "The iPad screen goes next to it, and the picker opens on it.")

    def build_connection(self, t):
        self.section(t, "Connection")
        self.v_transport = self.radios(t, "transport", TRANSPORTS)
        self.v_flaky = tk.BooleanVar(value=bool(self.conf["switch_flaky"]))
        ttk.Checkbutton(t, text=tr("Switch to the other connection when one keeps dropping"), variable=self.v_flaky,
                        command=lambda: self.set("switch_flaky", bool(self.v_flaky.get()))).pack(anchor="w", pady=(px(6), 0))
        self.note(t, "On: after a drop it reconnects over the other connection first, and starts on Wi-Fi if USB has "
                     "been flapping. Off: it always retries your first choice first.")
        self.section(t, "If the connection drops")
        self.combo(t, "reconnect", 36)
        self.section(t, "USB")
        self.usb_l = self.note(t)
        self.section(t, "Wi-Fi")
        self.wifi_l = self.note(t)
        if self.ports:
            self.section(t, "USB-C ports")
            self.port_canvas = tk.Canvas(t, width=px(600), height=px(250), highlightthickness=0, borderwidth=0,
                                         background=self.colors.get("background", "white"))
            self.port_canvas.pack(anchor="w", pady=(px(2), px(4)))
            self.note(t, "Click a USB-C port to switch it between USB 3 and USB 2 only. Plugged straight into a normal "
                         "port, the iPad reconnects every few seconds; on a USB 2 only port (or through a USB 2 hub) "
                         "it stays connected.")
            self.port_msg = self.note(t, pady=(px(2), 0))

    def build_video(self, t):
        self.section(t, "Quality")
        self.combo(t, "quality", 26)
        self.custom_box = ttk.Frame(t)
        ttk.Label(self.custom_box, text=tr("Bitrate (Mbit/s)")).pack(anchor="w", pady=(px(4), 0))
        self.v_bitrate = self.entry(self.custom_box, "bitrate", 8)
        self.section(t, "Encoded size")
        self.combo(t, "scale", 10)
        self.note(t, "Lower sizes use less CPU and bandwidth; the iPad scales it up.")
        self.section(t, "Encoder")
        self.v_encoder = self.radios(t, "encoder", ENCODERS)
        self.section(t, "Encoder speed")
        self.combo(t, "preset", 30)

    def build_advanced(self, t):
        self.v_input = tk.BooleanVar(value=bool(self.conf["input"]))
        ttk.Checkbutton(t, text=tr("Touch and Pencil control the pointer"), variable=self.v_input,
                        command=lambda: self.set("input", bool(self.v_input.get()))).pack(anchor="w", pady=(px(6), 0))
        self.section(t, "Extra arguments")
        self.v_args = self.entry(t, "args", fill="x")
        self.section(t, "Command")
        self.cmd = ttk.Entry(t, state="readonly")
        self.cmd.pack(fill="x")
        row = ttk.Frame(t)
        row.pack(anchor="w", pady=(px(6), 0))
        self.button(row, "Copy", "copy", self.copy_command).pack(side="left")
        self.button(row, "Reset settings", "restore", self.reset).pack(side="left", padx=(px(6), 0))

    def build_receiver(self, t):
        self.section(t, "Act as an external display for another computer on your network.")
        self.note(t, "No hardware H.264 decoding needed (runs smoothly via CPU / mpv).", pady=(px(2), px(8)))

        rx_card = ttk.Frame(t, style="Card.TFrame" if THEMED else "TFrame", padding=px(10))
        rx_card.pack(fill="x", pady=(px(4), px(8)))
        self.rx_status_l = ttk.Label(rx_card, style=self.style("Card.TLabel"), font=("", 0, "bold"),
                                     text=tr("Receiver is stopped."))
        self.rx_status_l.pack(anchor="w")
        self.rx_detail_l = ttk.Label(rx_card, style=self.style("CardMuted.TLabel"), wraplength=px(620),
                                     justify="left", text="")
        self.rx_detail_l.pack(anchor="w")

        bar = Flow(t)
        bar.pack(fill="x", pady=(px(6), px(10)))
        self.rx_start_b = bar.add(self.button(bar, "Start Receiver", "play", self.start_receiver, "Accent.TButton"))
        self.rx_stop_b = bar.add(self.button(bar, "Stop Receiver", "stop", self.stop_receiver), px(6))
        self.rx_stop_b.config(state="disabled")

        self.section(t, "Advertised device name")
        self.v_rx_name = tk.StringVar(value=self.conf.get("rx_name") or f"{socket.gethostname()} (OpenDisplay)")
        e_name = ttk.Entry(t, textvariable=self.v_rx_name, width=28)
        e_name.pack(anchor="w", pady=(px(2), px(6)))
        e_name.bind("<FocusOut>", lambda _e: self.set("rx_name", self.v_rx_name.get().strip()))

        self.section(t, "Port")
        self.v_rx_port = tk.StringVar(value=str(self.conf.get("rx_port") or 9000))
        e_port = ttk.Entry(t, textvariable=self.v_rx_port, width=12)
        e_port.pack(anchor="w", pady=(px(2), px(6)))
        e_port.bind("<FocusOut>", lambda _e: self._save_rx_port())

        self.v_rx_fullscreen = tk.BooleanVar(value=bool(self.conf.get("rx_fullscreen", False)))
        ttk.Checkbutton(t, text=tr("Open in fullscreen"), variable=self.v_rx_fullscreen,
                        command=lambda: self.set("rx_fullscreen", bool(self.v_rx_fullscreen.get()))).pack(
            anchor="w", pady=(px(6), px(6)))

        self.section(t, "Reported aspect ratio")
        self.combo(t, "rx_aspect", 24)

        self.section(t, "Reported resolution")
        self.combo(t, "rx_res")

        self.section(t, "Refresh rate")
        self.combo(t, "rx_fps", 14)

    def _save_rx_port(self):
        try:
            port = int(self.v_rx_port.get().strip())
            if 1 <= port <= 65535:
                self.set("rx_port", port)
        except ValueError:
            self.v_rx_port.set(str(self.conf.get("rx_port") or 9000))

    def start_receiver(self):
        if self.rx_engine and self.rx_engine.running:
            return
        if self.running():
            self.disconnect()

        self.pause_discovery = True

        name = self.v_rx_name.get().strip() or f"{socket.gethostname()} (OpenDisplay)"
        try:
            port = int(self.v_rx_port.get().strip())
        except ValueError:
            port = 9000

        res = self.conf.get("rx_res")
        if res:
            try:
                rw, rh = (int(x) for x in res.split("x"))
            except ValueError:
                rw, rh, _ = detect_screen_info() if detect_screen_info else (1920, 1080, 1.0)
        else:
            rw, rh, _ = detect_screen_info() if detect_screen_info else (1920, 1080, 1.0)

        fps = int(self.conf.get("rx_fps") or 60)
        fullscreen = bool(self.conf.get("rx_fullscreen", False))

        if not ReceiverEngine:
            self.rx_status_l.config(text=tr("Error"), foreground=self.colors.get("error", "red") if self.colors else "red")
            self.rx_detail_l.config(text="receiver.py could not be loaded")
            self.pause_discovery = False
            return

        self.rx_engine = ReceiverEngine(
            name=name,
            port=port,
            width=rw,
            height=rh,
            scale=1.0,
            fullscreen=fullscreen,
            fps=fps,
            on_state=self._on_rx_state,
        )
        ok, msg = self.rx_engine.start()
        if not ok:
            self.rx_status_l.config(text=tr("Error"), foreground=self.colors.get("error", "red") if self.colors else "red")
            self.rx_detail_l.config(text=msg)
            self.pause_discovery = False
            return

        self.rx_start_b.config(state="disabled")
        self.rx_stop_b.config(state="normal")
        self.rx_status_l.config(text=tr("Receiver listening on port {} as '{}'").format(port, name),
                                foreground=self.colors.get("accent", "") if self.colors else "")
        self.rx_detail_l.config(text=tr("Ready to receive connections"))
        if self.tray:
            self.tray.push()

    def stop_receiver(self):
        if self.rx_engine:
            self.rx_engine.stop()
            self.rx_engine = None
        self.pause_discovery = False
        self.rx_start_b.config(state="normal")
        self.rx_stop_b.config(state="disabled")
        self.rx_status_l.config(text=tr("Receiver is stopped."), foreground="")
        self.rx_detail_l.config(text="")
        if self.tray:
            self.tray.push()

    def _on_rx_state(self, state: str, detail: str):
        self.events.put(("rx_state", state, detail))

    def _on_loopback_rx_state(self, state: str, detail: str):
        self.events.put(("loopback_rx_state", state, detail))

    # ------------------------------------------------------------------ settings

    def device(self):
        dev_id = self.conf.get("device")
        if dev_id == "__self__" or not dev_id or (dev_id and ("pantalla virtual" in str(dev_id).lower() or ":9010" in str(dev_id))):
            det_w, det_h, _ = detect_screen_info() if detect_screen_info else (1920, 1080, 1.0)
            return {
                "name": tr("This computer (virtual screen)"),
                "wifi": "127.0.0.1:9010",
                "loopback": True,
                "native": f"{det_w}x{det_h}",
            }
        return self.conf["devices"].get(dev_id)

    def refresh_choices(self):
        self.set_choices("engine", [(v, tr(label)) for v, label in ENGINES])
        vaspect = self.conf.get("vaspect") or "ipad"
        self.set_choices("vaspect", [(v, tr(label)) for v, label in ASPECTS])

        native = (self.device() or {}).get("native")
        ratio = ASPECT_RATIOS.get(vaspect)
        if ratio is None:
            if native:
                w, h = (int(n) for n in native.split("x"))
                sizes = [("", tr("Same as the iPad ({})").format(native.replace("x", "×")))]
                for pct in (90, 80, 75, 67, 50):
                    size = f"{even(w * pct / 100)}x{even(h * pct / 100)}"
                    sizes.append((size, f"{size.replace('x', '×')}  ({pct}%)"))
            else:
                sizes = [("", tr("Same as the iPad"))] + [(s, s.replace("x", "×")) for s in COMMON_SIZES]
        else:
            num, den = ratio
            ref_size = native or (COMMON_SIZES[1] if len(COMMON_SIZES) > 1 else "2420x1668")
            rw, rh = (int(n) for n in ref_size.split("x"))
            if (num / den) >= (rw / rh):
                fit_w = rw
                fit_h = even(rw * den / num)
            else:
                fit_h = rh
                fit_w = even(rh * num / den)
            fit_str = f"{fit_w}x{fit_h}"
            label = tr("Best fit for iPad ({})").format(fit_str.replace("x", "×")) if native else tr("Best fit for iPad")
            sizes = [("", label)]
            std_sizes = COMMON_ASPECT_SIZES.get(vaspect, [])
            for s in std_sizes:
                sizes.append((s, s.replace("x", "×")))
            for pct in (75, 50):
                pct_size = f"{even(fit_w * pct / 100)}x{even(fit_h * pct / 100)}"
                if pct_size not in std_sizes and pct_size != fit_str:
                    sizes.append((pct_size, f"{pct_size.replace('x', '×')}  ({pct}%)"))

        self.set_choices("vres", sizes)
        self.set_choices("vscale", [(s, tr("Auto") if not s else f"{s}×") for s in VSCALES])
        self.set_choices("side", [(v, tr(label)) for v, label in SIDES])
        vertical = self.conf["side"] in ("top", "bottom")
        aligns = ALIGNS_V if vertical else ALIGNS_H
        if self.conf["align"] not in [v for v, _ in aligns]:
            self.conf["align"] = "right" if vertical else "bottom"
        self.set_choices("align", [(v, tr(label)) for v, label in aligns])
        self.set_choices("fps", [(r, f"{r} Hz") for r in RATES])
        screens = [m["name"] for m in hypr_monitors() if not m["name"].startswith(("OpenDisplay-", "od-"))]
        self.set_choices("reference", [("", tr("Focused screen"))] + [(s, s) for s in screens])
        self.set_choices("reconnect", [(s, tr("Keep the screen and retry for {} s").format(s) if s else tr("Stop"))
                                       for s in RECONNECTS])
        self.set_choices("quality", [(v, tr(label)) for v, label, _ in QUALITIES])
        self.set_choices("scale", [(s, f"{s}%") for s in SIZES])
        self.set_choices("preset", [(v, tr(label)) for v, label in PRESETS])

        if "rx_aspect" in self.combos:
            rx_aspect = self.conf.get("rx_aspect") or "16:9"
            self.set_choices("rx_aspect", [(v, tr(label)) for v, label in ASPECTS])
            rx_sizes = COMMON_ASPECT_SIZES.get(rx_aspect, COMMON_SIZES)
            self.set_choices("rx_res", [(s, s.replace("x", "×")) for s in rx_sizes])
            self.set_choices("rx_fps", [(f, f"{f} Hz") for f in (30, 60, 120)])

    def set(self, key, value):
        if key in ("fps", "scale", "reconnect", "rx_fps", "rx_port"):
            try:
                value = int(value)
            except (TypeError, ValueError):
                pass
        if key == "bitrate":
            try:
                value = max(1.0, float(value))
            except (TypeError, ValueError):
                value = DEFAULTS["bitrate"]
        if key == "quality" and value != "custom":
            self.conf["bitrate"] = next(m for v, _, m in QUALITIES if v == value)
            self.v_bitrate.set(str(self.conf["bitrate"]))
        self.conf[key] = value
        save_conf(self.conf)
        if key in ("side", "vaspect", "rx_aspect"):
            if key == "vaspect":
                self.conf["vres"] = ""
            elif key == "rx_aspect":
                self.conf["rx_res"] = ""
            self.refresh_choices()
        self.show()

    def reset(self):
        keep = {k: self.conf[k] for k in ("device", "devices")}
        self.conf = {**json.loads(json.dumps(DEFAULTS)), **keep}
        save_conf(self.conf)
        self.v_virtual.set(self.conf["virtual"])
        self.v_transport.set(self.conf["transport"])
        self.v_flaky.set(self.conf["switch_flaky"])
        self.v_encoder.set(self.conf["encoder"])
        self.v_input.set(self.conf["input"])
        self.v_pencil_hover.set(self.conf["pencil_hover"])
        self.v_args.set("")
        self.v_bitrate.set(str(self.conf["bitrate"]))
        self.refresh_choices()
        self.show()

    # ------------------------------------------------------------------ devices

    def usb_watch(self):
        """Background: poll usbmuxd every 3 s, so the sidebar and the USB health line stay current."""
        known = {}
        while True:
            if not getattr(self, "pause_discovery", False):
                udids = usb_udids()
                for udid in udids - known.keys():
                    known[udid] = usb_name(udid)
                self.events.put(("usb", udids, {u: known[u] for u in udids}, time.time()))
            time.sleep(3)

    def rescan(self):
        if self.scanning or getattr(self, "pause_discovery", False):
            return
        self.scanning = True
        self.rescan_b.config(state="disabled")
        self.count.config(text=tr("Scanning…"))
        threading.Thread(target=lambda: self.events.put(("wifi", scan_wifi())), daemon=True).start()

    def add_manual(self):
        addr = self.manual.get().strip()
        if not addr:
            return
        dev_id = f"wifi:{addr}"
        self.conf["devices"].setdefault(dev_id, {"name": addr, "wifi_name": addr})["wifi"] = addr
        self.conf["device"] = dev_id
        self.manual.set("")
        self.merge()
        self.fill_devices()

    def on_usb(self, udids, names, now):
        self.draw_ports()
        devices = self.conf["devices"]
        for udid in udids:
            dev = devices.setdefault(udid, {"udid": udid})
            dev["name"] = names.get(udid) or dev.get("name") or "iPad"
        for udid in udids ^ self.usb_online:
            self.usb_hist[udid].append(now)
        for hist in self.usb_hist.values():
            while hist and now - hist[0] > USB_FLAP_WINDOW:
                hist.popleft()
        changed = udids != self.usb_online
        self.usb_online = udids
        if changed:
            self.merge()
            self.fill_devices()
        self.show()

    def on_wifi(self, found):
        self.scanning = False
        self.rescan_b.config(state="normal")
        devices = self.conf["devices"]
        # Prune any loopback / self-published entries from devices
        stale = [i for i, d in list(devices.items())
                 if i.startswith("wifi:Este equipo")
                 or ":9010" in str(d.get("wifi", ""))
                 or "pantalla virtual" in str(d.get("name", "")).lower()
                 or "pantalla virtual" in str(d.get("wifi_name", "")).lower()]
        for s in stale:
            devices.pop(s, None)

        self.wifi_seen = {}
        for addr, name, host in found:
            addr_ip, _, addr_port = addr.partition(":")
            if (
                addr_port in ("9010", str(getattr(self, "rx_engine", None) and self.rx_engine.port))
                or "pantalla virtual" in (name or "").lower()
                or "this computer" in (name or "").lower()
                or "(opendisplay)" in (name or "").lower()
                or (socket.gethostname().lower() in (name or "").lower())
            ):
                continue
            dev_id = next((i for i, d in devices.items() if d.get("wifi_name") == name), None)
            dev_id = dev_id or next((i for i, d in devices.items() if d.get("udid") and not d.get("wifi")
                                     and same_name(d.get("name"), host)), f"wifi:{name}")
            dev = devices.setdefault(dev_id, {"name": name})
            dev.update(wifi_name=name, wifi=addr, wifi_seen=time.strftime("%H:%M"))
            self.wifi_seen[dev_id] = addr
        self.merge()
        self.fill_devices()

    def merge(self):
        """One iPad over USB and Wi-Fi is one device. Bonjour and USB names differ ("iPad" vs "iPad de Mateo"),
        so pair them when there is exactly one unpaired device of each kind, and remember the pairing."""
        devices = self.conf["devices"]
        usb_only = [i for i, d in devices.items() if d.get("udid") and not d.get("wifi")]
        wifi_only = [i for i, d in devices.items() if not d.get("udid") and d.get("wifi")]
        if len(usb_only) == 1 and len(wifi_only) == 1:
            usb, wifi = devices[usb_only[0]], devices.pop(wifi_only[0])
            usb.update({k: v for k, v in wifi.items() if k in ("wifi", "wifi_name", "wifi_seen", "native")
                        and not usb.get(k)})
            if wifi_only[0] in self.wifi_seen:
                self.wifi_seen[usb_only[0]] = self.wifi_seen.pop(wifi_only[0])
            if self.conf.get("device") == wifi_only[0]:
                self.conf["device"] = usb_only[0]
        if self.conf.get("device") != "__self__" and self.conf.get("device") not in devices and devices:
            self.conf["device"] = next(iter(devices))
        save_conf(self.conf)

    def links(self, dev_id):
        if dev_id == "__self__":
            return [tr("Local")]
        dev = self.conf["devices"].get(dev_id, {})
        out = []
        if dev.get("udid") in self.usb_online:
            out.append(tr("USB"))
        if dev_id in self.wifi_seen:
            out.append(tr("Wi-Fi"))
        return out

    def fill_devices(self):
        self.order = ["__self__"] + list(self.conf["devices"])
        self.list.delete(*self.list.get_children())
        for n, dev_id in enumerate(self.order):
            if dev_id == "__self__":
                text = f"  🖥  {tr('This computer (virtual screen)')}  ·  {tr('Local')}"
                self.list.insert("", "end", iid=str(n), text=text, tags=())
            else:
                dev = self.conf["devices"][dev_id]
                links = self.links(dev_id)
                text = f"  {dev.get('name', 'iPad')}  ·  {' + '.join(links) if links else tr('offline')}"
                self.list.insert("", "end", iid=str(n), text=text, tags=() if links else ("offline",))
        if self.conf.get("device") in self.order:
            self.list.selection_set(str(self.order.index(self.conf["device"])))
        elif self.order:
            self.conf["device"] = self.order[0]
            self.list.selection_set("0")
        if not self.scanning:
            self.count.config(text="")

    def select(self):
        sel = self.list.selection()
        if sel and self.order and self.order[int(sel[0])] != self.conf.get("device"):
            self.conf["device"] = self.order[int(sel[0])]
            save_conf(self.conf)
            self.refresh_choices()
            self.show()

    # ------------------------------------------------------------------ USB-C port map

    def draw_ports(self, force=False):
        if not self.ports:
            return
        usb2 = usb2_only_ports()
        state = [(label, ctrl, ctrl in usb2, tuple(port_devices(ctrl))) for label, ctrl in self.ports]
        if state == self.port_state and not force:
            return
        self.port_state = state
        if self.tray:
            self.tray.set_ports(state)
        c, cv = self.colors, self.port_canvas
        fg = c.get("foreground", "black")
        muted = c.get("dark_foreground", "gray")
        accent = c.get("accent", "blue")
        body_fill = c.get("lighter_background", "#eee")
        cv.delete("all")
        w, h = int(cv.cget("width")), int(cv.cget("height"))
        x0, x1, y0, y1 = w * 0.36, w * 0.64, px(22), h - px(22)
        cv.create_text((x0 + x1) / 2, y0 - px(11), text=tr("Back (hinge)"), fill=muted, font=("", 9))
        cv.create_text((x0 + x1) / 2, y1 + px(11), text=tr("Front"), fill=muted, font=("", 9))
        cv.create_rectangle(x0, y0, x1, y1, fill=body_fill, outline=muted, width=2)
        cv.create_rectangle(x0 + px(10), y0 + px(12), x1 - px(10), y0 + (y1 - y0) * 0.55, outline=muted, dash=(2, 3))
        cv.create_rectangle((x0 + x1) / 2 - px(26), y0 + (y1 - y0) * 0.64, (x0 + x1) / 2 + px(26), y1 - px(10),
                            outline=muted, dash=(2, 3))

        def place(side, frac):
            return (x0 if side == "left" else x1), y0 + (y1 - y0) * frac

        for side, frac, name in OTHER_PORTS:
            x, y = place(side, frac)
            dx = -1 if side == "left" else 1
            cv.create_rectangle(x, y - px(5), x + dx * px(8), y + px(5), fill=muted, outline="")
            cv.create_text(x + dx * px(14), y, text=name, anchor="e" if dx < 0 else "w", fill=muted, font=("", 9))
        for label, ctrl, only2, devices in state:
            side, frac = PORT_PLACES.get(label, ("right", 0.95))
            x, y = place(side, frac)
            dx = -1 if side == "left" else 1
            tag = f"port:{ctrl}"
            cv.create_rectangle(x, y - px(9), x + dx * px(14), y + px(9), fill=accent if only2 else body_fill,
                                outline=accent if only2 else fg, width=2, tags=(tag,))
            mode = tr("USB 2 only") if only2 else "USB 3"
            shown = ", ".join(devices[:3]) if devices else tr("empty")
            cv.create_text(x + dx * px(22), y - px(8), text=f"{tr(label)}  ·  {mode}", anchor="e" if dx < 0 else "w",
                           fill=accent if only2 else fg, font=("", 10, "bold"), tags=(tag,))
            cv.create_text(x + dx * px(22), y + px(9), text=shown, anchor="e" if dx < 0 else "w",
                           fill=accent if "iPad" in devices else muted, font=("", 9), tags=(tag,))
            cv.tag_bind(tag, "<Button-1>", lambda _e, ctl=ctrl, lbl=label, on=not only2: self.toggle_usb2(ctl, lbl, on))
            cv.tag_bind(tag, "<Enter>", lambda _e: cv.config(cursor="hand2"))
            cv.tag_bind(tag, "<Leave>", lambda _e: cv.config(cursor=""))

    def toggle_usb2(self, controller, label, on):
        if not USB2_HELPER.exists():
            self.port_msg.config(text=tr("Install the port helper first:") + f"  {USB2_INSTALL}")
            if self.tray:
                usb2 = usb2_only_ports()
                self.tray.set_ports([(lbl, ctrl, ctrl in usb2, ()) for lbl, ctrl in self.ports])
            return

        def work():
            r = run(["pkexec", str(USB2_HELPER), controller, "on" if on else "off"], 30)
            ok = r is not None and r.returncode == 0
            err = "" if ok else ((r.stderr or r.stdout).strip() if r else "pkexec failed")
            self.events.put(("usb2", label, on, ok, err))
        threading.Thread(target=work, daemon=True).start()

    def on_usb2(self, label, on, ok, err):
        if ok:
            self.port_msg.config(text=(tr("{} now runs at USB 2 only.") if on else tr("{} is back to USB 3.")).format(tr(label)))
        else:
            self.port_msg.config(text=tr("Could not change the port: {}").format(err))
        self.draw_ports(force=True)

    # ------------------------------------------------------------------ command

    def use_upstream(self):
        dev = self.device() or {}
        return (self.conf.get("engine", "upstream") == "upstream"
                and bool(self.conf["virtual"])
                and not dev.get("loopback"))

    def upstream_position(self, reference=None):
        """Compute exact x,y next to the reference monitor (honouring side + align) when known,
        falling back to auto-right/left/up/down."""
        c, dev = self.conf, self.device() or {}
        side = c.get("side", "right")
        align = c.get("align", "bottom")
        fallback = OD_POSITIONS.get(side, "auto-right")
        native = dev.get("native") or ""
        if "x" not in native:
            return fallback
        try:
            pw, ph = (int(n) for n in native.split("x"))
            vscale = float(c["vscale"]) if c.get("vscale") else 2.0
            vw, vh = int(round(pw / vscale)), int(round(ph / vscale))
        except (ValueError, ZeroDivisionError):
            return fallback
        monitors = [m for m in hypr_monitors()
                    if not m["name"].startswith(("OpenDisplay-", "od-"))]
        if not monitors:
            return fallback
        ref_name = reference if reference is not None else c.get("reference")
        ref = next((m for m in monitors if m["name"] == ref_name), None) if ref_name else None
        ref = ref or next((m for m in monitors if m.get("focused")), monitors[0])
        rscale = float(ref.get("scale") or 1.0)
        rw, rh = int(round(ref["width"] / rscale)), int(round(ref["height"] / rscale))
        rx, ry = int(ref.get("x", 0)), int(ref.get("y", 0))
        if side in ("left", "right"):
            x = rx - vw if side == "left" else rx + rw
            if align == "bottom":
                y = ry + rh - vh
            elif align == "center":
                y = ry + (rh - vh) // 2
            else:
                y = ry
        else:
            y = ry - vh if side == "top" else ry + rh
            if align == "right":
                x = rx + rw - vw
            elif align == "center":
                x = rx + (rw - vw) // 2
            else:
                x = rx
        return f"{x},{y}"

    def command(self, reference=None):
        c, dev = self.conf, self.device() or {}
        if self.use_upstream():
            cmd = [str(OD_SENDER), "run"]
            udid = dev.get("udid") if self.usb_present(dev.get("udid")) else None
            wifi = self.wifi_seen.get(c["device"]) or dev.get("wifi")
            flaky_usb = c["switch_flaky"] and udid and len(self.usb_hist.get(udid, ())) >= 4
            wifi_first = wifi and (c["transport"] == "auto_wifi" or (c["transport"] == "auto" and flaky_usb))
            if c["transport"] == "wifi" or wifi_first or (c["transport"] in ("auto", "auto_wifi") and not udid):
                target = wifi or dev.get("wifi_name") or dev.get("name") or ""
                if target:
                    cmd += ["--to", target]
            else:
                cmd += ["--to", f"usb:{dev['udid']}"] if dev.get("udid") else ["--usb"]
            cmd += ["--position", self.upstream_position(reference)]
            cmd += ["--scale", c["vscale"] if c["vscale"] else "passthrough"]
            cmd += ["--max-fps", str(c["fps"])]
            cmd += ["--bitrate-mbps", f"{float(c['bitrate']):g}"]
            if not c["reconnect"]:
                cmd.append("--no-reconnect")
            if not c.get("pencil_hover", True):
                cmd.append("--no-pencil-hover")
            try:
                cmd += shlex.split(c["args"])
            except ValueError:
                pass
            return cmd
        cmd = [str(CLI), "--mode", "extend" if c["virtual"] else "mirror", "--fps", str(c["fps"]),
               "--encoder", c["encoder"], "--preset", c["preset"]]
        if dev.get("loopback"):
            cmd += ["--transport", "wifi", "--host", "127.0.0.1", "--port", "9010", "--reconnect", "5"]
        else:
            udid = dev.get("udid") if self.usb_present(dev.get("udid")) else None
            wifi = self.wifi_seen.get(c["device"]) or dev.get("wifi")
            host, _, port = (wifi or "").partition(":")
            flaky_usb = c["switch_flaky"] and udid and len(self.usb_hist.get(udid, ())) >= 4
            wifi_first = wifi and (c["transport"] == "auto_wifi" or (c["transport"] == "auto" and flaky_usb))
            if c["transport"] == "wifi" or wifi_first or (c["transport"] in ("auto", "auto_wifi") and not udid):
                cmd += ["--transport", "wifi", "--host", host] + (["--port", port] if port else [])
                if wifi_first and dev.get("udid"):
                    cmd += ["--fallback-udid", dev["udid"]]
            else:
                cmd += ["--transport", "usb"] + (["--udid", dev["udid"]] if dev.get("udid") else [])
                if c["transport"] in ("auto", "auto_wifi") and wifi:
                    cmd += ["--fallback-host", wifi]
            if c["reconnect"]:
                cmd += ["--reconnect", str(c["reconnect"])]
                if not c["switch_flaky"] and c["transport"] in ("auto", "auto_wifi"):
                    cmd.append("--prefer-primary")
        reference = reference if reference is not None else c["reference"]
        if reference:
            cmd += ["--reference-monitor", reference]
        if c["virtual"]:
            cmd += ["--extend-to", c["side"], "--align-to", c["align"]]
            if c.get("vaspect") and c["vaspect"] != "ipad":
                cmd += ["--aspect-ratio", c["vaspect"]]
            if c["vres"]:
                cmd += ["--virtual-resolution", c["vres"]]
            if c["vscale"]:
                cmd += ["--display-scale", c["vscale"]]
        cmd += ["--bitrate", str(int(float(c["bitrate"]) * 1_000_000))]
        if int(c["scale"]) != 100:
            cmd += ["--scale", f"{int(c['scale']) / 100:g}"]
        if not c["input"]:
            cmd.append("--no-input")
        if not c.get("pencil_hover", True):
            cmd.append("--no-pencil-hover")
        try:
            cmd += shlex.split(c["args"])
        except ValueError:
            pass
        return cmd

    def usb_present(self, udid):
        """Plugged in now, or seen within the last two minutes: a link that drops comes back within seconds, and the
        sender waits for it (its own retries cover the gap)."""
        return bool(udid) and (udid in self.usb_online or bool(self.usb_hist.get(udid)))

    def copy_command(self):
        self.clipboard_clear()
        self.clipboard_append(" ".join(shlex.quote(a) for a in self.command()))
        self.detail_l.config(text=tr("Copied."))

    # ------------------------------------------------------------------ view

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def show(self):
        dev = self.device()
        dev_id = self.conf.get("device")
        self.title_l.config(text=dev.get("name", "iPad") if dev else tr("OpenDisplay"))
        links = self.links(dev_id) if dev else []
        self.links_l.config(text="  ·  ".join(links) if links else (tr("offline") if dev else ""))
        running = self.running()
        self.connect_b.config(state="disabled" if running or self.stopping else "normal")
        self.stop_b.config(state="normal" if running and not self.stopping else "disabled")
        self.state_l.config(text=("● " if running else "○ ") + (tr("Streaming") if running else tr("Not connected")),
                            foreground=self.colors.get("accent", "") if running and self.colors else "")
        self.status_l.config(text=self.status + (f"  ·  {self.via}" if self.via and running else ""))
        self.detail_l.config(text=self.detail)
        upstream = self.use_upstream()
        if upstream and not OD_SENDER.exists():
            self.banner.config(text=f"{OD_SENDER} not found. Install od-sender or switch Sender to Legacy.")
            self.banner.pack(anchor="w", before=self.tabs, pady=(0, px(6)))
        elif not upstream and not CLI.exists():
            self.banner.config(text=f"{CLI} not found. Build it: cmake -S Linux -B build/linux && cmake --build build/linux")
            self.banner.pack(anchor="w", before=self.tabs, pady=(0, px(6)))
        else:
            self.banner.pack_forget()

        virtual = bool(self.conf["virtual"])
        if dev and dev.get("loopback"):
            if hasattr(self, "chk_virtual"):
                self.chk_virtual.config(text=tr("Add a virtual screen (extend)"))
            if hasattr(self, "ref_note"):
                self.ref_note.config(text=tr("The virtual screen goes next to it, and the picker opens on it."))
            self.flow_note.config(text=tr("Connect opens the screen picker. Pick the virtual screen to stream to this window, "
                                          "or any other screen to mirror it.") if virtual else
                                  tr("Connect opens the screen picker: pick the screen to mirror in this window."))
        else:
            if hasattr(self, "chk_virtual"):
                self.chk_virtual.config(text=tr("Add a screen for the iPad (extend)"))
            if hasattr(self, "ref_note"):
                self.ref_note.config(text=tr("The iPad screen goes next to it, and the picker opens on it."))
            if upstream:
                self.flow_note.config(text=tr("Connect extends your desktop straight onto the iPad (no screen picker, auto-rotates)."))
            elif not virtual and self.conf.get("engine", "upstream") == "upstream":
                self.flow_note.config(text=tr("Mirror mode uses the legacy sender.") + " " +
                                      tr("Connect opens the screen picker: pick the screen to mirror on the iPad."))
            else:
                self.flow_note.config(text=tr("Connect opens the screen picker. Pick the iPad screen to extend your desktop, "
                                              "or any other screen to mirror it.") if virtual else
                                      tr("Connect opens the screen picker: pick the screen to mirror on the iPad."))
        if virtual:
            self.virtual_box.pack(anchor="w", fill="x", before=self.rate_anchor)
            if upstream:
                self.legacy_res_box.pack_forget()
            else:
                self.legacy_res_box.pack(anchor="w", fill="x", before=self.scale_anchor)
            self.align_combo.pack(anchor="w", pady=(px(4), 0))
            self.ref_box.pack(anchor="w", fill="x")
        else:
            self.virtual_box.pack_forget()
            self.ref_box.pack(anchor="w", fill="x")
        if self.conf["quality"] == "custom":
            self.custom_box.pack(anchor="w", after=self.combos["quality"][0])
        else:
            self.custom_box.pack_forget()

        if dev and dev.get("loopback"):
            self.usb_l.config(text=tr("Not applicable (Local)"), style=self.style("Muted.TLabel"))
            self.wifi_l.config(text=f"127.0.0.1:9010  ·  {tr('Local loopback')}")
        else:
            udid = (dev or {}).get("udid")
            if udid:
                flaps = len(self.usb_hist.get(udid, ()))  # each drop and each return counts
                state = tr("connected") if udid in self.usb_online else tr("not connected")
                text = f"{state}  ·  {udid}"
                if flaps >= 4:
                    text += "\n" + tr("USB keeps dropping ({} times in the last 2 minutes): switch its port to USB 2 only "
                                      "below, or use a USB 2 hub.").format(flaps)
                self.usb_l.config(text=text, style=self.style("Error.TLabel" if flaps >= 4 else "Muted.TLabel"))
            else:
                self.usb_l.config(text=tr("not seen yet"), style=self.style("Muted.TLabel"))
            wifi = self.wifi_seen.get(dev_id) or (dev or {}).get("wifi")
            if wifi:
                seen = tr("connected") if dev_id in self.wifi_seen else tr("last seen at {}").format(dev.get("wifi_seen", "?"))
                self.wifi_l.config(text=f"{wifi}  ·  {seen}")
            else:
                self.wifi_l.config(text=tr("not seen yet"))

        self.cmd.config(state="normal")
        self.cmd.delete(0, "end")
        self.cmd.insert(0, " ".join(shlex.quote(a) for a in self.command()))
        self.cmd.config(state="readonly")

    # ------------------------------------------------------------------ run

    def connect(self):
        if self.running() or self.stopping:
            return
        if self.rx_engine and self.rx_engine.running:
            self.stop_receiver()

        dev, dev_id = self.device(), self.conf.get("device")
        if not dev:
            self.detail = tr("Select a device first.")
            return self.show()

        if dev.get("loopback"):
            if not ReceiverEngine:
                self.detail = "receiver.py is required for local virtual screen"
                return self.show()
            if self.loopback_rx:
                self.loopback_rx.on_state = None
                self.loopback_rx.stop()
                self.loopback_rx = None
            rx_w, rx_h = 1920, 1080
            if self.conf.get("vres"):
                try:
                    rx_w, rx_h = (int(x) for x in self.conf["vres"].split("x"))
                except ValueError:
                    pass
            elif dev.get("native"):
                try:
                    rx_w, rx_h = (int(x) for x in dev["native"].split("x"))
                except ValueError:
                    pass
            fps = min(60, int(self.conf.get("fps") or 60))
            self.loopback_rx = ReceiverEngine(
                name=tr("This computer (virtual screen)"),
                port=9010,
                width=rx_w,
                height=rx_h,
                scale=float(self.conf.get("vscale") or 1.0),
                fullscreen=False,
                fps=fps,
                publish_mdns=False,
                on_state=self._on_loopback_rx_state,
            )
            success, msg = self.loopback_rx.start()
            if not success:
                self.detail = msg
                return self.show()
            time.sleep(0.15)
        else:
            usb_ok = self.usb_present(dev.get("udid"))
            wifi_ok = bool(self.wifi_seen.get(dev_id) or dev.get("wifi"))
            transport = self.conf["transport"]
            if not (usb_ok or wifi_ok) or (transport == "usb" and not usb_ok) or (transport == "wifi" and not wifi_ok):
                self.detail = {"usb": tr("This iPad is not connected over USB right now."),
                               "wifi": tr("No Wi-Fi address for this iPad yet: open OpenDisplay on it and press Rescan."),
                               }.get(transport, tr("This iPad is not reachable over USB or Wi-Fi right now."))
                return self.show()

        reference = self.conf["reference"]
        if not reference:
            focused = [m["name"] for m in hypr_monitors() if m.get("focused") and not m["name"].startswith(("OpenDisplay-", "od-"))]
            reference = focused[0] if focused else ""
        cleanup_outputs()
        self.log_fh = open(LOG, "w")
        self.log_pos = 0
        self.proc = subprocess.Popen(self.command(reference), stdout=self.log_fh, stderr=subprocess.STDOUT,
                                     start_new_session=True)
        self.status, self.detail, self.via, self.sharing = tr("Connecting…"), "", "", ""
        self.show()

    def disconnect(self):
        if not self.running() or self.stopping:
            return
        self.stopping = True
        self.status = tr("Disconnecting…")
        self.show()
        proc = self.proc

        def stop():
            try:
                os.killpg(proc.pid, signal.SIGTERM)
                proc.wait(timeout=6)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait(timeout=3)
                except (OSError, subprocess.TimeoutExpired):
                    pass
            cleanup_outputs()
            if self.loopback_rx:
                self.loopback_rx.on_state = None
                self.loopback_rx.stop()
                self.loopback_rx = None
            self.events.put(("stopped",))
        threading.Thread(target=stop, daemon=True).start()

    def finished(self, message):
        if self.log_fh:
            self.log_fh.close()
            self.log_fh = None
        self.proc, self.stopping = None, False
        if self.loopback_rx:
            self.loopback_rx.on_state = None
            self.loopback_rx.stop()
            self.loopback_rx = None
        self.read_log()
        self.status, self.via = message, ""
        threading.Thread(target=cleanup_outputs, daemon=True).start()
        self.show()

    def read_log(self):
        try:
            with open(LOG, encoding="utf-8", errors="replace") as fh:
                fh.seek(self.log_pos)
                data = fh.read()
                self.log_pos = fh.tell()
        except OSError:
            return
        for line in data.splitlines():
            clean = re.sub(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d+Z\s+(?:INFO|WARN|ERROR|DEBUG)\s+", "", line.strip())
            clean = re.sub(r"^\d\d:\d\d:\d\d\s+", "", clean)
            self.interpret(clean)

    def interpret(self, line):
        """Turn sender log lines into the status card."""
        if not line:
            return
        dev = self.device()
        if m := (re.match(r"Receiver: .* (\d+)x(\d+) ", line) or re.match(r"hello:\s*(\d+)x(\d+)\s", line)):
            if dev is not None and dev.get("native") != f"{m[1]}x{m[2]}":
                dev["native"] = f"{m[1]}x{m[2]}"
                save_conf(self.conf)
                self.refresh_choices()
        if line.startswith("Connecting through usbmuxd"):
            self.status, self.via = tr("Connecting…"), tr("USB")
        elif line.startswith("Connecting over Wi-Fi"):
            self.status, self.via = tr("Connecting…"), (tr("Local") if dev and dev.get("loopback") else tr("Wi-Fi"))
        elif line.startswith("connected to receiver"):
            self.status = tr("Connecting…")
            self.via = tr("USB") if "usb" in line.lower() else tr("Wi-Fi")
        elif line.startswith("Extending onto "):
            self.status = tr("Streaming")
            self.detail = self.sharing = tr("Extending to the iPad screen")
        elif line.startswith("capturing output "):
            self.status = tr("Streaming")
        elif "reconnecting" in line.lower() or line.startswith("connection ended"):
            self.status = tr("Reconnecting…")
            self.detail = tr("Link lost; keeping the screen and reconnecting…")
        elif line.startswith(("USB unavailable", "USB connection failed")):
            self.detail = tr("USB unavailable, using Wi-Fi.")
        elif line.startswith("In the screen-sharing dialog"):
            self.status = tr("Choose the screen in the picker")
            m = re.search(r"pick (OpenDisplay-\d+)", line)
            self.detail = tr("Pick {} to extend, or another screen to mirror it.").format(m[1]) if m else \
                tr("Pick the screen to mirror.")
        elif line.startswith("Sharing the virtual monitor"):
            if dev and dev.get("loopback"):
                self.detail = self.sharing = tr("Extending to the virtual screen")
            else:
                self.detail = self.sharing = tr("Extending to the iPad screen")
        elif m := re.match(r"Sharing (\S+)", line):
            self.detail = self.sharing = tr("Mirroring {}").format(m[1])
        elif line.startswith("PipeWire capture is streaming"):
            self.status = tr("Streaming")
        elif line.startswith("Link to the receiver lost"):
            self.status = tr("Reconnecting…")
            self.detail = tr("Link lost; keeping the screen and reconnecting…")
        elif m := re.match(r"Reconnected over (\S+)", line):
            self.status, self.via, self.detail = tr("Streaming"), tr(m[1]), self.sharing
        elif line.startswith(("opendisplay-linux:", "Session error", "Could not reconnect", "Receiver app closed",
                              "PipeWire capture failed")):
            self.detail = line

    def tick(self):
        try:
            while True:
                event = self.events.get_nowait()
                if event[0] == "usb":
                    self.on_usb(*event[1:])
                elif event[0] == "wifi":
                    self.on_wifi(event[1])
                elif event[0] == "stopped":
                    self.finished(tr("Not connected"))
                elif event[0] == "usb2":
                    self.on_usb2(*event[1:])
                elif event[0] == "rx_state":
                    state, detail = event[1], event[2]
                    if state == "listening":
                        self.rx_status_l.config(text=detail, foreground=self.colors.get("accent", "") if self.colors else "")
                        self.rx_detail_l.config(text=tr("Ready to receive connections"))
                    elif state == "streaming":
                        self.rx_status_l.config(text=tr("Streaming"), foreground=self.colors.get("accent", "") if self.colors else "")
                        self.rx_detail_l.config(text=detail)
                    elif state == "error":
                        self.rx_status_l.config(text=tr("Error"), foreground=self.colors.get("error", "red") if self.colors else "red")
                        self.rx_detail_l.config(text=detail)
                    elif state == "stopped":
                        self.rx_status_l.config(text=tr("Receiver is stopped."), foreground="")
                        self.rx_detail_l.config(text="")
                    if self.tray:
                        self.tray.push()
                elif event[0] == "loopback_rx_state":
                    state, detail = event[1], event[2]
                    if state == "error":
                        self.detail = detail
                        if self.running() and not self.stopping:
                            self.disconnect()
                elif event[0] == "tray":
                    if event[1] == "quit":
                        self.close()
                        return
                    if event[1] == "stop_rx":
                        self.stop_receiver()
                    elif event[1] == "disconnect":
                        self.disconnect()
                    elif event[1] == "usb2":
                        self.toggle_usb2(*event[2:])
                    elif event[1] == "failed":
                        self.tray = None
                        self.show_window()
                    else:
                        self.show_window()
        except queue.Empty:
            pass
        if self.loopback_rx and self.loopback_rx.player and not self.loopback_rx.player.is_alive() and self.running() and not self.stopping:
            self.disconnect()
        if self.proc is not None and not self.stopping:
            if self.proc.poll() is not None:
                self.finished(tr("Stopped"))
            else:
                before = (self.status, self.detail, self.via)
                self.read_log()
                if (self.status, self.detail, self.via) != before:
                    self.show()
        self.after(500, self.tick)

    def show_log(self):
        if self.log_win and self.log_win.winfo_exists():
            self.log_win.lift()
            return
        win = self.log_win = tk.Toplevel(self)
        win.title(tr("Log"))
        win.geometry(f"{px(760)}x{px(400)}")
        win.transient(self)
        text = tk.Text(win, wrap="word", borderwidth=0, highlightthickness=0)
        if self.colors:
            text.config(background=self.colors["background"], foreground=self.colors["foreground"])
        sb = ttk.Scrollbar(win, command=text.yview)
        text.config(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        text.pack(fill="both", expand=True)
        state = {"size": -1}

        def refresh():
            if not win.winfo_exists():
                return
            try:
                size = LOG.stat().st_size
                if size != state["size"]:
                    state["size"] = size
                    text.delete("1.0", "end")
                    text.insert("end", LOG.read_text(errors="replace"))
                    text.see("end")
            except OSError:
                if state["size"] != 0:
                    state["size"] = 0
                    text.delete("1.0", "end")
                    text.insert("end", tr("No log yet."))
            win.after(1000, refresh)
        refresh()

    def listen_instance(self):
        try:
            INSTANCE.unlink()
        except OSError:
            pass
        try:
            self.instance = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.instance.bind(str(INSTANCE))
            self.instance.listen(1)
            self.instance.settimeout(1.0)
        except OSError:
            self.instance = None
            return
        threading.Thread(target=self.instance_loop, daemon=True).start()

    def instance_loop(self):
        while self.instance is not None:
            try:
                conn, _ = self.instance.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            with conn:
                try:
                    conn.recv(32)
                except OSError:
                    pass
            self.events.put(("tray", "open"))

    def window_closed(self):
        if self.tray and self.tray.available:
            self.withdraw()
        else:
            self.close()

    def show_window(self):
        self.deiconify()
        self.lift()
        self.focus_force()
        self.show()

    def close(self):
        if self.closing:
            return
        self.closing = True
        if self.loopback_rx:
            self.loopback_rx.on_state = None
            self.loopback_rx.stop()
            self.loopback_rx = None
        if self.rx_engine:
            self.rx_engine.stop()
            self.rx_engine = None
        if self.running():
            try:
                os.killpg(self.proc.pid, signal.SIGTERM)
                self.proc.wait(timeout=6)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    os.killpg(self.proc.pid, signal.SIGKILL)
                except OSError:
                    pass
            cleanup_outputs()
        if getattr(self, "instance", None):
            try:
                self.instance.close()
            except OSError:
                pass
            self.instance = None
        try:
            INSTANCE.unlink()
        except OSError:
            pass
        if getattr(self, "instance_lock", None):
            self.instance_lock.close()
            self.instance_lock = None
        self.destroy()
        if self.tray:
            self.tray.stop()


def main():
    lock = claim_instance()
    if lock is None:
        for _ in range(20):
            if notify_running():
                return
            time.sleep(0.05)
        return
    app = App()
    app.instance_lock = lock
    app.listen_instance()
    app.mainloop()


if __name__ == "__main__":
    main()
