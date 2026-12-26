"""Asyncio Source-RCON client for Factorio, written from scratch.

Protocol (little-endian): each packet is
    int32 size | int32 id | int32 type | body + "\\x00\\x00"
where size counts everything after the size field itself.
Types: AUTH=3, AUTH_RESPONSE=2, EXEC_COMMAND=2, RESPONSE_VALUE=0.
On auth the server may first send an empty RESPONSE_VALUE packet, then an
AUTH_RESPONSE; a failed auth is AUTH_RESPONSE with id == -1.

This client never pipelines: one command at a time, waiting for the packet
whose id matches. Replies may arrive out of order while a player is online,
so matching by id (not by arrival order) is the only safe rule.
"""

from __future__ import annotations

import asyncio
import struct

AUTH = 3
AUTH_RESPONSE = 2
EXEC_COMMAND = 2
RESPONSE_VALUE = 0
MAX_PACKET = 8 * 1024 * 1024


class RconError(Exception):
    """sent=True: the command reached the server, so it may have run."""

    def __init__(self, message: str, sent: bool = False):
        super().__init__(message)
        self.sent = sent


def encode_packet(req_id: int, kind: int, body: str) -> bytes:
    payload = struct.pack("<ii", req_id, kind) + body.encode("utf-8") + b"\x00\x00"
    return struct.pack("<i", len(payload)) + payload


def decode_packet(data: bytes) -> tuple[int, int, bytes]:
    """Decode one packet payload (without the leading size field)."""
    if len(data) < 10:
        raise RconError(f"malformed RCON packet (payload {len(data)} bytes)")
    req_id, kind = struct.unpack("<ii", data[:8])
    return req_id, kind, data[8:-2]


class RconClient:
    def __init__(self, host: str, port: int, password: str, timeout_s: float = 15.0):
        self.host, self.port, self.password, self.timeout_s = host, port, password, timeout_s
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._lock = asyncio.Lock()
        self._next_id = 1

    @property
    def connected(self) -> bool:
        return self._writer is not None and not self._writer.is_closing()

    def _alloc(self) -> int:
        i = self._next_id
        self._next_id = 1 if i >= 0x7FFFFFFE else i + 1
        return i

    async def _read_packet(self) -> tuple[int, int, bytes]:
        assert self._reader is not None
        head = await self._reader.readexactly(4)
        (size,) = struct.unpack("<i", head)
        if size < 10 or size > MAX_PACKET:
            raise RconError(f"malformed RCON packet (size={size})")
        data = await self._reader.readexactly(size)
        return decode_packet(data)

    async def connect(self) -> None:
        if self.connected:
            return
        self.close()
        try:
            self._reader, self._writer = await asyncio.wait_for(
                asyncio.open_connection(self.host, self.port), self.timeout_s
            )
        except (OSError, asyncio.TimeoutError) as e:
            self.close()
            raise RconError(f"cannot connect to RCON at {self.host}:{self.port}: {e}") from e
        auth_id = self._alloc()
        self._writer.write(encode_packet(auth_id, AUTH, self.password))
        await self._writer.drain()
        try:
            while True:
                req_id, kind, _ = await asyncio.wait_for(self._read_packet(), self.timeout_s)
                if kind != AUTH_RESPONSE:
                    continue  # some servers send an empty RESPONSE_VALUE first
                if req_id == -1:
                    raise RconError("RCON auth failed - wrong password?")
                return
        except RconError:
            self.close()
            raise
        except (asyncio.TimeoutError, asyncio.IncompleteReadError, OSError) as e:
            self.close()
            raise RconError(f"RCON auth failed: {e!r}") from e

    async def exec(self, command: str) -> str:
        """Run one console command and return its full response text."""
        async with self._lock:
            if not self.connected:
                await self.connect()
            assert self._writer is not None
            cmd_id = self._alloc()
            self._writer.write(encode_packet(cmd_id, EXEC_COMMAND, command))
            try:
                await self._writer.drain()

                async def reply() -> bytes:
                    while True:
                        req_id, _, body = await self._read_packet()
                        if req_id == cmd_id:
                            return body

                body = await asyncio.wait_for(reply(), self.timeout_s)
            except (asyncio.TimeoutError, asyncio.IncompleteReadError, OSError) as e:
                self.close()  # stream position unknown; drop the connection
                raise RconError(f"RCON command failed: {e!r}", sent=True) from e
            return body.decode("utf-8", errors="replace")

    def close(self) -> None:
        if self._writer is not None:
            try:
                self._writer.close()
            except Exception:
                pass
        self._reader = self._writer = None
