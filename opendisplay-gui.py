#!/usr/bin/env python3
"""OpenDisplay: use an iPad/iPhone as a display, from the opendisplay-linux sender.

Same look as the QEMU VM Manager and Render Mode: Omarchy-matched theme, device sidebar plus one scrolling
page, wrapping toolbar, EN/ES. The theme layer is borrowed from ~/.local/lib/qemu-vm-manager (vmm_ui);
without it the window falls back to plain ttk. This is only a front end: it runs the opendisplay-linux CLI.
"""
import json
import os
from pathlib import Path
import shlex
import signal
import subprocess
import sys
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
    "OpenDisplay": "OpenDisplay", "Devices": "Dispositivos", "Rescan": "Buscar de nuevo",
    "Connect": "Conectar", "Disconnect": "Desconectar", "Log": "Registro", "Reset": "Restablecer",
    "Connected": "Conectado", "Disconnected": "Desconectado", "Starting…": "Iniciando…",
    "Mode": "Modo", "Mirror": "Duplicar", "Extend (virtual monitor)": "Extender (monitor virtual)",
    "Mirror shows your screen as it is. Extend adds a second monitor next to it.":
        "Duplicar muestra tu pantalla tal cual. Extender añade un segundo monitor a su lado.",
    "Connection": "Conexión", "Automatic": "Automática", "Wi-Fi": "Wi-Fi", "USB": "USB",
    "Screen to share": "Pantalla a compartir", "Placement": "Posición", "Place the iPad on the": "Colocar el iPad a la",
    "Left": "Izquierda", "Right": "Derecha", "Top": "Arriba", "Bottom": "Abajo", "Center": "Centro",
    "Align to": "Alinear a", "Video": "Vídeo", "Encoder": "Codificador",
    "Software (CPU)": "Software (CPU)", "Hardware (VA-API)": "Hardware (VA-API)", "Hardware (NVENC)": "Hardware (NVENC)",
    "Frame rate": "Fotogramas por segundo", "Bitrate (Mbit/s, 0 = default)": "Bitrate (Mbit/s, 0 = por defecto)",
    "Encoded size (% of the screen)": "Tamaño codificado (% de la pantalla)",
    "Input": "Entrada", "Touch controls the pointer": "El táctil controla el puntero",
    "Command": "Comando", "Extra arguments": "Argumentos extra",
    "No devices found. Open OpenDisplay on the iPad and press Rescan.":
        "No se encontraron dispositivos. Abre OpenDisplay en el iPad y pulsa Buscar de nuevo.",
    "In the screen-sharing dialog, pick the screen shown in the log.":
        "En el diálogo de compartir pantalla, elige la pantalla indicada en el registro.",
    "Select a device first.": "Elige un dispositivo primero.",
    "The sender stopped.": "El emisor se detuvo.", "No log yet.": "Aún no hay registro.",
    "Scanning…": "Buscando…", "Manual address (host or host:port)": "Dirección manual (host o host:port)",
    "Add": "Añadir", "Virtual monitor (empty = match the iPad)": "Monitor virtual (vacío = igual que el iPad)",
    "Resolution WxH": "Resolución AnxAl", "Scale": "Escala", "Refresh Hz": "Frecuencia Hz", "Recommended: Software on this machine (no GPU video encoder on Apple Silicon).":
        "Recomendado: Software en este equipo (no hay codificador de vídeo por GPU en Apple Silicon).",
})

CLI = Path(os.environ.get("OPENDISPLAY_CLI", Path.home() / "src/opendisplay-linux/build/linux/opendisplay-linux"))
CONF = Path.home() / ".config/opendisplay-gui/settings.json"
LOG = Path("/tmp/opendisplay-gui.log")

TRANSPORTS = ["auto", "wifi", "usb"]
TRANSPORT_LABELS = {"auto": "Automatic", "wifi": "Wi-Fi", "usb": "USB"}
MODES = ["mirror", "extend"]
MODE_LABELS = {"mirror": "Mirror", "extend": "Extend (virtual monitor)"}
SIDES = ["left", "right", "top", "bottom"]
SIDE_LABELS = {"left": "Left", "right": "Right", "top": "Top", "bottom": "Bottom"}
ALIGNS = ["top", "center", "bottom", "left", "right"]
ALIGN_LABELS = {"top": "Top", "center": "Center", "bottom": "Bottom", "left": "Left", "right": "Right"}
ENCODERS = ["software", "vaapi", "nvenc"]
ENCODER_LABELS = {"software": "Software (CPU)", "vaapi": "Hardware (VA-API)", "nvenc": "Hardware (NVENC)"}
FPS = [30, 45, 60]
SCALES = [50, 67, 75, 100]

DEFAULTS = {"transport": "auto", "mode": "mirror", "monitor": "", "side": "right", "align": "bottom",
            "encoder": "software", "fps": 60, "bitrate": 0, "scale": 100, "input": True, "args": "",
            "device": "", "manual": "", "vres": "", "vscale": "", "vhz": ""}


def load_conf():
    try:
        return {**DEFAULTS, **json.loads(CONF.read_text())}
    except (OSError, ValueError):
        return dict(DEFAULTS)


def save_conf(conf):
    CONF.parent.mkdir(parents=True, exist_ok=True)
    CONF.write_text(json.dumps(conf, indent=1))


def hypr_monitors():
    try:
        out = subprocess.run(["hyprctl", "monitors", "-j"], capture_output=True, text=True, timeout=3).stdout
        return json.loads(out)
    except (OSError, ValueError, subprocess.SubprocessError):
        return []


def scan_devices():
    """[(kind, address, name)] from `opendisplay-linux --list` (lines: 'wifi  192.168.0.20:9000  iPad')."""
    try:
        out = subprocess.run([str(CLI), "--list"], capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return []
    found = []
    for line in (out.stdout + out.stderr).splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3 and parts[0] in ("wifi", "usb"):
            found.append((parts[0], parts[1], parts[2].strip()))
    return found


def remove_virtual_outputs():
    """The sender leaves its virtual monitor behind when it is killed; clear any of ours."""
    for m in hypr_monitors():
        if m["name"].startswith("OpenDisplay-"):
            subprocess.run(["hyprctl", "output", "remove", m["name"]], capture_output=True)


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
        self.geometry(f"{px(900)}x{px(620)}")
        self.minsize(px(700), px(460))
        self.conf = load_conf()
        self.devices = []
        self.proc = None
        self.log_fh = None
        self.log_win = None

        self.v = {k: tk.StringVar(value=str(self.conf[k])) for k in
                  ("transport", "mode", "monitor", "side", "align", "encoder", "args", "manual", "vres", "vscale", "vhz")}
        self.v_fps = tk.IntVar(value=int(self.conf["fps"]))
        self.v_scale = tk.IntVar(value=int(self.conf["scale"]))
        self.v_bitrate = tk.StringVar(value=str(self.conf["bitrate"]))
        self.v_input = tk.BooleanVar(value=bool(self.conf["input"]))

        self.build()
        self.rescan()
        self.update_state()
        self.after(1000, self.tick)
        self.protocol("WM_DELETE_WINDOW", self.close)

    # ------------------------------------------------------------------ layout

    def icon(self, name):
        return self.icons.get(name) if self.icons else None

    def button(self, parent, text, icon, command, style="TButton"):
        return ttk.Button(parent, text=tr(text), image=self.icon(icon), compound="left" if self.icons else "none",
                          command=command, style=style)

    def style(self, name):
        return name if THEMED else "TLabel"

    def section(self, parent, text):
        ttk.Label(parent, text=tr(text), style=self.style("Section.TLabel")).pack(anchor="w", pady=(px(12), px(2)))

    def note(self, parent, text):
        ttk.Label(parent, text=tr(text), style=self.style("Muted.TLabel"), wraplength=px(560),
                  justify="left").pack(anchor="w")

    def radios(self, parent, values, var, key, labels=None, cast=str):
        row = ttk.Frame(parent)
        row.pack(anchor="w")
        for value in values:
            text = tr(labels[value]) if labels and value in labels else str(value)
            ttk.Radiobutton(row, text=text, value=value, variable=var,
                            command=lambda v=value: self.set(key, v)).pack(side="left", padx=(0, px(10)))
        return row

    def build(self):
        paned = ttk.PanedWindow(self, orient="horizontal")
        paned.pack(fill="both", expand=True)

        side = ttk.Frame(paned, style="Side.TFrame" if THEMED else "TFrame", padding=px(8))
        paned.add(side, weight=0)
        ttk.Label(side, text=tr("Devices"), style=self.style("AppTitle.TLabel")).pack(anchor="w")
        box = ttk.Frame(side)
        box.pack(fill="both", expand=True, pady=(px(8), 0))
        self.list = ttk.Treeview(box, show="tree", selectmode="browse", height=12)
        self.list.column("#0", width=px(230), stretch=True)
        self.list.pack(fill="both", expand=True)
        self.list.bind("<<TreeviewSelect>>", lambda _e: self.select())
        self.count = ttk.Label(side, style=self.style("SideMuted.TLabel"))
        self.count.pack(anchor="w", pady=(px(4), 0))
        self.button(side, "Rescan", "restore", self.rescan).pack(fill="x", pady=(px(6), 0))

        main = ttk.Frame(paned, padding=px(12))
        paned.add(main, weight=1)

        head = ttk.Frame(main)
        head.pack(fill="x")
        self.title_l = ttk.Label(head, style=self.style("Title.TLabel"), font=("", 15, "bold"))
        self.title_l.pack(side="left")
        self.state_l = ttk.Label(head)
        self.state_l.pack(side="right")
        self.type_l = ttk.Label(main, style=self.style("Muted.TLabel"))
        self.type_l.pack(anchor="w")

        bar = Flow(main)
        bar.pack(fill="x", pady=(px(10), px(6)))
        self.connect_b = bar.add(self.button(bar, "Connect", "play", self.connect,
                                             "Accent.TButton" if THEMED else "TButton"))
        self.stop_b = bar.add(self.button(bar, "Disconnect", "stop", self.disconnect), px(6))
        bar.add(self.button(bar, "Reset", "restore", self.reset), px(6))
        bar.add(self.button(bar, "Log", "console", self.show_log), px(6))

        self.banner = ttk.Label(main, style=self.style("Error.TLabel"), wraplength=px(620), justify="left")
        self.msg = ttk.Label(main, style=self.style("Muted.TLabel"), wraplength=px(620), justify="left")
        self.msg.pack(side="bottom", anchor="w", pady=(px(6), 0))
        self.scroll = ScrollFrame(main, padding=px(2))
        self.scroll.pack(fill="both", expand=True, pady=(px(4), 0))
        t = self.scroll.inner

        self.section(t, "Mode")
        self.radios(t, MODES, self.v["mode"], "mode", MODE_LABELS)
        self.note(t, "Mirror shows your screen as it is. Extend adds a second monitor next to it.")

        self.section(t, "Connection")
        self.radios(t, TRANSPORTS, self.v["transport"], "transport", TRANSPORT_LABELS)
        self.section(t, "Manual address (host or host:port)")
        row = ttk.Frame(t)
        row.pack(fill="x")
        e = ttk.Entry(row, textvariable=self.v["manual"], width=26)
        e.pack(side="left")
        self.button(row, "Add", "desktop", self.add_manual).pack(side="left", padx=(px(6), 0))
        e.bind("<Return>", lambda _e: self.add_manual())

        self.section(t, "Screen to share")
        self.mon_row = ttk.Frame(t)
        self.mon_row.pack(anchor="w")
        self.mon_combo = ttk.Combobox(self.mon_row, textvariable=self.v["monitor"], state="readonly", width=26)
        self.mon_combo.pack(side="left")
        self.mon_combo.bind("<<ComboboxSelected>>", lambda _e: self.set("monitor", self.v["monitor"].get()))
        self.refresh_monitors()

        self.extend_box = ttk.Frame(t)
        self.extend_box.pack(anchor="w", fill="x")
        self.section(self.extend_box, "Place the iPad on the")
        self.radios(self.extend_box, SIDES, self.v["side"], "side", SIDE_LABELS)
        self.section(self.extend_box, "Align to")
        self.radios(self.extend_box, ALIGNS, self.v["align"], "align", ALIGN_LABELS)

        self.section(self.extend_box, "Virtual monitor (empty = match the iPad)")
        vrow = ttk.Frame(self.extend_box)
        vrow.pack(anchor="w")
        for key, label, width in (("vres", "Resolution WxH", 12), ("vscale", "Scale", 6), ("vhz", "Refresh Hz", 6)):
            ttk.Label(vrow, text=tr(label)).pack(side="left")
            ent = ttk.Entry(vrow, textvariable=self.v[key], width=width)
            ent.pack(side="left", padx=(px(4), px(14)))
            for ev in ("<FocusOut>", "<Return>"):
                ent.bind(ev, lambda _e, k=key: self.set(k, self.v[k].get().strip()))

        self.section(t, "Encoder")
        self.radios(t, ENCODERS, self.v["encoder"], "encoder", ENCODER_LABELS)
        self.note(t, "Recommended: Software on this machine (no GPU video encoder on Apple Silicon).")
        self.section(t, "Frame rate")
        self.radios(t, FPS, self.v_fps, "fps")
        self.section(t, "Encoded size (% of the screen)")
        self.radios(t, SCALES, self.v_scale, "scale", {s: f"{s}%" for s in SCALES})
        self.section(t, "Bitrate (Mbit/s, 0 = default)")
        be = ttk.Entry(t, textvariable=self.v_bitrate, width=8)
        be.pack(anchor="w")
        for ev in ("<FocusOut>", "<Return>"):
            be.bind(ev, lambda _e: self.set("bitrate", self.v_bitrate.get().strip() or "0"))

        self.section(t, "Input")
        ttk.Checkbutton(t, text=tr("Touch controls the pointer"), variable=self.v_input,
                        command=lambda: self.set("input", bool(self.v_input.get()))).pack(anchor="w")

        self.section(t, "Extra arguments")
        ae = ttk.Entry(t, textvariable=self.v["args"])
        ae.pack(fill="x")
        for ev in ("<FocusOut>", "<Return>"):
            ae.bind(ev, lambda _e: self.set("args", self.v["args"].get()))
        self.section(t, "Command")
        self.cmd = ttk.Entry(t, state="readonly")
        self.cmd.pack(fill="x")
        self.update_view()

    # ------------------------------------------------------------------ data

    def set(self, key, value):
        if key in ("fps", "scale"):
            value = int(value)
        self.conf[key] = value
        save_conf(self.conf)
        self.update_view()

    def refresh_monitors(self):
        names = [m["name"] for m in hypr_monitors() if not m["name"].startswith("OpenDisplay-")]
        self.mon_combo.config(values=names)
        if names and self.v["monitor"].get() not in names:
            self.v["monitor"].set(names[0])
            self.conf["monitor"] = names[0]

    def rescan(self):
        self.msg.config(text=tr("Scanning…"))
        self.update_idletasks()
        self.devices = scan_devices()
        manual = self.conf.get("manual", "").strip()
        if manual and not any(d[1] == manual for d in self.devices):
            self.devices.append(("wifi", manual, manual))
        self.list.delete(*self.list.get_children())
        for n, (kind, addr, name) in enumerate(self.devices):
            self.list.insert("", "end", iid=str(n), text=f"  {name}  ·  {addr}")
        self.count.config(text=f"{len(self.devices)}")
        self.msg.config(text="" if self.devices else tr("No devices found. Open OpenDisplay on the iPad and press Rescan."))
        for n, d in enumerate(self.devices):
            if d[1] == self.conf.get("device") or (not self.conf.get("device") and n == 0):
                self.list.selection_set(str(n))
        self.update_state()

    def add_manual(self):
        addr = self.v["manual"].get().strip()
        self.set("manual", addr)
        self.rescan()
        for n, d in enumerate(self.devices):
            if d[1] == addr:
                self.list.selection_set(str(n))

    def selected(self):
        sel = self.list.selection()
        return self.devices[int(sel[0])] if sel else None

    def select(self):
        dev = self.selected()
        if dev:
            self.conf["device"] = dev[1]
            save_conf(self.conf)
        self.update_view()

    def reset(self):
        for k in ("transport", "mode", "side", "align", "encoder", "fps", "bitrate", "scale", "input", "args"):
            self.conf[k] = DEFAULTS[k]
        for k in ("vres", "vscale", "vhz"):
            self.conf[k] = ""
            self.v[k].set("")
        for k in ("transport", "mode", "side", "align", "encoder", "args"):
            self.v[k].set(str(DEFAULTS[k]))
        self.v_fps.set(DEFAULTS["fps"])
        self.v_scale.set(DEFAULTS["scale"])
        self.v_bitrate.set(str(DEFAULTS["bitrate"]))
        self.v_input.set(DEFAULTS["input"])
        save_conf(self.conf)
        self.update_view()

    # ------------------------------------------------------------------ command

    def command(self):
        c = self.conf
        cmd = [str(CLI), "--mode", c["mode"], "--encoder", c["encoder"], "--fps", str(c["fps"])]
        dev = self.selected()
        if dev:
            kind, addr, _name = dev
            if kind == "wifi":
                host, _, port = addr.partition(":")
                cmd += ["--transport", "wifi", "--host", host] + (["--port", port] if port else [])
            else:
                cmd += ["--transport", "usb"] + (["--udid", addr] if addr else [])
        else:
            cmd += ["--transport", c["transport"]]
        if c["monitor"]:
            cmd += ["--reference-monitor", c["monitor"]]
        if c["mode"] == "extend":
            cmd += ["--extend-to", c["side"], "--align-to", c["align"]]
        try:
            mbit = float(c["bitrate"])
        except (TypeError, ValueError):
            mbit = 0
        if mbit > 0:
            cmd += ["--bitrate", str(int(mbit * 1_000_000))]
        if int(c["scale"]) != 100:
            cmd += ["--scale", f"{int(c['scale']) / 100:g}"]
        if c["mode"] == "extend":
            for key, flag in (("vres", "--virtual-resolution"), ("vscale", "--display-scale"), ("vhz", "--virtual-refresh")):
                if str(c[key]).strip():
                    cmd += [flag, str(c[key]).strip()]
        if not c["input"]:
            cmd.append("--no-input")
        try:
            cmd += shlex.split(c["args"])
        except ValueError:
            pass
        return cmd

    def update_view(self):
        dev = self.selected()
        self.title_l.config(text=dev[2] if dev else tr("OpenDisplay"))
        self.type_l.config(text=(f"{TRANSPORT_LABELS.get(dev[0], dev[0])}  ·  {dev[1]}" if dev else ""))
        if self.conf["mode"] == "extend":
            self.extend_box.pack(anchor="w", fill="x", after=self.mon_row)
        else:
            self.extend_box.pack_forget()
        self.cmd.config(state="normal")
        self.cmd.delete(0, "end")
        self.cmd.insert(0, " ".join(shlex.quote(a) for a in self.command()))
        self.cmd.config(state="readonly")

    def update_state(self):
        running = self.proc is not None and self.proc.poll() is None
        self.connect_b.config(state="disabled" if running else "normal")
        self.stop_b.config(state="normal" if running else "disabled")
        self.state_l.config(text=("● " + tr("Connected")) if running else ("○ " + tr("Disconnected")),
                            foreground=self.colors.get("accent", "") if running and self.colors else "")
        if not CLI.exists():
            self.banner.config(text=f"{CLI} not found. Build it: cmake -S Linux -B build/linux && cmake --build build/linux")
            self.banner.pack(anchor="w", before=self.msg)
        else:
            self.banner.pack_forget()

    # ------------------------------------------------------------------ run

    def connect(self):
        if self.proc and self.proc.poll() is None:
            return
        if not self.selected() and self.conf["transport"] != "usb":
            self.msg.config(text=tr("Select a device first."))
            return
        remove_virtual_outputs()
        self.log_fh = open(LOG, "w")
        self.proc = subprocess.Popen(self.command(), stdout=self.log_fh, stderr=subprocess.STDOUT,
                                     start_new_session=True)
        self.msg.config(text=tr("Starting…") + "  " + tr("In the screen-sharing dialog, pick the screen shown in the log."))
        self.update_state()

    def disconnect(self):
        if self.proc and self.proc.poll() is None:
            try:
                os.killpg(self.proc.pid, signal.SIGTERM)
                self.proc.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    os.killpg(self.proc.pid, signal.SIGKILL)
                except OSError:
                    pass
        self.finish()

    def finish(self):
        if self.log_fh:
            self.log_fh.close()
            self.log_fh = None
        self.proc = None
        remove_virtual_outputs()
        self.update_state()

    def last_log_line(self):
        try:
            lines = [ln for ln in LOG.read_text().splitlines() if ln.strip()]
            return lines[-1] if lines else ""
        except OSError:
            return ""

    def tick(self):
        if self.proc is not None:
            if self.proc.poll() is not None:
                self.msg.config(text=tr("The sender stopped.") + "  " + self.last_log_line())
                self.finish()
            else:
                self.msg.config(text=self.last_log_line())
        self.after(1000, self.tick)

    def show_log(self):
        if self.log_win and self.log_win.winfo_exists():
            self.log_win.lift()
            return
        win = self.log_win = tk.Toplevel(self)
        win.title(tr("Log"))
        win.geometry(f"{px(720)}x{px(380)}")
        win.transient(self)
        text = tk.Text(win, wrap="word", borderwidth=0, highlightthickness=0)
        if self.colors:
            text.config(background=self.colors["background"], foreground=self.colors["foreground"])
        sb = ttk.Scrollbar(win, command=text.yview)
        text.config(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        text.pack(fill="both", expand=True)

        def refresh():
            if not win.winfo_exists():
                return
            try:
                data = LOG.read_text()
            except OSError:
                data = tr("No log yet.")
            text.delete("1.0", "end")
            text.insert("end", data)
            text.see("end")
            win.after(1000, refresh)
        refresh()

    def close(self):
        self.disconnect()
        self.destroy()


if __name__ == "__main__":
    App().mainloop()
