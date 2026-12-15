#!/usr/bin/env python3
"""XXH3-64 (unseeded, default secret) in plain Python (RA61).

The texture pack loader names a texture by the XXH3-64 hash of its native
VRAM words, low byte first (recomp/psxrecomp/docs/DUCKSTATION_TEXTURE_FORMAT.md).
texture_pack.py computes the same names from the disc without a compiled
module. Written from the algorithm of xxHash v0.8.3
(https://github.com/Cyan4973/xxHash/tree/v0.8.3, BSD-2-Clause), whose
unmodified header the framework vendors as runtime/third_party/xxhash.h; the
default secret below is that header's XXH3_kSecret. The tool tests check it
against the vectors in that format document.
"""
from __future__ import annotations

import struct

M64 = (1 << 64) - 1
P32_1, P32_2, P32_3 = 0x9E3779B1, 0x85EBCA77, 0xC2B2AE3D
P64_1, P64_2, P64_3 = 0x9E3779B185EBCA87, 0xC2B2AE3D27D4EB4F, 0x165667B19E3779F9
P64_4, P64_5 = 0x85EBCA77C2B2AE63, 0x27D4EB2F165667C5
PMX1, PMX2 = 0x165667919E3779F9, 0x9FB21C651E98DF25

SECRET = bytes.fromhex(
    "b8fe6c3923a44bbe7c01812cf721ad1cded46de9839097db7240a4a4b7b3671f"
    "cb79e64eccc0e578825ad07dccff7221b8084674f743248ee03590e6813a264c"
    "3c2852bb91c300cb88d0658b1b532ea371644897a20df94e3819ef46a9deacd8"
    "a8fa763fe39c343ff9dcbbc7c70b4f1d8a51e04bcdb45931c89f7ec9d9787364"
    "eac5ac8334d3ebc3c581a0fffa1363eb170ddd51b7f0da49d316552629d4689e"
    "2b16be587d47a1fc8ff8b8d17ad031ce45cb3a8f95160428afd7fbcabb4b407e")
STRIPE, RATE = 64, 8
STRIPES_PER_BLOCK = (len(SECRET) - STRIPE) // RATE          # 16
BLOCK = STRIPE * STRIPES_PER_BLOCK                           # 1024


def _r64(b: bytes, o: int) -> int:
    return struct.unpack_from("<Q", b, o)[0]


def _r32(b: bytes, o: int) -> int:
    return struct.unpack_from("<I", b, o)[0]


def _rotl(x: int, r: int) -> int:
    return ((x << r) | (x >> (64 - r))) & M64


def _fold(a: int, b: int) -> int:
    p = a * b
    return (p ^ (p >> 64)) & M64


def _avalanche64(h: int) -> int:
    h ^= h >> 33
    h = (h * P64_2) & M64
    h ^= h >> 29
    h = (h * P64_3) & M64
    return h ^ (h >> 32)


def _avalanche(h: int) -> int:
    h ^= h >> 37
    h = (h * PMX1) & M64
    return h ^ (h >> 32)


def _rrmxmx(h: int, n: int) -> int:
    h ^= _rotl(h, 49) ^ _rotl(h, 24)
    h = (h * PMX2) & M64
    h ^= (h >> 35) + n
    h = (h * PMX2) & M64
    return h ^ (h >> 28)


def _mix16(b: bytes, o: int, so: int) -> int:
    return _fold(_r64(b, o) ^ _r64(SECRET, so), _r64(b, o + 8) ^ _r64(SECRET, so + 8))


def _short(b: bytes) -> int:
    n = len(b)
    if n > 8:
        lo = _r64(b, 0) ^ (_r64(SECRET, 24) ^ _r64(SECRET, 32))
        hi = _r64(b, n - 8) ^ (_r64(SECRET, 40) ^ _r64(SECRET, 48))
        swapped = int.from_bytes(lo.to_bytes(8, "little"), "big")
        return _avalanche((n + swapped + hi + _fold(lo, hi)) & M64)
    if n >= 4:
        v = _r32(b, n - 4) + (_r32(b, 0) << 32)
        return _rrmxmx(v ^ (_r64(SECRET, 8) ^ _r64(SECRET, 16)), n)
    if n:
        c = (b[0] << 16) | (b[n >> 1] << 24) | b[n - 1] | (n << 8)
        return _avalanche64(c ^ (_r32(SECRET, 0) ^ _r32(SECRET, 4)))
    return _avalanche64(_r64(SECRET, 56) ^ _r64(SECRET, 64))


def _accumulate(acc: list[int], b: bytes, o: int, so: int) -> None:
    data = struct.unpack_from("<8Q", b, o)
    keys = struct.unpack_from("<8Q", SECRET, so)
    for i in range(8):
        v = data[i]
        k = v ^ keys[i]
        acc[i ^ 1] = (acc[i ^ 1] + v) & M64
        acc[i] = (acc[i] + (k & 0xFFFFFFFF) * (k >> 32)) & M64


def _scramble(acc: list[int]) -> None:
    keys = struct.unpack_from("<8Q", SECRET, len(SECRET) - STRIPE)
    for i in range(8):
        a = acc[i]
        a ^= a >> 47
        acc[i] = ((a ^ keys[i]) * P32_1) & M64


def _long(b: bytes) -> int:
    n = len(b)
    acc = [P32_3, P64_1, P64_2, P64_3, P64_4, P32_2, P64_5, P32_1]
    blocks = (n - 1) // BLOCK
    for blk in range(blocks):
        for s in range(STRIPES_PER_BLOCK):
            _accumulate(acc, b, blk * BLOCK + s * STRIPE, s * RATE)
        _scramble(acc)
    stripes = ((n - 1) - BLOCK * blocks) // STRIPE
    for s in range(stripes):
        _accumulate(acc, b, blocks * BLOCK + s * STRIPE, s * RATE)
    _accumulate(acc, b, n - STRIPE, len(SECRET) - STRIPE - 7)
    r = (n * P64_1) & M64
    for i in range(4):
        r = (r + _fold(acc[2 * i] ^ _r64(SECRET, 11 + 16 * i),
                       acc[2 * i + 1] ^ _r64(SECRET, 11 + 16 * i + 8))) & M64
    return _avalanche(r)


def xxh3_64(b: bytes) -> int:
    """XXH3_64bits(b) with seed 0."""
    n = len(b)
    if n <= 16:
        return _short(b)
    if n <= 128:
        acc = (n * P64_1) & M64
        if n > 32:
            if n > 64:
                if n > 96:
                    acc += _mix16(b, 48, 96) + _mix16(b, n - 64, 112)
                acc += _mix16(b, 32, 64) + _mix16(b, n - 48, 80)
            acc += _mix16(b, 16, 32) + _mix16(b, n - 32, 48)
        acc += _mix16(b, 0, 0) + _mix16(b, n - 16, 16)
        return _avalanche(acc & M64)
    if n <= 240:
        acc = (n * P64_1) & M64
        for i in range(8):
            acc += _mix16(b, 16 * i, 16 * i)
        end = _mix16(b, n - 16, 136 - 17)
        acc = _avalanche(acc & M64)
        for i in range(8, n // 16):
            end += _mix16(b, 16 * i, 16 * (i - 8) + 3)
        return _avalanche((acc + end) & M64)
    return _long(b)


def words_hash(words: bytes) -> str:
    """The loader's 16-digit name field for packed little-endian words."""
    return "%016X" % xxh3_64(words)
