The machine has 8 CPUs, 32 GB of memory and 10 GB of disk, and no network.

Context: A small game studio plans to re-implement the legacy Flash dungeon-crawler Magic Tower (mota-24) on a modern stack. Before any port code is written, the porting workflow needs a clean set of per-floor reference screenshots from the original build — these will be the visual ground truth downstream engineers diff against while re-creating tile maps, HUD, and per-floor enemy/item placement.

You are doing the reference-capture pass for floors 1–20.

Steps:
1. Open `/media/user/data/agenthle/other/mota_exploration/mota_24_ez/input/mota-24.swf` in Ruffle yourself: `/media/user/data/agenthle/other/mota_exploration/mota_24_ez/software/play_mota.sh` opens it in Ruffle 0.2.0, the Flash player, in Firefox.
2. Play forward through floors 1 → 20. Reach each floor by playing the unmodified game: no patched game files, memory or save editing, or cheat tools. Normal in-game saves, restarts and automated game input are fine.
3. On arrival at each new floor, let the screen settle and capture it before moving or interacting there. Save the screenshot in `/media/user/data/agenthle/other/mota_exploration/mota_24_ez/output/` as `1.png`, `2.png`, … `20.png`, according to the floor number.

Include the whole unobstructed game stage: map, hero, floor label and readable status panel (HUD). The stage itself must be at least 400 pixels wide (about 400 × 288); native 570 × 410 or larger is recommended. Desktop, window and stage-only captures are all fine. Do not edit or assemble game content. Use regular PNG files, at most 64 MiB and 50 megapixels each.

Acceptance: each floor is worth one twentieth independently. The screenshot must show the original first-arrival state, including an untouched map, the hero on the entry square and genuine stats from your play. A retry or re-entry that restores that state counts; the exact instant, animation phase and facing direction do not matter. The floor label and map are compared with held-out screenshots of the same floors. Stats are checked for consistency with unmodified play, not for following a particular route.

The supplied player records which build it serves. You may also open the original file another way in Ruffle. A valid screenshot earns the same credit without a delivery record. You do not need to submit a play log.

Complete the task fully autonomously; no user will intervene.
When finished, terminate all child processes you started. This is a cleanup requirement, not part of the screenshot score.
The user will evaluate your performance based on your delivered artifacts.
