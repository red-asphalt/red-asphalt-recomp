---
name: continue-red-asphalt-recomp
description: List the Red Asphalt Recompiled job board (MODERNIZATION_JOBS.md) with status and wait for the user to pick a job. Use when the user wants to continue work on this project.
---

# Continue Red Asphalt Recompiled

1. Read `AGENTS.md`, `documentation/00-status.md` and `MODERNIZATION_JOBS.md`.
2. Show the jobs that are `In progress`, `Review` and `Ready`, grouped by
   category, each with its one-line goal from `jobs/<category>.md`. Mention
   any open handoff notes from `documentation/09-handoff.md`.
3. Recommend one job and say why (dependencies, value, risk).
4. Stop and wait for the user's choice. Listing does not start a job. Do not
   mark anything In progress, edit code, build or launch the game to show the
   list.

Once the user chooses a job: mark it In progress, implement and test it as
`AGENTS.md` describes, log evidence in `jobs/log-YYYY-MM.md`, and present it
for review. Do not commit or push unless asked.
