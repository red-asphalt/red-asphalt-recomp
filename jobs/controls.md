# Controls jobs

## RA23 - Modern input

- SDL3 gamepads with analog steering. The game natively supports analog
  wheels: MENUS CTCONFIG has a 3-point calibration (MENUS `0x800705C4`), and
  profiles store controller configuration and calibration. Map a gamepad
  stick to the analog wheel path instead of digital left/right.
- A sensible default keyboard layout (accelerate, brake, weapons, nitro,
  camera) and rebinding through recomp-ui.
- Rumble where the game drives the DualShock motor.

Acceptance: a race is fully playable on keyboard and on a gamepad with
proportional steering; Vanilla keeps digital-pad defaults.

### Findings (2026-12-02)

- The game's analog input is the NeGcon only: the pad converter (main
  `0x80023264`) gives the analog flag, twist (steer, 0x80 centre), I (gas)
  and II (brake) for type 0x23; full I / II / L also set Cross / Square /
  L1. Every other pad, DualShock included, is digital to the game.
  `Race_ApplyPad` steers proportionally from the twist; gas / brake count
  from 0x10. Wheel calibration (CONTROLLER CONFIG) lives in the profile
  tag (`0x8009B3D4..D7`); without one the twist is used as is.
- Shown a NeGcon in the menus with no calibration stored, the game forces
  its CONTROLLER CONFIG screen (main loop phase 0x11).
- The game sends no vibration (pre-DualShock title).

### Status (2026-12-02): Review

- Shipped `src/ra/input.c` (package `redasphalt.controls.input`,
  Modernized only): with a gamepad, player 1 is presented as a NeGcon while
  the RACE overlay is loaded: left stick X -> twist (dead zone 10),
  RT -> I (gas), LT -> II (brake), capped at 0xFE so a full pull does not
  add Square (weapon 1); all buttons pass through; trigger-derived L2 / R2
  released. Menus see the ordinary pad (no calibration screen). Keyboard:
  while racing, Up also accelerates and Down also brakes. Rumble through
  `psx_mod_set_host_rumble`: damage to the player's car (scaled by the
  hit, 10 frames), a wreck hard for 30 frames. `run.py --analog-steering
  off`, `--rumble off`; `mod_cmd name=ra_input` reports.
- Checked live (headless, virtual gamepad `set_input layer=host`; in a
  windowed build that layer is off, and a real controller attached to the
  machine is what the transform sees): from a race-start state, stick 25 /
  50 / 100 % turned the car -5.7 / -14.0 / -22.4 degrees in 22 frames
  (straight 0, D-pad -11.5); RT accelerated, LT braked 53 -> 3. The full
  route title -> race on the virtual gamepad reached the race (menus saw a
  digital pad) and RT drove. Vanilla: transform not registered, the game
  sees a digital pad. DEMO0 digest unchanged.
- Unit test `ra_input` (`tests/native/test_input.c`, run by `build.py
  --test`): stick mapping and dead zone, trigger caps, pass-through,
  analog off, keyboard Up / Down only while racing, rumble rules.
- Owner test on a real controller (2026-12-02): steering and rumble work
  well.
- Not automated: keyboard driving end to end (debug key events do not
  change SDL's keyboard state; the rule is unit-tested) and the feel of the
  rumble.
- Rebinding: the launcher's Controls page (framework); no title defaults
  mechanism exists, hence the in-race arrow-key mapping.

### Status (2026-12-03): Done

Accepted by the owner, 2026-12-03, after testing the v0.1.0 release and the
run.py options.
