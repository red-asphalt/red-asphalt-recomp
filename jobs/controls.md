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
