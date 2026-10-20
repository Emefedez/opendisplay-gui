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
import json
import os
from pathlib import Path
import queue
import re
import shlex
import signal
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk

sys.path.insert(0, str(Path.home() / ".local/lib/qemu-vm-manager"))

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
    "Automatic (USB, Wi-Fi if it drops)": "Automática (USB, y Wi-Fi si se cae)", "USB only": "Solo USB",
    "Wi-Fi only": "Solo Wi-Fi", "If the connection drops": "Si se corta la conexión",
    "Stop": "Detener", "Keep the screen and retry for {} s": "Mantener la pantalla y reintentar {} s",
    "USB": "USB", "Wi-Fi": "Wi-Fi", "not connected": "no conectado", "connected": "conectado",
    "not seen yet": "aún no detectado", "last seen at {}": "visto en {}",
    "USB keeps dropping ({} times in the last 2 minutes): the cable or port is failing. Automatic will use Wi-Fi.":
        "El USB se cae continuamente ({} veces en los últimos 2 minutos): falla el cable o el puerto. Automática usará Wi-Fi.",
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
})

CLI = Path(os.environ.get("OPENDISPLAY_CLI", Path.home() / "src/opendisplay-linux/build/linux/opendisplay-linux"))
CONF = Path.home() / ".config/opendisplay-gui/settings.json"
LOG = Path("/tmp/opendisplay-gui.log")

DEFAULTS = {"virtual": True, "vres": "", "vscale": "", "fps": 60, "side": "right", "align": "bottom",
            "reference": "", "transport": "auto", "reconnect": 30, "quality": "balanced", "bitrate": 18,
            "scale": 100, "encoder": "software", "preset": "ultrafast", "input": True, "args": "",
            "device": "", "devices": {}}

TRANSPORTS = [("auto", "Automatic (USB, Wi-Fi if it drops)"), ("usb", "USB only"), ("wifi", "Wi-Fi only")]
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


def cleanup_outputs():
    """A sender that was killed leaves its virtual screen and pinned monitor rules behind; undo both."""
    leftover = [m["name"] for m in hypr_monitors() if m["name"].startswith("OpenDisplay-")]
    for name in leftover:
        run(["hyprctl", "output", "remove", name], 3)
    if leftover:
        run(["hyprctl", "reload"], 5)


def even(n):
    return max(2, int(round(n / 2)) * 2)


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
        self.combos = {}

        self.build()
        self.fill_devices()
        self.show()
        self.rescan()
        threading.Thread(target=self.usb_watch, daemon=True).start()
        self.after(250, self.tick)
        self.protocol("WM_DELETE_WINDOW", self.close)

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
                               ("Video", self.build_video), ("Advanced", self.build_advanced)):
            page = ScrollFrame(self.tabs, padding=px(6))
            self.tabs.add(page, text=tr(title))
            builder(page.inner)
        self.refresh_choices()

    def build_screen(self, t):
        self.v_virtual = tk.BooleanVar(value=bool(self.conf["virtual"]))
        ttk.Checkbutton(t, text=tr("Add a screen for the iPad (extend)"), variable=self.v_virtual,
                        command=lambda: self.set("virtual", bool(self.v_virtual.get()))).pack(anchor="w", pady=(px(6), 0))
        self.flow_note = self.note(t, pady=(px(2), 0))
        self.virtual_box = ttk.Frame(t)
        self.section(self.virtual_box, "Resolution")
        self.combo(self.virtual_box, "vres")
        self.section(self.virtual_box, "Interface scale")
        self.combo(self.virtual_box, "vscale", 14)
        self.section(self.virtual_box, "Position")
        self.combo(self.virtual_box, "side", 20)
        self.combo(self.virtual_box, "align", 24).pack_configure(pady=(px(4), 0))
        self.note(self.virtual_box, "You can move it later by dragging it in the Display Manager.", pady=(px(2), 0))
        self.rate_anchor = ttk.Frame(t)
        self.rate_anchor.pack(anchor="w", fill="x")
        self.section(self.rate_anchor, "Refresh rate")
        self.combo(self.rate_anchor, "fps", 14)
        self.section(self.rate_anchor, "Reference screen")
        self.combo(self.rate_anchor, "reference", 24)
        self.note(self.rate_anchor, "The iPad screen goes next to it, and the picker opens on it.")

    def build_connection(self, t):
        self.section(t, "Connection")
        self.v_transport = self.radios(t, "transport", TRANSPORTS)
        self.section(t, "If the connection drops")
        self.combo(t, "reconnect", 36)
        self.section(t, "USB")
        self.usb_l = self.note(t)
        self.section(t, "Wi-Fi")
        self.wifi_l = self.note(t)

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

    # ------------------------------------------------------------------ settings

    def device(self):
        return self.conf["devices"].get(self.conf.get("device"))

    def refresh_choices(self):
        native = (self.device() or {}).get("native")
        if native:
            w, h = (int(n) for n in native.split("x"))
            sizes = [("", tr("Same as the iPad ({})").format(native.replace("x", "×")))]
            for pct in (90, 80, 75, 67, 50):
                size = f"{even(w * pct / 100)}x{even(h * pct / 100)}"
                sizes.append((size, f"{size.replace('x', '×')}  ({pct}%)"))
        else:
            sizes = [("", tr("Same as the iPad"))] + [(s, s.replace("x", "×")) for s in COMMON_SIZES]
        self.set_choices("vres", sizes)
        self.set_choices("vscale", [(s, tr("Auto") if not s else f"{s}×") for s in VSCALES])
        self.set_choices("side", [(v, tr(label)) for v, label in SIDES])
        vertical = self.conf["side"] in ("top", "bottom")
        aligns = ALIGNS_V if vertical else ALIGNS_H
        if self.conf["align"] not in [v for v, _ in aligns]:
            self.conf["align"] = "right" if vertical else "bottom"
        self.set_choices("align", [(v, tr(label)) for v, label in aligns])
        self.set_choices("fps", [(r, f"{r} Hz") for r in RATES])
        screens = [m["name"] for m in hypr_monitors() if not m["name"].startswith("OpenDisplay-")]
        self.set_choices("reference", [("", tr("Focused screen"))] + [(s, s) for s in screens])
        self.set_choices("reconnect", [(s, tr("Keep the screen and retry for {} s").format(s) if s else tr("Stop"))
                                       for s in RECONNECTS])
        self.set_choices("quality", [(v, tr(label)) for v, label, _ in QUALITIES])
        self.set_choices("scale", [(s, f"{s}%") for s in SIZES])
        self.set_choices("preset", [(v, tr(label)) for v, label in PRESETS])

    def set(self, key, value):
        if key in ("fps", "scale", "reconnect"):
            value = int(value)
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
        if key in ("side",):
            self.refresh_choices()
        self.show()

    def reset(self):
        keep = {k: self.conf[k] for k in ("device", "devices")}
        self.conf = {**json.loads(json.dumps(DEFAULTS)), **keep}
        save_conf(self.conf)
        self.v_virtual.set(self.conf["virtual"])
        self.v_transport.set(self.conf["transport"])
        self.v_encoder.set(self.conf["encoder"])
        self.v_input.set(self.conf["input"])
        self.v_args.set("")
        self.v_bitrate.set(str(self.conf["bitrate"]))
        self.refresh_choices()
        self.show()

    # ------------------------------------------------------------------ devices

    def usb_watch(self):
        """Background: poll usbmuxd every 3 s, so the sidebar and the USB health line stay current."""
        known = {}
        while True:
            udids = usb_udids()
            for udid in udids - known.keys():
                known[udid] = usb_name(udid)
            self.events.put(("usb", udids, {u: known[u] for u in udids}, time.time()))
            time.sleep(3)

    def rescan(self):
        if self.scanning:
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
        self.wifi_seen = {}
        for addr, name, host in found:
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
        if self.conf.get("device") not in devices and devices:
            self.conf["device"] = next(iter(devices))
        save_conf(self.conf)

    def links(self, dev_id):
        dev = self.conf["devices"].get(dev_id, {})
        out = []
        if dev.get("udid") in self.usb_online:
            out.append(tr("USB"))
        if dev_id in self.wifi_seen:
            out.append(tr("Wi-Fi"))
        return out

    def fill_devices(self):
        self.order = list(self.conf["devices"])
        self.list.delete(*self.list.get_children())
        for n, dev_id in enumerate(self.order):
            dev = self.conf["devices"][dev_id]
            links = self.links(dev_id)
            text = f"  {dev.get('name', 'iPad')}  ·  {' + '.join(links) if links else tr('offline')}"
            self.list.insert("", "end", iid=str(n), text=text, tags=() if links else ("offline",))
        if self.conf.get("device") in self.order:
            self.list.selection_set(str(self.order.index(self.conf["device"])))
        if not self.scanning:
            self.count.config(text="" if self.order else
                              tr("No devices yet. Open OpenDisplay on the iPad, then press Rescan."))

    def select(self):
        sel = self.list.selection()
        if sel and self.order and self.order[int(sel[0])] != self.conf.get("device"):
            self.conf["device"] = self.order[int(sel[0])]
            save_conf(self.conf)
            self.refresh_choices()
            self.show()

    # ------------------------------------------------------------------ command

    def command(self, reference=None):
        c, dev = self.conf, self.device() or {}
        cmd = [str(CLI), "--mode", "extend" if c["virtual"] else "mirror", "--fps", str(c["fps"]),
               "--encoder", c["encoder"], "--preset", c["preset"]]
        udid = dev.get("udid") if dev.get("udid") in self.usb_online else None
        wifi = self.wifi_seen.get(c["device"]) or dev.get("wifi")
        host, _, port = (wifi or "").partition(":")
        if udid and c["transport"] == "auto" and wifi and self.usb_unstable(udid):
            udid = None  # a cable that keeps dropping would only flash before falling back
        if c["transport"] == "wifi" or (c["transport"] == "auto" and not udid):
            cmd += ["--transport", "wifi", "--host", host] + (["--port", port] if port else [])
        else:
            cmd += ["--transport", "usb"] + (["--udid", dev["udid"]] if dev.get("udid") else [])
            if c["transport"] == "auto" and wifi:
                cmd += ["--fallback-host", wifi]
        if c["reconnect"]:
            cmd += ["--reconnect", str(c["reconnect"])]
        reference = reference if reference is not None else c["reference"]
        if reference:
            cmd += ["--reference-monitor", reference]
        if c["virtual"]:
            cmd += ["--extend-to", c["side"], "--align-to", c["align"]]
            if c["vres"]:
                cmd += ["--virtual-resolution", c["vres"]]
            if c["vscale"]:
                cmd += ["--display-scale", c["vscale"]]
        cmd += ["--bitrate", str(int(float(c["bitrate"]) * 1_000_000))]
        if int(c["scale"]) != 100:
            cmd += ["--scale", f"{int(c['scale']) / 100:g}"]
        if not c["input"]:
            cmd.append("--no-input")
        try:
            cmd += shlex.split(c["args"])
        except ValueError:
            pass
        return cmd

    def usb_unstable(self, udid):
        return len(self.usb_hist.get(udid, ())) >= 4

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
        if not CLI.exists():
            self.banner.config(text=f"{CLI} not found. Build it: cmake -S Linux -B build/linux && cmake --build build/linux")
            self.banner.pack(anchor="w", before=self.tabs, pady=(0, px(6)))
        else:
            self.banner.pack_forget()

        virtual = bool(self.conf["virtual"])
        self.flow_note.config(text=tr("Connect opens the screen picker. Pick the iPad screen to extend your desktop, "
                                      "or any other screen to mirror it.") if virtual else
                              tr("Connect opens the screen picker: pick the screen to mirror on the iPad."))
        if virtual:
            self.virtual_box.pack(anchor="w", fill="x", before=self.rate_anchor)
        else:
            self.virtual_box.pack_forget()
        if self.conf["quality"] == "custom":
            self.custom_box.pack(anchor="w", after=self.combos["quality"][0])
        else:
            self.custom_box.pack_forget()

        udid = (dev or {}).get("udid")
        if udid:
            flaps = len(self.usb_hist.get(udid, ()))  # each drop and each return counts
            state = tr("connected") if udid in self.usb_online else tr("not connected")
            text = f"{state}  ·  {udid}"
            if flaps >= 4:
                text += "\n" + tr("USB keeps dropping ({} times in the last 2 minutes): the cable or port is failing. "
                                  "Automatic will use Wi-Fi.").format(flaps)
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
        dev, dev_id = self.device(), self.conf.get("device")
        if not dev:
            self.detail = tr("Select a device first.")
            return self.show()
        usb_ok = dev.get("udid") in self.usb_online
        wifi_ok = bool(self.wifi_seen.get(dev_id) or dev.get("wifi"))
        transport = self.conf["transport"]
        if not (usb_ok or wifi_ok) or (transport == "usb" and not usb_ok) or (transport == "wifi" and not wifi_ok):
            self.detail = {"usb": tr("This iPad is not connected over USB right now."),
                           "wifi": tr("No Wi-Fi address for this iPad yet: open OpenDisplay on it and press Rescan."),
                           }.get(transport, tr("This iPad is not reachable over USB or Wi-Fi right now."))
            return self.show()
        reference = self.conf["reference"]
        if not reference:
            focused = [m["name"] for m in hypr_monitors() if m.get("focused") and not m["name"].startswith("OpenDisplay-")]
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
            self.events.put(("stopped",))
        threading.Thread(target=stop, daemon=True).start()

    def finished(self, message):
        if self.log_fh:
            self.log_fh.close()
            self.log_fh = None
        self.proc, self.stopping = None, False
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
            self.interpret(re.sub(r"^\d\d:\d\d:\d\d\s+", "", line.strip()))

    def interpret(self, line):
        """Turn sender log lines into the status card."""
        if not line:
            return
        dev = self.device()
        if m := re.match(r"Receiver: .* (\d+)x(\d+) ", line):
            if dev is not None and dev.get("native") != f"{m[1]}x{m[2]}":
                dev["native"] = f"{m[1]}x{m[2]}"
                save_conf(self.conf)
                self.refresh_choices()
        if line.startswith("Connecting through usbmuxd"):
            self.status, self.via = tr("Connecting…"), tr("USB")
        elif line.startswith("Connecting over Wi-Fi"):
            self.status, self.via = tr("Connecting…"), tr("Wi-Fi")
        elif line.startswith(("USB unavailable", "USB connection failed")):
            self.detail = tr("USB unavailable, using Wi-Fi.")
        elif line.startswith("In the screen-sharing dialog"):
            self.status = tr("Choose the screen in the picker")
            m = re.search(r"pick (OpenDisplay-\d+)", line)
            self.detail = tr("Pick {} to extend, or another screen to mirror it.").format(m[1]) if m else \
                tr("Pick the screen to mirror.")
        elif line.startswith("Sharing the virtual monitor"):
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
        except queue.Empty:
            pass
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

    def close(self):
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
        self.destroy()


if __name__ == "__main__":
    App().mainloop()
