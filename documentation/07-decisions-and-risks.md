# Decisions and risks

## Decisions

| Date | Decision | Why |
| --- | --- | --- |
| 2026-11-30 | Build on upstream RetroPortingToolKit/psxrecomp (`c6d850a1`), not the Alexbeav fork the [Duke project](https://github.com/MusicMonsterMod/duke-nukem-time-to-kill-recomp) pins | Upstream is 3,000+ commits ahead, supports Windows/MinGW, and ships the function-override tier and `psx_mod_set_function_replacement` the hybrid bridge needs (the Duke project added a native-function table in its own framework patch) |
| 2026-11-30 | Keep `recomp/generated/` local, not committed | Generated C is a translation of the retail executable; same policy as the Duke project. Upstream's bundled-release flow commits it; revisit in RA06 |
| 2026-11-30 | Title code registers through `func_override` (direct, always-on in Modernized) rather than mod packages | Simplest path that covers static, overlay and interpreted code alike; package gating for UI toggles can come later |
| 2026-11-30 | Native ports are checked against the original at run time (diffcheck) and against the decomp's C on the host (oracle test) | An AI-written port is only as trustworthy as its checks; both checks have negative controls |
| 2026-11-30 | Ports compare ABI-visible state, not every register | Ported from C, not from instructions; callers are compiled C. Register-exact ports remain possible where a hand-written assembly caller needs them |
| 2026-11-30 | OpenBIOS (bundled, MIT) is the default BIOS backend | No retail BIOS needed to build or play; SCPH1001 stays an option for comparison |

## Risks

| Risk | Mitigation |
| --- | --- |
| Upstream framework moves fast; HEAD failed to configure on 2026-11-30 | Pin exact commits; carry minimal patches; `export_framework_patch.py --check` |
| Overlay code shares addresses (MENUS/RACE) | Every overlay port carries residency guard words and is keyed by unit and address |
| Check runs are slow (6 MiB copied per checked call) | Warm-up plus sampling; check targeted routes, then soak sampled |
| Ports only proven on exercised inputs | Oracle tests with edge cases; route coverage; report counts, not claims |
| Decomp C can be wrong where NON_MATCHING | Prefer matched C; NON_MATCHING bodies need the decomp's review record and the full validation bar |
| The July 2026 experiment hit freezes and unknown dispatches (for example a jump to `0xFFFFFFF8` from `0x8001DA74`) on an older framework | Re-test on the current framework (RA03); record findings with run reports |
| PolyForm Noncommercial license on PSXRecomp | Noncommercial project; check upstream PERMISSIONS.md before any distribution change |
