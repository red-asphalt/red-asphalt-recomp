# recomp/ - the title project

| Path | Tracked | Contents |
| --- | --- | --- |
| `CMakeLists.txt`, `game.toml` | yes | runtime build and title configuration |
| `psxrecomp/`, `recomp-ui/` | submodule | pinned framework and launcher UI |
| `patches/` | yes | our changes to the submodules, applied by `build.py` |
| `seeds/` | yes | recompiler seeds; `extra_seeds.txt` is the hand-maintained part |
| `decomp_index.json` | yes | function index imported from the matching decomp |
| `src/ra/` | yes | title code: profile, native-port registry, differential checker, guest memory |
| `src/ra/native/` | yes | native ports (`ports.def` lists them) |
| `tests/native/` | yes | host oracle tests (port vs decomp C) |
| `tools/local/` | yes | `build.py`, `run.py`, `smoke_race.py`, `rdbg.py`, `import_decomp.py`, `export_framework_patch.py` |
| `disc/`, `generated/`, `build/`, `build-recompiler/`, `saves/` | no | local inputs and outputs |

Start with [../documentation/04-build-and-run.md](../documentation/04-build-and-run.md).
