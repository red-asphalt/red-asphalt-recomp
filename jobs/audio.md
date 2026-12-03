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

### Status (2026-12-02): selection, looping, volume

- The debug server's `cdrom_state` now reports CD-DA playback (`cdda`:
  track, LBA, track start / end, sectors played; framework patch item 5).
- Selection: the music setting `0x800543A9` (0 random, 1..9) plays disc
  track setting + 1; setting 1 played track 2. The race moves the setting
  to the next song at race end (decomp `Music_NextTrack`, wraps to 1).
- Track end: the game never sets auto-pause (drive mode 0x00), so the
  drive plays on into the next song (track 2 -> 3 observed), as the
  hardware does. The game's own restart (`Music_Update`, play bit dropped)
  fires only at the disc end: with setting 9 the drive stopped after
  track 10 and the game started track 10 again. Both match the original;
  nothing to change in Vanilla.
- Volume: the race sets the SPU CD input volume to music volume << 8
  before starting the song (`CdVolumeSet`); the runtime mixes CD input at
  that register gain with the voices (hardware model), 44.1 kHz on both
  sides, so there is no resampling before the host device.
- Map: documentation/06-game-state-map.md, "Race music (CD audio)".
- Open, owner ear check: overall level of the music against the effects
  at the default volumes on a real speaker.

### Status (2026-12-03): Done

Accepted by the owner, 2026-12-03, including the ear check of the mix.
