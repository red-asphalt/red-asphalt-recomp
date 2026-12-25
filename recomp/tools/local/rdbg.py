#!/usr/bin/env python3
"""Tiny client for the runtime's TCP debug server (JSON lines, 127.0.0.1).

  python recomp/tools/local/rdbg.py ping
  python recomp/tools/local/rdbg.py screenshot path=shot.png
  python recomp/tools/local/rdbg.py press buttons=0xBFFF frames=4
  python recomp/tools/local/rdbg.py mod_cmd name=ra_native
  python recomp/tools/local/rdbg.py quit

Arguments are key=value; numbers (decimal or 0x hex) are sent as numbers.
Start the game with `run.py --debug` (or PSX_DEBUG_SERVER=1). Port: 4470
(game.toml [runtime] debug_port) or --port. See psxrecomp/docs/TCP_COMMANDS.md.
"""
from __future__ import annotations

import json
import socket
import sys
import time


def parse(v: str):
    try:
        return int(v, 0)
    except ValueError:
        return v


READS = {"frame", "read_ram", "ping"}     # safe to send again


class Client:
    def __init__(self, port: int = 4470, timeout: float = 30.0):
        self.port, self.timeout = port, timeout
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=timeout)
        self.buf = b""
        self.next_id = 1

    def _reconnect(self, wait: float = 60.0) -> None:
        try:
            self.sock.close()
        except OSError:
            pass
        deadline = time.time() + wait
        while True:
            try:
                self.sock = socket.create_connection(("127.0.0.1", self.port), timeout=self.timeout)
                self.buf = b""
                return
            except OSError:
                if time.time() > deadline:
                    raise
                time.sleep(0.5)

    def call(self, cmd: str, **params):
        """Send one command; reconnect and resend once if the server dropped
        the connection (it closes one after each command, and can during boot
        and long stalls), a read up to five times (a long checked run polls
        the frame tens of thousands of times)."""
        for left in range(5 if cmd in READS else 1, 0, -1):
            try:
                return self._call(cmd, **params)
            except (ConnectionError, OSError):
                self._reconnect()
        return self._call(cmd, **params)

    def _call(self, cmd: str, **params):
        req = {"id": self.next_id, "cmd": cmd, **params}
        self.next_id += 1
        self.sock.sendall((json.dumps(req) + "\n").encode())
        while True:
            while b"\n" not in self.buf:
                chunk = self.sock.recv(65536)
                if not chunk:
                    raise ConnectionError("debug server closed the connection")
                self.buf += chunk
            line, self.buf = self.buf.split(b"\n", 1)
            if not line.strip():
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                continue          # unsolicited non-JSON output
            # Commands answered on the server's I/O thread (ping) reply with
            # id 0; everything else echoes the request id.
            if msg.get("id") in (req["id"], 0):
                return msg


def connect(port: int = 4470, wait: float = 60.0) -> Client:
    deadline = time.time() + wait
    while True:
        try:
            return Client(port)
        except OSError:
            if time.time() > deadline:
                raise
            time.sleep(0.5)


def main(argv: list[str]) -> int:
    port = 4470
    if argv and argv[0].startswith("--port"):
        port = int(argv[0].split("=", 1)[1]) if "=" in argv[0] else int(argv[1])
        argv = argv[1:] if "=" in argv[0] else argv[2:]
    if not argv:
        print(__doc__)
        return 2
    params = dict(a.split("=", 1) for a in argv[1:])
    c = connect(port)
    print(json.dumps(c.call(argv[0], **{k: parse(v) for k, v in params.items()}), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
