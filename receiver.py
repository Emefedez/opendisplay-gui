"""OpenDisplay Receiver: act as an external display target for OpenDisplay senders.

Implements the OpenDisplay wire protocol in receiver mode:
1. Announces service via Avahi mDNS (_opensidecar._tcp) on port 9000.
2. Accepts incoming TCP connection from OpenDisplay sender (Linux, macOS, iPad).
3. Handshakes: sends 'hello' with screen geometry, receives 'welcome', requests keyframe.
4. Spawns low-latency video player (mpv with CPU software H.264 decoding via libavcodec).
5. Pipes incoming Annex B H.264 NALUs to the player.
6. Captures pointer and scroll input from the player window and sends them back to the host.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Callable, Optional, Tuple

START_CODE = bytes([0, 0, 0, 1])
DEFAULT_PORT = 9000
RUNTIME_DIR = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "opendisplay"

LUA_INPUT_SCRIPT = """-- OpenDisplay Receiver input capture script for mpv
local function get_norm_pos()
    local m = mp.get_property_native("mouse-pos")
    if not m then return nil, nil end
    local osd_w, osd_h = mp.get_osd_size()
    if not osd_w or osd_w <= 0 or not osd_h or osd_h <= 0 then
        return nil, nil
    end
    local nx = math.max(0.0, math.min(1.0, m.x / osd_w))
    local ny = math.max(0.0, math.min(1.0, m.y / osd_h))
    return nx, ny
end

local is_mouse_down = false
local last_move_time = 0

-- Only send touch moved when mouse button is down, so hover never steals/warps the cursor!
mp.observe_property("mouse-pos", "native", function(_, m)
    if not m or not m.hover or not is_mouse_down then return end
    local now = mp.get_time()
    if now - last_move_time < 0.016 then return end -- throttle ~60fps
    last_move_time = now
    local nx, ny = get_norm_pos()
    if nx and ny then
        mp.commandv("script-message", "opendisplay_input", "touch", "moved", string.format("%.5f", nx), string.format("%.5f", ny))
    end
end)

-- Forced MBTN_LEFT: captures normal clicks and sends to OpenDisplay.
-- When Meta (Super) is pressed, Meta+MBTN_LEFT takes precedence so Hyprland moves the floating window.
mp.add_forced_key_binding("MBTN_LEFT", "touch_left", function(t)
    local nx, ny = get_norm_pos()
    if not nx or not ny then return end
    if t.event == "down" or t.event == "press" then
        is_mouse_down = true
        mp.commandv("script-message", "opendisplay_input", "touch", "began", string.format("%.5f", nx), string.format("%.5f", ny))
    elseif t.event == "up" then
        is_mouse_down = false
        mp.commandv("script-message", "opendisplay_input", "touch", "ended", string.format("%.5f", nx), string.format("%.5f", ny))
    end
end, {complex = true})

-- Meta+MBTN_LEFT explicitly passed through: does nothing here so Hyprland drags floating window!
mp.add_forced_key_binding("Meta+MBTN_LEFT", "super_mbtn_left", function(t)
    -- Do not set is_mouse_down; do not send touch events to OpenDisplay
end, {complex = true})

-- Meta+MBTN_RIGHT explicitly passed through: does nothing here so Hyprland resizes floating window!
mp.add_forced_key_binding("Meta+MBTN_RIGHT", "super_mbtn_right", function(t)
    -- Do not send touch events to OpenDisplay
end, {complex = true})

-- Forced MBTN_RIGHT
mp.add_forced_key_binding("MBTN_RIGHT", "touch_right", function(t)
    local nx, ny = get_norm_pos()
    if not nx or not ny then return end
    local phase = (t.event == "down" or t.event == "press") and "began" or "ended"
    mp.commandv("script-message", "opendisplay_input", "touch", phase, string.format("%.5f", nx), string.format("%.5f", ny))
end, {complex = true})

-- Scroll wheel
mp.add_forced_key_binding("WHEEL_UP", "scroll_up", function()
    mp.commandv("script-message", "opendisplay_input", "scroll", "0", "-15")
end)
mp.add_forced_key_binding("WHEEL_DOWN", "scroll_down", function()
    mp.commandv("script-message", "opendisplay_input", "scroll", "0", "15")
end)

-- Keyboard capture: send keys so they register in the streamed display, instead of pausing the player!
local function send_key(key, text)
    mp.commandv("script-message", "opendisplay_input", "key", key, text or "")
end

local function bind_key(key_name, text)
    mp.add_forced_key_binding(key_name, "k_" .. key_name, function()
        send_key(key_name, text)
    end)
end

-- Common keys (explicitly prevents SPACE from pausing the player!)
bind_key("SPACE", "space")
bind_key("ENTER", "Return")
bind_key("BS", "BackSpace")
bind_key("TAB", "Tab")
bind_key("ESC", "Escape")
bind_key("DEL", "Delete")
bind_key("UP", "Up")
bind_key("DOWN", "Down")
bind_key("LEFT", "Left")
bind_key("RIGHT", "Right")
bind_key("HOME", "Home")
bind_key("END", "End")
bind_key("PGUP", "Prior")
bind_key("PGDWN", "Next")

-- Alphanumeric and standard characters
local chars = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789`~!@#$%^&*()-_=+[{]}\\\\|;:'\\\",<.>/?"
for i = 1, #chars do
    local c = chars:sub(i, i)
    bind_key(c, c)
end
"""


class AvahiPublisher:
    """Publishes _opensidecar._tcp via avahi-publish-service."""

    def __init__(self, name: str, port: int, service_id: str):
        self.name = name
        self.port = port
        self.service_id = service_id
        self.proc: Optional[subprocess.Popen] = None

    def start(self) -> bool:
        self.stop()
        if not shutil.which("avahi-publish-service"):
            print("opendisplay-receiver: avahi-publish-service not found; mDNS announcement disabled", file=sys.stderr)
            return False
        try:
            self.proc = subprocess.Popen(
                [
                    "avahi-publish-service",
                    self.name,
                    "_opensidecar._tcp",
                    str(self.port),
                    "pv=3",
                    f"id={self.service_id}",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True
        except Exception as e:
            print(f"opendisplay-receiver: failed to launch avahi-publish-service: {e}", file=sys.stderr)
            self.proc = None
            return False

    def stop(self) -> None:
        if self.proc:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=1.0)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
            self.proc = None


class MpvPlayer:
    """Manages mpv low-latency video player with libavcodec software H.264 decoding."""

    def __init__(
        self,
        title: str,
        fullscreen: bool = False,
        fps: int = 60,
        on_input: Optional[Callable[[str, dict], None]] = None,
    ):
        self.title = title
        self.fullscreen = fullscreen
        self.fps = fps
        self.on_input = on_input
        self.proc: Optional[subprocess.Popen] = None
        self.ipc_thread: Optional[threading.Thread] = None
        self.running = False
        self.ipc_sock_path = RUNTIME_DIR / f"mpv-ipc-{os.getpid()}-{int(time.time()*1000)%100000}.sock"
        self.lua_script_path = RUNTIME_DIR / "receiver-input.lua"

    def _prepare_files(self) -> None:
        RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
        if self.ipc_sock_path.exists():
            try:
                self.ipc_sock_path.unlink()
            except OSError:
                pass
        self.lua_script_path.write_text(LUA_INPUT_SCRIPT, encoding="utf-8")

    def start(self) -> bool:
        self.stop()
        if not shutil.which("mpv"):
            print("opendisplay-receiver: mpv not found on system", file=sys.stderr)
            return False

        self._prepare_files()
        cmd = [
            "mpv",
            "--profile=low-latency",
            "--untimed",
            "--no-cache",
            "--no-correct-pts",
            "--demuxer-lavf-format=h264",
            "--force-window=immediate",
            f"--demuxer-lavf-o=framerate={self.fps}",
            f"--title={self.title}",
            "--wayland-app-id=opendisplay-receiver",
            "--no-input-default-bindings",
            "--no-input-builtin-bindings",
            "--pause=no",
            f"--input-ipc-server={self.ipc_sock_path}",
            f"--script={self.lua_script_path}",
            "--cursor-autohide=1000",
            "-",
        ]
        if self.fullscreen:
            cmd.insert(1, "--fullscreen")

        try:
            self.log_file = open("/tmp/mpv-receiver.log", "w")
            self.proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=self.log_file,
            )
            self.running = True
            self.ipc_thread = threading.Thread(target=self._ipc_loop, name="mpv-ipc", daemon=True)
            self.ipc_thread.start()
            return True
        except Exception as e:
            print(f"opendisplay-receiver: failed to spawn mpv: {e}", file=sys.stderr)
            self.stop()
            return False

    def feed(self, data: bytes) -> bool:
        if not self.proc or not self.proc.stdin or self.proc.poll() is not None:
            return False
        try:
            self.proc.stdin.write(data)
            self.proc.stdin.flush()
            return True
        except (BrokenPipeError, OSError):
            return False

    def is_alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def _ipc_loop(self) -> None:
        sock = None
        for _ in range(30):
            if not self.running or not self.is_alive():
                return
            if self.ipc_sock_path.exists():
                break
            time.sleep(0.05)

        if not self.ipc_sock_path.exists():
            return

        try:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock.connect(str(self.ipc_sock_path))
            sock.settimeout(0.5)
            buf = ""
            while self.running and self.is_alive():
                try:
                    data = sock.recv(4096)
                    if not data:
                        break
                    buf += data.decode("utf-8", errors="ignore")
                    while "\n" in buf:
                        line, buf = buf.split("\n", 1)
                        if not line.strip():
                            continue
                        msg = json.loads(line)
                        if msg.get("event") == "client-message":
                            args = msg.get("args", [])
                            if not args or not self.on_input:
                                continue
                            if args[0] == "opendisplay_input" and len(args) >= 5 and args[1] == "touch":
                                self.on_input(
                                    "touch",
                                    {
                                        "type": "touch",
                                        "phase": args[2],
                                        "x": float(args[3]),
                                        "y": float(args[4]),
                                    },
                                )
                            elif args[0] == "opendisplay_input" and len(args) >= 4 and args[1] == "scroll":
                                self.on_input(
                                    "scroll",
                                    {
                                        "type": "scroll",
                                        "dx": float(args[2]),
                                        "dy": float(args[3]),
                                    },
                                )
                            elif args[0] == "opendisplay_input" and len(args) >= 3 and args[1] == "key":
                                key_name = args[2]
                                key_text = args[3] if len(args) >= 4 else ""
                                self.on_input(
                                    "key",
                                    {
                                        "type": "key",
                                        "key": key_name,
                                        "text": key_text,
                                    },
                                )
                except socket.timeout:
                    continue
                except Exception:
                    break
        except Exception:
            pass
        finally:
            if sock:
                try:
                    sock.close()
                except Exception:
                    pass

    def stop(self) -> None:
        self.running = False
        if getattr(self, "log_file", None):
            try:
                self.log_file.close()
            except Exception:
                pass
            self.log_file = None
        if self.proc:
            try:
                if self.proc.stdin:
                    self.proc.stdin.close()
            except Exception:
                pass
            try:
                self.proc.terminate()
                self.proc.wait(timeout=1.0)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
            self.proc = None
        if self.ipc_sock_path.exists():
            try:
                self.ipc_sock_path.unlink()
            except OSError:
                pass


class ReceiverEngine:
    """Full OpenDisplay receiver server engine."""

    def __init__(
        self,
        name: Optional[str] = None,
        port: int = DEFAULT_PORT,
        width: int = 1920,
        height: int = 1080,
        scale: float = 1.0,
        fullscreen: bool = False,
        fps: int = 60,
        publish_mdns: bool = True,
        on_state: Optional[Callable[[str, str], None]] = None,
    ):
        self.name = name or f"{socket.gethostname()} (OpenDisplay)"
        self.port = port
        self.width = width
        self.height = height
        self.scale = scale
        self.fullscreen = fullscreen
        self.fps = fps
        self.publish_mdns = publish_mdns
        self.on_state = on_state

        self.service_id = str(uuid.uuid4())
        self.server_sock: Optional[socket.socket] = None
        self.active_client: Optional[socket.socket] = None
        self.publisher: Optional[AvahiPublisher] = None
        self.player: Optional[MpvPlayer] = None

        self.running = False
        self.server_thread: Optional[threading.Thread] = None
        self._send_lock = threading.Lock()

        # Stats
        self.frames_received = 0
        self.bytes_received = 0
        self.connected_client_addr: Optional[str] = None

    def _notify(self, state: str, detail: str = "") -> None:
        if self.on_state:
            try:
                self.on_state(state, detail)
            except Exception:
                pass

    def start(self) -> Tuple[bool, str]:
        """Starts listening for OpenDisplay connections."""
        if self.running:
            self.stop()
        if self.server_sock:
            try:
                self.server_sock.close()
            except Exception:
                pass
            self.server_sock = None

        try:
            self.server_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.server_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                self.server_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
            except (AttributeError, OSError):
                pass
            self.server_sock.bind(("0.0.0.0", self.port))
            self.server_sock.listen(1)
            self.server_sock.settimeout(1.0)
        except OSError as e:
            self.server_sock = None
            msg = f"Could not bind port {self.port}: {e.strerror or e}"
            self._notify("error", msg)
            return False, msg

        self.running = True
        if self.publish_mdns:
            self.publisher = AvahiPublisher(self.name, self.port, self.service_id)
            self.publisher.start()
        else:
            self.publisher = None

        self.server_thread = threading.Thread(target=self._listen_loop, name="opendisplay-rx", daemon=True)
        self.server_thread.start()

        status_msg = f"Listening on port {self.port} as '{self.name}'"
        self._notify("listening", status_msg)
        return True, status_msg

    def stop(self) -> None:
        """Stops the receiver, cleans up player, network sockets, and mDNS."""
        was_running = self.running
        self.running = False
        if self.publisher:
            self.publisher.stop()
            self.publisher = None

        if self.player:
            self.player.stop()
            self.player = None

        self._close_client()

        if self.server_sock:
            try:
                self.server_sock.close()
            except Exception:
                pass
            self.server_sock = None

        if self.server_thread and self.server_thread.is_alive() and threading.current_thread() != self.server_thread:
            self.server_thread.join(timeout=1.5)
        self.server_thread = None

        if was_running:
            self._notify("stopped", "Receiver stopped")

    def _close_client(self) -> None:
        with self._send_lock:
            if self.active_client:
                try:
                    self.active_client.close()
                except Exception:
                    pass
                self.active_client = None
        self.connected_client_addr = None

    def _send_framed(self, payload: bytes) -> bool:
        with self._send_lock:
            if not self.active_client:
                return False
            try:
                self.active_client.sendall(struct.pack(">I", len(payload)) + payload)
                return True
            except Exception:
                return False

    def _focus_virtual_display(self) -> None:
        """If loopback on Hyprland, focuses the virtual monitor output so keystrokes land on the guest apps."""
        if not shutil.which("hyprctl"):
            return
        try:
            r = subprocess.run(["hyprctl", "monitors", "-j"], capture_output=True, text=True, timeout=0.5)
            if r.returncode == 0:
                mons = json.loads(r.stdout)
                for m in mons:
                    name = m.get("name", "")
                    if name.startswith("OpenDisplay-") or name.startswith("HEADLESS-"):
                        if not m.get("focused"):
                            subprocess.run(
                                ["hyprctl", "eval", f'return hl.dispatch(hl.dsp.focus({{ monitor = "{name}" }}))'],
                                capture_output=True,
                                timeout=0.5,
                            )
                        break
        except Exception:
            pass

    def _on_player_input(self, kind: str, event_data: dict) -> None:
        """Callback from mpv player to send input feedback back to sender."""
        if kind == "touch" and event_data.get("phase") == "began":
            self._focus_virtual_display()
        elif kind == "key":
            self._focus_virtual_display()
            if shutil.which("wtype"):
                text = event_data.get("text", "")
                named_keys = {
                    "space": "space", "Return": "Return", "BackSpace": "BackSpace",
                    "Tab": "Tab", "Escape": "Escape", "Delete": "Delete",
                    "Up": "Up", "Down": "Down", "Left": "Left", "Right": "Right",
                    "Home": "Home", "End": "End", "Prior": "Prior", "Next": "Next"
                }
                try:
                    if text in named_keys:
                        subprocess.Popen(["wtype", "-k", named_keys[text]], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    elif text:
                        subprocess.Popen(["wtype", text], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                except Exception:
                    pass
            return

        payload = json.dumps(event_data).encode("utf-8")
        self._send_framed(payload)

    def _listen_loop(self) -> None:
        while self.running and self.server_sock:
            try:
                client, addr = self.server_sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break

            self.connected_client_addr = f"{addr[0]}:{addr[1]}"
            self.active_client = client
            self.frames_received = 0
            self.bytes_received = 0
            self._notify("connecting", f"Connection from {self.connected_client_addr}")

            try:
                self._handle_client(client)
            except Exception as e:
                self._notify("error", f"Session error with {self.connected_client_addr}: {e}")
            finally:
                if self.player:
                    self.player.stop()
                    self.player = None
                self._close_client()
                if self.running:
                    self._notify("listening", f"Listening on port {self.port} as '{self.name}'")

    def _handle_client(self, client: socket.socket) -> None:
        client.settimeout(5.0)

        # 1. Send hello
        hello_msg = {
            "type": "hello",
            "pixelsWide": int(self.width),
            "pixelsHigh": int(self.height),
            "scale": float(self.scale),
            "device": self.name,
            "id": self.service_id,
            "pv": 3,
        }
        if not self._send_framed(json.dumps(hello_msg).encode("utf-8")):
            return

        # 2. Wait for welcome
        hdr = client.recv(4)
        if len(hdr) < 4:
            return
        wel_len = struct.unpack(">I", hdr)[0]
        welcome_bytes = client.recv(wel_len)
        try:
            welcome = json.loads(welcome_bytes.decode("utf-8"))
            if welcome.get("type") != "welcome":
                return
        except Exception:
            return

        # 3. Request initial keyframe
        self._send_framed(json.dumps({"type": "kf"}).encode("utf-8"))

        # 4. Start video player
        title = f"OpenDisplay: {self.connected_client_addr}"
        self.player = MpvPlayer(
            title=title,
            fullscreen=self.fullscreen,
            fps=self.fps,
            on_input=self._on_player_input,
        )
        if not self.player.start():
            self._notify("error", "Failed to start mpv video player")
            return

        self._notify("streaming", f"Streaming from {self.connected_client_addr} ({self.width}x{self.height})")

        # 5. Heartbeat loop to keep connection alive (sender drops link after 6s of silence)
        heartbeat_running = True
        def heartbeat_loop():
            while heartbeat_running and self.running and self.active_client:
                time.sleep(2.0)
                try:
                    self._send_framed(json.dumps({"type": "ping", "t": time.time() * 1000}).encode("utf-8"))
                except Exception:
                    break

        hb_thread = threading.Thread(target=heartbeat_loop, daemon=True, name="rx-heartbeat")
        hb_thread.start()

        # 6. Receive video stream loop
        client.settimeout(4.0)
        last_stats_time = time.time()
        frames_since_stats = 0
        bytes_since_stats = 0

        try:
            while self.running and self.player.is_alive():
                try:
                    hdr = client.recv(4)
                    if not hdr or len(hdr) < 4:
                        break
                    plen = struct.unpack(">I", hdr)[0]
                    buf = bytearray()
                    while len(buf) < plen:
                        chunk = client.recv(min(65536, plen - len(buf)))
                        if not chunk:
                            break
                        buf.extend(chunk)

                    if len(buf) < plen:
                        break

                    # Strip JSON telemetry prefix if present
                    sc_idx = buf.find(START_CODE)
                    if sc_idx != -1:
                        h264_data = buf[sc_idx:]
                    else:
                        # Might be a JSON control packet from host
                        try:
                            ctrl = json.loads(buf.decode("utf-8"))
                            if ctrl.get("type") == "ping":
                                self._send_framed(
                                    json.dumps(
                                        {
                                            "type": "pong",
                                            "t": ctrl.get("t", 0),
                                            "mt": time.time() * 1000,
                                        }
                                    ).encode("utf-8")
                                )
                            continue
                        except Exception:
                            h264_data = buf

                    if not self.player.feed(h264_data):
                        break

                    self.frames_received += 1
                    self.bytes_received += len(h264_data)
                    frames_since_stats += 1
                    bytes_since_stats += len(h264_data)

                    now = time.time()
                    if now - last_stats_time >= 1.0:
                        fps = frames_since_stats / (now - last_stats_time)
                        mbps = (bytes_since_stats * 8) / ((now - last_stats_time) * 1_000_000)
                        self._notify(
                            "streaming",
                            f"Streaming from {self.connected_client_addr} - {fps:.1f} fps ({mbps:.1f} Mbit/s)",
                        )
                        last_stats_time = now
                        frames_since_stats = 0
                        bytes_since_stats = 0

                except socket.timeout:
                    # Idle socket timeout check
                    continue
                except Exception:
                    break
        finally:
            heartbeat_running = False


def detect_screen_info() -> Tuple[int, int, float]:
    """Detects primary or default screen geometry (width, height, scale)."""
    # 1. Try hyprctl monitors -j if on Hyprland
    if shutil.which("hyprctl"):
        try:
            r = subprocess.run(["hyprctl", "monitors", "-j"], capture_output=True, text=True, timeout=1.5)
            if r.returncode == 0:
                mons = json.loads(r.stdout)
                if mons and isinstance(mons, list):
                    m = next((m for m in mons if m.get("focused")), mons[0])
                    w = int(m.get("width", 1920))
                    h = int(m.get("height", 1080))
                    scale = float(m.get("scale", 1.0))
                    return w, h, scale
        except Exception:
            pass

    # 2. Try xrandr or default
    return 1920, 1080, 1.0


def main():
    parser = argparse.ArgumentParser(description="OpenDisplay Receiver: act as an external display target")
    parser.add_argument("-p", "--port", type=int, default=DEFAULT_PORT, help=f"TCP port to listen on (default: {DEFAULT_PORT})")
    parser.add_argument("--name", type=str, default="", help="Advertised device name (default: <hostname> (OpenDisplay))")
    parser.add_argument("--width", type=int, default=0, help="Native panel width (default: auto-detected)")
    parser.add_argument("--height", type=int, default=0, help="Native panel height (default: auto-detected)")
    parser.add_argument("--scale", type=float, default=0.0, help="Display scale factor (default: auto-detected)")
    parser.add_argument("--fps", type=int, default=60, help="Max refresh rate (default: 60)")
    parser.add_argument("--fullscreen", action="store_true", help="Open display in fullscreen mode")

    args = parser.parse_args()

    det_w, det_h, det_s = detect_screen_info()
    w = args.width if args.width > 0 else det_w
    h = args.height if args.height > 0 else det_h
    scale = args.scale if args.scale > 0 else det_s
    name = args.name.strip() if args.name else f"{socket.gethostname()} (OpenDisplay)"

    print(f"Starting OpenDisplay Receiver: {name} ({w}x{h}@{scale:.2f}x, {args.fps}fps) on port {args.port}...")

    def on_state(state: str, detail: str):
        print(f"[{state.upper()}] {detail}", flush=True)

    engine = ReceiverEngine(
        name=name,
        port=args.port,
        width=w,
        height=h,
        scale=scale,
        fullscreen=args.fullscreen,
        fps=args.fps,
        on_state=on_state,
    )

    success, msg = engine.start()
    if not success:
        sys.exit(1)

    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("\nStopping receiver...")
    finally:
        engine.stop()


if __name__ == "__main__":
    main()
