# Disc and integrity

## Supported disc

Red Asphalt, USA, **SLUS-00282** (Interplay, 1997). The reference dump is a
CloneCD image (`.img` + `.ccd` + `.sub`) with a 10-track `.cue`: track 1
MODE2/2352 data plus nine CD-DA audio tracks.

| Item | Value |
| --- | --- |
| image size | 743,777,664 bytes |
| image MD5 | `b9963a90cfc33186f31b815661be8fc5` |
| image SHA-1 | `e390a2f5ecf3e1923fa85032df8f6519a4908f34` |
| TOC fingerprint (`psxrecomp-toc-v1`) | `1ac18a80c64098d65d6d33f50dff08132fb75330b74a49ba5697cc2a1a23910a` |
| `SLUS_002.82` SHA-256 | `44316298fa3c043d34288574ac18250efa86d13a1450e5788421dc7898f0346b` |
| `OVRL/RACE.BIN` SHA-256 | `776172507a4d362586aea915bd3a766f90b6e242e047c1490b7caf3bc2e99f5c` |
| `OVRL/MENUS.BIN` SHA-256 | `c0aa6284c0cfb727e6d4c8ba9fea2f670dc7f6182b503b4e1e38c1605dad9d3d` |
| `OVRL/RACE.SDA` SHA-256 | `be21e47e5f67f37c4ac7a2cd7866077578b3c87ce9294d0d0c2c8dd5cff784fc` |
| `OVRL/MENUS.SDA` SHA-256 | `44a0639022ccfab2910ab11aea3768f750dcae1e3909380e16c308066bc6946a` |

The file hashes are the ones the matching decomp records in
`decomp/config/targets.json`, so both projects pin the same inputs.

PS-X EXE header: `pc0 0x8003DD38`, `t_addr 0x80010000`, `t_size 0x44800`,
stack `0x801FFFF0`.

## Policy

- The disc stays in `game/` (gitignored). `build.py` stages a working copy in
  `recomp/disc/` (gitignored) for the recompiler and runtime.
- The binding check is the boot executable's SHA-256: a dump whose
  `SLUS_002.82` differs is a different build and is refused. Whole-image
  hashes vary with dump format, so `--verify-image` only warns.
- No retail bytes, generated C, BIOS or extracted assets are committed.
  Native ports are new code that cites the decomp, not copies of game data.
