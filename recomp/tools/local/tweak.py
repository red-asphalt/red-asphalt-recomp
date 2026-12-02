#!/usr/bin/env python3
"""Tweak panel: live view and edit of Red Asphalt's variables (RA30 / RA31).

A small window that talks to the running game's debug server and lists the
variables in tweak_vars.toml (next to this script) with a slider, field,
drop-down or read-out each. Changes apply at once; Lock keeps rewriting a
value every refresh. The camera options need the live camera mode, so start
the game with:

  python recomp/tools/local/run.py --tweak          # game + this panel
  python recomp/tools/local/tweak.py                # panel only (game already
                                                    # running with --tweak or --debug)

Needs only the Python standard library (tkinter).
"""
from __future__ import annotations

import argparse
import json
import socket
import struct
import time
import tkinter as tk
import tomllib
from pathlib import Path
from tkinter import ttk

HERE = Path(__file__).resolve().parent
HUD_CAR, CAR_TABLE = 0x80056520, 0x8005DB28
TRACK_HEAD = 0x800566A0  # RACE: pointer to the loaded track pack's header
RACE_GUARD_ADDR = 0x8007D764
RACE_GUARD = (0x93820A8E, 0x27BDFFC8, 0xAFB40030, 0x3C148005)
TYPES = {"u8": "<B", "s8": "<b", "u16": "<H", "s16": "<h", "u32": "<I", "s32": "<i",
         "car_body": "<I", "car_elem": "<I"}
REFRESH_MS = 250


class Link:
    """Debug-server client. The server answers one request per connection
    and closes it, so every call connects afresh, with short timeouts: the
    panel never blocks for long while the game is starting or gone."""

    def __init__(self, port: int) -> None:
        self.port, self.next_id, self.up = port, 1, False

    def ok(self) -> bool:
        try:
            self.call("frame")
        except ConnectionError:
            return False
        return True

    def call(self, cmd: str, **params) -> dict:
        req = {"id": self.next_id, "cmd": cmd, **params}
        self.next_id += 1
        try:
            with socket.create_connection(("127.0.0.1", self.port), timeout=0.5) as sock:
                sock.settimeout(3.0)
                sock.sendall((json.dumps(req) + "\n").encode())
                buf = b""
                while True:
                    chunk = sock.recv(1 << 20)
                    if not chunk:
                        break
                    buf += chunk
                    if buf.endswith(b"\n"):
                        break
        except OSError:
            self.up = False
            raise ConnectionError("game not reachable")
        for line in buf.splitlines():
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if msg.get("id") in (req["id"], 0) or "ok" in msg:
                self.up = True
                return msg
        self.up = False
        raise ConnectionError("no reply")

    def read(self, addr: int, n: int) -> bytes:
        r = self.call("read_ram", addr=f"0x{addr:08X}", len=n)
        return bytes.fromhex(r.get("hex") or r.get("data") or "")

    def write(self, addr: int, data: bytes) -> None:
        self.call("write_bulk", addr=f"0x{addr:08X}", hex=data.hex().upper())


class Row:
    def __init__(self, panel: "Panel", parent, spec: dict, r: int) -> None:
        self.p, self.spec = panel, spec
        self.cmd = spec.get("command")
        self.kind = spec.get("type", "s32")
        self.widget = spec.get("widget", "label")
        self.editable = self.widget != "label" and self.kind != "vec3"
        self.busy_until = 0.0       # the user is editing: skip refreshes
        self.setting = False        # programmatic update in progress
        self.last_shown = None      # last value put into the widget
        self.addr = None            # resolved guest address (RAM rows)
        self.locked = tk.BooleanVar(value=False)
        self.lock_value = None
        ttk.Label(parent, text=spec["name"]).grid(row=r, column=0, sticky="w", padx=4, pady=1)
        self.var = tk.StringVar()
        if self.widget == "slider":
            self.w = tk.Scale(parent, from_=spec.get("min", 0), to=spec.get("max", 100),
                              orient="horizontal", length=260, showvalue=True,
                              command=lambda _v: self.user_change())
        elif self.widget == "entry":
            self.w = ttk.Entry(parent, textvariable=self.var, width=14)
            self.w.bind("<Return>", lambda _e: self.user_change())
            self.w.bind("<FocusIn>", lambda _e: self.hold(30))
            self.w.bind("<FocusOut>", lambda _e: self.hold(0))
        elif self.widget == "combo":
            self.w = ttk.Combobox(parent, textvariable=self.var, state="readonly", width=24)
            self.w.bind("<<ComboboxSelected>>", lambda _e: self.user_change())
            self.w.bind("<Button-1>", lambda _e: self.hold(5))
            self.options = [(int(o.split(":", 1)[0], 0), o.split(":", 1)[1])
                            for o in spec.get("options", [])]
            self.w["values"] = [lab for _, lab in self.options]
        else:
            self.w = ttk.Label(parent, textvariable=self.var, width=30)
        self.w.grid(row=r, column=1, sticky="w", padx=4)
        self.now = ttk.Label(parent, text="", width=12, foreground="#666")
        self.now.grid(row=r, column=2, sticky="w")
        if self.cmd:
            ttk.Button(parent, text="Reset", width=6,
                       command=lambda: self.send_cmd(spec.get("default", 0))).grid(row=r, column=3)
        elif self.editable:
            ttk.Checkbutton(parent, text="Lock", variable=self.locked,
                            command=self.lock_toggled).grid(row=r, column=3)
        if spec.get("note"):
            ttk.Label(parent, text=spec["note"], foreground="#888",
                      font=("Segoe UI", 8)).grid(row=r + 1, column=0, columnspan=4, sticky="w", padx=14)

    def hold(self, seconds: float) -> None:
        self.busy_until = time.time() + seconds

    # ---- value conversion ---------------------------------------------------
    def widget_value(self):
        if self.widget == "slider":
            return int(float(self.w.get()))
        if self.widget == "combo":
            i = self.w.current()
            return self.options[i][0] if i >= 0 else None
        try:
            return int(self.var.get(), 0)
        except ValueError:
            return None

    def show(self, value, text: str) -> None:
        self.now.config(text=text)
        if time.time() < self.busy_until or value is None:
            return
        self.last_shown = value
        self.setting = True
        try:
            if self.widget == "slider":
                self.w.set(value)
            elif self.widget == "combo":
                idx = next((i for i, (v, _) in enumerate(self.options) if v == value), -1)
                if idx >= 0:
                    self.w.current(idx)
                else:
                    self.var.set(f"(0x{value:X})" if isinstance(value, int) else str(value))
            else:
                self.var.set(str(value))
        finally:
            self.setting = False

    # ---- writes -------------------------------------------------------------
    def user_change(self) -> None:
        if self.setting:
            return
        value = self.widget_value()
        # Tk fires a slider's callback for programmatic moves too: only a
        # value that differs from what the panel showed is a user change.
        if value is None or value == self.last_shown:
            return
        self.hold(1.0)
        self.last_shown = value
        if self.cmd:
            self.send_cmd(value)
        else:
            self.lock_value = value
            self.write(value)

    def send_cmd(self, value: int) -> None:
        if self.spec["key"] == "fov" and 0 < value < 40:
            value = 0
        self.p.command(self.cmd, f"{self.spec['key']}={value}")
        self.hold(0.5)

    def write(self, value: int) -> None:
        if self.addr is None:
            return
        self.p.safe(lambda: self.p.link.write(self.addr, struct.pack(TYPES[self.kind], value)))

    def lock_toggled(self) -> None:
        if self.locked.get():
            self.lock_value = self.widget_value()


class Panel:
    def __init__(self, port: int, vars_path: Path) -> None:
        self.link = Link(port)
        spec = tomllib.loads(vars_path.read_text(encoding="utf-8"))
        self.root = tk.Tk()
        self.root.title("Red Asphalt tweak panel")
        self.root.geometry("640x760")
        self.status = tk.StringVar(value="connecting...")
        top = ttk.Frame(self.root)
        top.pack(fill="x", padx=6, pady=4)
        ttk.Label(top, textvariable=self.status).pack(side="left")
        for a in spec.get("action", []):
            ttk.Button(top, text=a["name"],
                       command=lambda b=a["press"]: self.safe(
                           lambda: self.link.call("press", buttons=b, frames=4))).pack(side="right", padx=2)
        canvas = tk.Canvas(self.root, highlightthickness=0)
        bar = ttk.Scrollbar(self.root, orient="vertical", command=canvas.yview)
        body = ttk.Frame(canvas)
        body.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=body, anchor="nw")
        canvas.configure(yscrollcommand=bar.set)
        canvas.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")
        canvas.bind_all("<MouseWheel>", lambda e: canvas.yview_scroll(-e.delta // 120, "units"))
        self.rows: list[Row] = []
        groups: dict[str, ttk.LabelFrame] = {}
        counts: dict[str, int] = {}
        for v in spec.get("var", []):
            g = v.get("group", "Other")
            if g not in groups:
                groups[g] = ttk.LabelFrame(body, text=g)
                groups[g].pack(fill="x", padx=6, pady=4)
                counts[g] = 0
            self.rows.append(Row(self, groups[g], v, counts[g]))
            counts[g] += 2
        self.root.after(200, self.tick)

    def safe(self, fn):
        try:
            return fn()
        except ConnectionError:
            return None

    def command(self, name: str, args: str = "") -> dict:
        r = self.safe(lambda: self.link.call("mod_cmd", name=name, args=args)) or {}
        reply = r.get("reply", "")
        return dict(kv.split("=", 1) for kv in reply.split() if "=" in kv)

    # ---- refresh ------------------------------------------------------------
    def bases(self) -> dict:
        b = {"abs": 0, "camera": 0x800999F0}
        guard = struct.unpack("<4I", self.link.read(RACE_GUARD_ADDR, 16))
        self.in_race = guard == RACE_GUARD
        if not self.in_race:
            return b
        elem = struct.unpack("<I", self.link.read(HUD_CAR, 4))[0]
        if 0x80000000 <= elem < 0x80200000:
            b["hud_elem"] = elem
            body = struct.unpack("<I", self.link.read(elem + 0x34, 4))[0]
            if 0x80000000 <= body < 0x80200000:
                b["hud_body"] = body
                w1, w2 = struct.unpack("<2I", self.link.read(body + 0x28, 8))
                b["weapon1"], b["weapon2"] = w1, w2
        head = struct.unpack("<I", self.link.read(TRACK_HEAD, 4))[0]
        if 0x80000000 <= head < 0x80200000:
            b["track"] = head
        self.cars = []
        for slot, e in enumerate(struct.unpack("<7I", self.link.read(CAR_TABLE, 28))):
            if e:
                body = struct.unpack("<I", self.link.read(e + 0x34, 4))[0]
                human = struct.unpack("<I", self.link.read(e + 0x04, 4))[0] != 0
                self.cars.append((slot, e, body, "you" if human else "AI"))
        return b

    def tick(self) -> None:
        try:
            self.refresh()
        except ConnectionError:
            self.status.set(f"waiting for the game on port {self.link.port} "
                            "(run.py --tweak or --debug)...")
        except Exception as exc:  # keep the panel alive on odd states
            self.status.set(f"error: {exc}")
        self.root.after(REFRESH_MS, self.tick)

    def refresh(self) -> None:
        if not self.link.ok():
            raise ConnectionError
        self.cars = []
        bases = self.bases()
        frame = self.link.call("frame").get("frame", 0)
        cmd_cache: dict[str, dict] = {}
        live_cam = None
        for row in self.rows:
            s = row.spec
            if row.cmd:
                if row.cmd not in cmd_cache:
                    cmd_cache[row.cmd] = self.command(row.cmd)
                rep = cmd_cache[row.cmd]
                live_cam = rep.get("live") == "1" if row.cmd == "ra_camera" else live_cam
                val = rep.get(s["reply_key"])
                v = int(float(val)) if val not in (None, "") else None
                row.show(v, "" if v is None else str(v))
                row.w.configure(state="normal" if live_cam else "disabled")
                continue
            base_name = s.get("base", "abs")
            if s.get("race", base_name != "abs") and not self.in_race or base_name not in bases:
                row.addr = None
                row.now.config(text="(no race)")
                continue
            row.addr = bases[base_name] + s["offset"]
            if row.kind in ("car_body", "car_elem"):
                opts = [(body if row.kind == "car_body" else e, f"slot {slot} ({who})")
                        for slot, e, body, who in self.cars]
                if opts != getattr(row, "options", None):
                    row.options = opts
                    row.w["values"] = [lab for _, lab in opts]
            if row.kind == "vec3":
                v = struct.unpack("<3i", self.link.read(row.addr, 12))
                row.show(f"{v[0]}, {v[1]}, {v[2]}", "")
                continue
            fmt = TYPES[row.kind]
            v = struct.unpack(fmt, self.link.read(row.addr, struct.calcsize(fmt)))[0]
            if row.locked.get() and row.lock_value is not None and v != row.lock_value:
                row.write(row.lock_value)
                v = row.lock_value
            row.show(v, f"0x{v:X}" if row.kind in ("car_body", "car_elem") else str(v))
        where = "in a race" if self.in_race else "not in a race"
        cam = "" if live_cam else "  |  camera sliders need run.py --tweak"
        self.status.set(f"connected, frame {frame}, {where}{cam}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=4470)
    ap.add_argument("--vars", type=Path, default=HERE / "tweak_vars.toml")
    args = ap.parse_args()
    Panel(args.port, args.vars).root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
