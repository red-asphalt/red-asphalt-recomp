# Claude Code instructions

Follow [AGENTS.md](AGENTS.md); it is the single source of agent rules for this
repository. The `/continue-red-asphalt-recomp` skill lists the job board and
waits for a choice.

Quick commands (from the repository root, Windows PowerShell or Git Bash):

```text
python recomp/tools/local/build.py --jobs 12          # generate + build
python recomp/tools/local/build.py --test             # + host oracle tests
python recomp/tools/local/run.py                      # play (Modernized)
python recomp/tools/local/run.py --vanilla            # play the original
python recomp/tools/local/run.py --widescreen off     # Modernized at 4:3 (default 16:9)
python recomp/tools/local/run.py --texture-filter nearest # original texture look (Modernized default xbr, 4x)
python recomp/tools/local/run.py --camera-distance 120 --camera-fov 75 # chase camera (percent / degrees)
python recomp/tools/local/build.py --overlays         # + compile captured overlays (gcc)
python recomp/tools/local/smoke_race.py --hidden-window --check 1   # scripted race + diffcheck
python recomp/tools/local/smoke_race.py --hidden-window --check 1 --fault  # negative control
python recomp/tools/local/run.py --check 1 --debug    # play with differential checks
python recomp/tools/local/rdbg.py mod_cmd name=ra_native
python recomp/tools/local/race_state.py             # live race state (needs --debug run)
python recomp/tools/local/run.py --tweak              # game + tweak panel (live variables, camera)
python recomp/tools/local/demo_scr.py info 0          # decode a demo (DEMO0..2.SCR on the disc)
python recomp/tools/local/demo_run.py recomp/tools/local/demos/example_drive.txt --runs 2 --turbo  # repeatable race
python recomp/tools/local/census.py                   # hot-function census of a demo race (RA11)
python recomp/tools/local/coverage.py --collect smoke demo0 demo1 demo2 menus ending  # coverage report (RA15)
python recomp/tools/local/menu_tour.py                # scripted tour of the menu screens (RA35)
python recomp/tools/local/thunk_gen.py report         # which decomp bodies can be wired, and why not (RA38)
python recomp/tools/local/thunk_gen.py write          # regenerate decomp body ports from decomp_calls.toml (RA38)
python recomp/tools/local/thunk_gen.py accept NAME    # pin a checked body: on by default (RA40)
python recomp/tools/local/c_port.py report            # which matched decomp C translates to bodies, and why not (RA79)
python recomp/tools/local/progress.py --write         # reverse engineering progress, PROGRESS.md (RA74)
python recomp/tools/local/disc_files.py check         # parse every file on the disc; list / info / decode (RA33)
python recomp/tools/local/texture_pack.py extract     # HD texture pack: the disc's textures, one named image each (RA61)
python recomp/tools/local/aot_profile.py --check      # is aot/overlays.json current (RA02 static RACE/MENUS)
python recomp/tools/local/package_release.py          # player release zip in recomp/dist (RA06; needs a clean commit)
```

Double-click launchers for these modes live in `launch/` (`Menu.bat`).
