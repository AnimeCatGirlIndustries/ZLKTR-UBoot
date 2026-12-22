# The next flash sitting

What is to be written to the unit, in what order, what is checked at each step, and what must
be true before the first write. The way of each write, its packages and its way back are in
[cutover](cutover.md); this page is the list for one sitting and is removed when the sitting
is done and [status](status.md) says what the unit holds.

Every write below is its own step and is made only on the owner's word for that step, given
at the sitting. Before every restart: headphones off, the level down. The environment
partition is never written.

## What is to be written

| Region | Holds now | To hold | From |
|---|---|---|---|
| Loader copy 2, then copy 1 | build 97c90f7b-ab | build fa124c35 | the loader store; this repository's main |
| kernel_b | the recovery FIT of kernel b895ea0c | the run file's `recovery-hardware` image on kernel 5673a1b1 | [runs/default.toml](../runs/default.toml) |
| ubi, the system volume | system volume 0f3f9661 | a system volume built from the deck project's main | not built yet; see Before the sitting |
| kernel_a | the release FIT of kernel b895ea0c | the run file's `release-hardware` image on kernel 5673a1b1 | [runs/default.toml](../runs/default.toml) |

What the new loader changes on the unit: it takes its boot server only from a boot server's
answer to its class, so the router names nothing; a plain start reads kernel_a, then
kernel_b; a restart that names the second copy reads kernel_b first; it says its build on
the console. What the new kernel changes: kexec in every variant, the release included.

## How the unit reaches the writers

The installed loader (97c90f7b-ab) takes its boot server from the lease. The router names
none and is not to: nothing about the unit or the development host is set in the router, for
this sitting or any other. The boot server on the development host answers only the new
loader's class. So the installed loader boots the release from kernel_a at every start and
cannot fetch recovery.

The loader copies are therefore written from the running release, over SSH, with recovery's
own write tools delivered to it. The boot partition is not in use while the release runs: its
root is the UBI system volume, read-only. This way is not built yet and has not been
rehearsed; both come before the sitting (below). From step 4 the new loader finds the boot
server by itself and every later write is made from recovery as rehearsed.

Whether the installed loader would take its server from a proxy answer beside its lease is
unknown. Its build has no setting for it, and it is not tried on the unit.

## Before the sitting

| # | What | State |
|---|---|---|
| 1 | The loader writer run from the release over SSH: the write tools delivered, the writer's checks kept (blocks declared, read back through ECC, the other copy readable before copy 1 is touched, the environment and slots unchanged), and an emulator case that installs both copies from a running release and restores them | not built |
| 2 | The system volume built from the deck project's main, in the root store, and named in the run file's `[rollout] system_volume` | not built |
| 3 | The full campaign from the committed run file on the final bytes: `diagnostic`, `utility`, `recovery` with the rollout, `release`, every case, the host quiet (load below 8) | not run on kernel 5673a1b1 in full: `release` passed in full, `recovery` passed for selected cases, the others stand from kernel bb0d9356 ([validation.json](../reference/validation.json)) |
| 4 | The boot server on the development host running with its store set, and the recovery image selected | the owner starts it |
| 4a | The unit's lease held for the whole sitting by this session, holder `power-standby`, taken before step 1 and released after step 13; no other session uses the unit meanwhile | at the sitting |
| 5 | A whole-NAND snapshot of the unit and a loader capture, taken at the sitting from recovery; the rollout rehearsed again from that snapshot if it differs from the rehearsal's start outside `ubi` | at the sitting |

## The steps

Each row is one step. "Word" marks a write or a restart that waits for the owner's word.

| # | Step | Word | Check before going on |
|---|---|---|---|
| 1 | The delivered program the unit runs now is ended (it is a deck program put there by `xs deck`, not the system volume's own). The release keeps running; the write tools are delivered to it | | the release answers over SSH; the delivered tools are the qualified ones by hash |
| 2 | Snapshot and loader capture, taken from the release, kept with the unit's records | | repeated reads equal; compared with the rehearsal's start |
| 3 | Loader copy 2, from the release: install package and its restore package made; plan; install | write | the plan names only copy 2's blocks; the copy reads back through ECC as the package says |
| 4 | Restart naming the second copy | restart | the console says `Build: fa124c35`; the new loader fetches recovery from the boot server's answer |
| 5 | Loader copy 1, from recovery as rehearsed | write | as step 3, for copy 1 and the FCBs |
| 6 | A plain restart | restart | entered as the first copy; `Build: fa124c35`; recovery fetched. |
| 7 | kernel_b: the recovery image | write | the slot reads back as the package says |
| 8 | Nothing served; a restart naming the second copy | restart | recovery starts from kernel_b: `zlktr.source=nand-b` |
| 9 | The system volume: plan must say update; update | write | config and data kept; the save kept with the unit's records |
| 10 | The release served once by TFTP before it goes into a slot. The audio timing and the watchdog's margin are measured here (below) | restart | root mounted, the supervisor and the deck up, held 3 minutes with no reset; no late audio period; the margin inside 60 s. A late period stops the sitting before kernel_a is written |
| 11 | kernel_a: the release image | write | the slot reads back as the package says |
| 12 | Nothing served; a restart, then the owner's power-on from cold. The audio timing and the watchdog's margin are measured again, from flash | restart | the release from kernel_a, warm and cold: `zlktr.source=nand-a`; the figures as at step 10 |
| 13 | Records kept; a whole-NAND snapshot after; the run file's `[rollout] present` and [status](status.md) moved to what the unit holds | | |

The way back from any step is that step's restore package, made before its write
([cutover](cutover.md#the-way-back)).

## Measured at the sitting

None of these has been measured on the unit with these builds. The audio timing and the
watchdog's margin are taken at step 10, before kernel_a is written, and again at step 12; the
rest once the release runs from flash.

| What | How | Passes when |
|---|---|---|
| The display at a cold start | the owner watches the panel from power-on | said: whether white shows before the loader's magenta, or between the magenta and the deck's picture. This settles the loader's display start; a change there is a new loader build and a new sitting |
| Standby | SHIFT with the standby key, no deck playing, the deck run by the supervisor | the unit powers down to the power controller's standby in under a second; said: what is lit |
| Wake | the standby key alone | the unit starts from cold and the deck comes up |
| Standby refused | SHIFT with the standby key while a deck plays | nothing happens; the log says `standby refused: a deck is playing` |
| Audio timing under the release kernel | the audio thread's period wake on its isolated core, read from the deck's own counters over a held run | no late period; the figures recorded with the kernel key |
| The watchdog's margin | the time from the loader's jump to the release's root mounted, from `/bootstage` | well inside the loader's 60 s |
| The boot server's answer | a start with the boot server running and an image selected, then one with it stopped | with it, the image is fetched; without it, `serverip not set` and the slots are read at once |
