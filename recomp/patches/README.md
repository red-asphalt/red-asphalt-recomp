# Submodule patches

`build.py` applies each patch to its pinned submodule once. It detects an
already-applied patch with `git apply --reverse --check`.

| Patch | Submodule | Why |
| --- | --- | --- |
| `red-asphalt-framework.patch` | `psxrecomp` @ `c6d850a1` | (1) Lists two upstream test files (added in `85ece313` without a CTest registration) as excused in `runtime/check_test_registration.cmake`; without it the pinned tree fails to configure. (2) Reveal-edge quads (`psx_mod_tag_reveal_edge_quad`) also accept Gouraud quads (GP0 0x38-0x3B): `gp0_exec_shaded_quad` draws the outer band repeating the edge's top and bottom colours. Red Asphalt's explosion flash is four Gouraud quarter-screen quads (RA20). Tests: `ws_reveal_edge_test`, `ws_reveal_edge_exec_test`. (3) `tools/prepare_disc.py` keeps the full cue when one image file holds every track (CloneCD `.img`, single-bin dumps); it used to rewrite a one-track cue, which dropped the nine CD-DA tracks and silenced the race music (RA25). Test: `tools/tests/test_disc_companion.py`. (4) `runtime/src/cdrom.c` keeps authentic CD read timing for movie data read without XA mode: the last delivered sector is STR video (header `0x80010160`) or realtime in its XA subheader; the accelerated-read hold is off for those sectors too. Red Asphalt's after-race panel movie (`AFTRMTH*.STR`, Form 1, no audio) otherwise played at the Modernized x8 read speed (RA26). Test: `cdrom_movie_pacing_test`. (5) `cdrom_state` (debug server) reports CD-DA playback: `cdda` = playing, track, next LBA, track start and end, sectors played; it showed which music track plays and how it ends (RA25). (6) Native-wide: a GP0(80h) VRAM copy of a whole display buffer onto another also copies that buffer's wide-surface rows (`gr_wide_copy_rows`: software, OpenGL with the render thread, Vulkan, recorder; `gpu.c` `ws_nw_copy_framebuffer_rows`). Canonical VRAM has no margin columns, so a fade that copies the front buffer into the back buffer and darkens it (Red Asphalt's race end, main `0x8002290C`) left stale, out-of-step margins (RA20). Test: `ws_wide_copy_rows_test` |
| `red-asphalt-recomp-ui.patch` | `recomp-ui` @ `95bdf28d` | `launcher_imgui.cpp` assigns `path::u8string()` to `std::string`. The runtime target is C++20 (shared cores declare `PUBLIC cxx_std_20`), where `u8string()` returns `std::u8string`, so it does not compile. The patch copies the bytes explicitly, which works in C++17 and C++20 |

Workflow: edit the submodule, run
`python recomp/tools/local/export_framework_patch.py`, then `--check`. The
check verifies each patch is current and applies to a clean worktree of the
pinned commit. When bumping a pin, re-apply, fix, re-export, and drop patches
that upstream has absorbed.
