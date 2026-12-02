# Audio jobs

## RA25 - CD-DA music and mix

The disc carries nine CD audio tracks, the race music. Verify track
selection, looping and volume against the original. Check the SPU and CD-DA
mix balance and resampling quality.

### Status (2026-12-01)

- Race music was silent: disc preparation wrote a one-track cue for the
  single-file CloneCD image, so the runtime saw no audio tracks. Fixed in
  the framework's `prepare_disc.py` (framework patch item 3, with a test);
  the working cue now lists all ten tracks.
- Evidence (`audio_stats`, `cd_in` tap, scripted route into a race): with
  the one-track cue `cd_in` stops at race start (0 frames over 900 race
  frames); with the ten-track cue it streams about 44,100 frames/s, mostly
  audible, peak 32767.
- Open: per-track selection against the original, looping at track end,
  CD-DA versus SPU volume balance, resampling quality.
