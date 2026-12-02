# game/ - your own disc goes here

Put your own dump of **Red Asphalt (USA), SLUS-00282** in this folder. A
subfolder is fine. Everything here except this README is gitignored, and
nothing from the disc is ever committed or distributed.

Accepted layouts:

- `.cue` + `.bin` (Redump style), or
- CloneCD `.img` + `.ccd` + `.sub` with a `.cue` that names the `.img`.

The data track must contain `SLUS_002.82` with SHA-256
`44316298fa3c043d34288574ac18250efa86d13a1450e5788421dc7898f0346b`.
The build checks this. The reference dump is a 10-track image: one data
track and nine CD audio tracks. The audio tracks are the in-race music.

PAL and Japanese releases are different builds and are not supported.

`python recomp/tools/local/build.py` finds the first matching `.cue` here.
Pass `--disc <path-to.cue>` to use a dump stored somewhere else.
