# Multiplayer jobs

## RA28 - Two-player split-screen and netplay feasibility

Verify local two-player split-screen with two controllers. The framework
offers rollback netplay for multi-player titles. Assess whether Red
Asphalt's two-player mode is deterministic enough for it. `game.toml`
already carries the disc gates (10 tracks, TOC fingerprint).

### Research (2026-12-02, with RA03)

Red Asphalt's TWO PLAYER mode looks like a link-cable game (two consoles,
two screens), not split-screen:

- The VBlank pad reader (main `0x800239EC`) reads port 1 only (it unwraps a
  multitap there and still takes its first pad); nothing reads the port-2
  pad buffer `0x80099708` after `InitPAD`.
- `Race_FeedPads` drives the second human car (`D_80056524`) from a link
  packet (`0x80099428`: count + pad entries), not from a pad.
- The menus carry "ESTABLISHING LINK...", "NO LINK CABLE!" and the two-player
  / link states (MENUS `func_8005FFE8`, decomp B105).
- With a second pad connected on port 2 (debug server), the title keeps TWO
  PLAYER unavailable. The decomp project never reached the mode either.
- The framework emulates no link cable: SIO1 has no device (`sio.c`).

So "split-screen on two controllers" is not something the game offers.
Options, all larger than a title job: emulate SIO1 and connect two runtime
instances (same machine, two windows, or over the network, which is
roughly how the original was played), or build a split-screen mode from
scratch.

Decision (owner, 2026-12-02): two-player is left out for now; RA28 is
parked. SIO1 link emulation between two instances is the route if it is
picked up again.

Prior art: Dedok179 has shown a
[two-player mode](https://www.youtube.com/watch?v=0Wf_MkcQ6kw) and a
[multiplayer project](https://www.youtube.com/watch?v=6mg6Zr_d_vA) for the
original game ([references](../documentation/10-references.md)). Study how
they drive the second car before choosing a route.
