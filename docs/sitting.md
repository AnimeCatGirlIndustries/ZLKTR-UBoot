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
| Loader copy 1, then copy 2 | build 97c90f7b-ab | the build after fa124c35 that lights the backlight later (not built) | the loader store; this repository's main |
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
cannot fetch recovery, and the flash kernel has no kexec.

One write is therefore made from the running release: loader copy 1. After it a plain
restart starts the new loader, which finds the boot server by itself, and every other write
(copy 2, kernel_b, the system volume, kernel_a) is made from recovery as rehearsed. Nothing
else is ever written from the release.

Whether the installed loader would take its server from a proxy answer beside its lease is
unknown. Its build has no setting for it, and it is not tried on the unit.

## Loader copy 1 from the running release

A design. It is not built and not rehearsed; the build id it is rehearsed on is named here
when it is.

Read from the unit, 2026-12-22, read-only, the release from kernel_a running:

| Asked | Found |
|---|---|
| The boot partition | an MTD named `boot`, writable, no bad block; not attached to UBI |
| Naming a restart of the second copy | impossible: no reboot-mode class (the recovery trees alone have it) |
| The tools | BusyBox has `nanddump`, `sha256sum`, `pidof`, `nohup`. `/sbin/mtd-block-write` and `/sbin/recovery-reboot` are absent |
| `/tmp` | tmpfs, 31 MB free, not `noexec` |
| Mounted | the UBI system volume read-only as root; config and data read-write; RAM |
| Running | the supervisor as process 1, and under it one deck program. The image is a development one: its supervisor knows `/run/deck.hold`, and while that file exists it does not start the program and still kicks the watchdog |

Why copy 1 and not copy 2. The release cannot name a restart of the second copy, and a
plain restart starts copy 1. A new copy 2 could not be started from here.

The write is the one recovery makes, unchanged (zlktr-services, `delivery/bootloader.py`):
the same nand-boot package for copy 1, its steps in its order, the position check and the
raw read-back at each step, the other copy read through ECC before the first redirect, this
copy read through ECC before the FCBs return, the environment and both kernel slots read
before and after, the same resume from the same package.

What differs is one admission, "from the release", beside the recovery one. Which applies
is decided by what the unit runs, not by an option, and it relaxes nothing it does not name:

| # | The admission requires | Refused otherwise |
|---|---|---|
| 1 | the release image, by its command line, on the package's target | any image that is neither that nor recovery |
| 2 | a package for copy 1 | a package for copy 2: it could not be started |
| 3 | the bounded block writer staged to `/tmp` from the recovery build in the store, its hash the package's `tools_sha256` writer, run from there; `/tmp` with room and not `noexec` | a writer whose hash differs; never the general `nandwrite` |
| 4 | the boot partition not attached to UBI; everything mounted from a device is on the `ubi` partition; no storage plugged in | boot attached to UBI; a stick mounted |
| 5 | no deck program running: the supervisor holds it (`/run/deck.hold` present, no `deck` process), so nothing is loaded and nothing reads the chip for sound; no library share mounted | a deck program running, the image's own or a delivered one; a share mounted |
| 6 | a whole raw read of the boot partition, twice and equal, kept on the development host with its hash in the journal before the first erase | a read that differs between the two |

There is no named restart, so nothing is armed. The restart afterwards is an ordinary one,
on the owner's word.

The deck is held stopped for the write. The hold file is written, the program is asked to
stop, and the supervisor does not start it again while the file exists; it goes on kicking
the watchdog every 2 s (the driver's period is 60 s). The supervisor is a separate process
from the writer, so the kicks do not depend on how long a step takes; a single step is
bounded at 120 s by its caller and the rehearsal records the longest. The restart after the
write starts the deck again: `/run` is RAM.

Rows 4 and 5 are checked at admission and again immediately before the first erase, with
the other per-step checks.

What runs where. The development host drives the write over SSH, one command for each
step. On the unit, each step is one run of the bounded writer on one staged erase block:
erase, program, exit. All blocks are staged and checked on the unit before the first erase,
so no step needs the host for its bytes. Where the write has got to is not kept in a file:
it is read from the chip, by comparing the boot partition with the package's steps.

| Lost | Then |
|---|---|
| The connection, or the host process, between steps | nothing runs on the unit; the partition is at a step boundary |
| The connection, or the host process, inside a step | the writer on the unit is not tied to the connection and finishes its block, then exits; the partition is at a step boundary. If it is killed with the connection, the block is partial and is the next step's |
| Afterwards | the host, started again with the same package, first waits until no writer runs on the unit and refuses if one still does after 120 s; it never starts a second. Then it finds the position from the chip and writes the remaining steps. A partition that is at none of the package's steps, or differs outside the next step's block, is refused |

What a power cut can leave. The package's order is: each of the four FCB blocks pointed at
copy 2, the first block last; copy 1 block by block; each FCB pointed back at copy 1, the
first block last. The DBBT blocks are not written. The ROM uses the first FCB that
validates, in page order, and an FCB torn by a cut fails its checksum, so at every moment
three of four FCBs are whole and each whole one names a complete copy: the old copy 1
before the redirect is complete, the old copy 2 while copy 1 is written, the new copy 1
once the first FCB returns. `loader-a-states` builds every state a cut can leave in this
write, the cuts inside each FCB block's erase and each of its pages included (442 states on
build fa124c35), names what the ROM starts in each, and boots one of each kind from ROM
reset. That check is of the bytes on the chip and does not depend on which system wrote
them. The worst case is not a cut. It is both copies unreadable, which needs a second fault
during the window in which the unit depends on copy 2: copy 2 is read whole through ECC
immediately before the first redirect, and is not written at any step.

If both copies were unreadable there is no way back in from the network. What is left is
the ROM's USB download and the serial console. Neither has been exercised on this unit: the
console's UART is not wired, and whether the ROM's download can be reached physically has
not been established. That is the risk this one write carries, and it is the same risk the
write of copy 1 carries from recovery.

The rehearsal, on the emulator from a whole-chip snapshot holding what the unit holds
(97c90f7b-ab in both copies, the release and recovery of kernel b895ea0c in the slots, the
installed system volume):

1. The release boots from flash. Copy 1 is written from it by the recovery build's writer:
   that writer on that kernel and its MTD driver is the pairing the unit will run.
2. A plain restart. The console says the new build; recovery is fetched from the boot host.
3. Copy 2 and the rest from recovery, then every region restored byte for byte.
4. The writer cut by a power loss, started from the release, once inside copy 1 and once
   inside an FCB block: each must leave a unit that starts, and the write must resume.
5. The connection killed inside a step of copy 1, then the same package again: the writer
   on the unit is waited for, no second one starts, and the write resumes and completes.
6. Each refusal in the table above, by its own test.

What the rehearsal does not show. The emulator's chip is a file of raw pages behind a model
of the controller and of the BCH block. It computes and checks the same parity, so layout,
order, parity and every byte written are proven. It has no worn cells: no bit errors that
were not injected, so the real margin of the ECC on this chip is not shown; no block goes
bad during a write; and an erase or a program takes no real time, so the length of a step
on the unit, and what the deck's reads would have waited, are not shown. The release
kernel's driver has read this chip at every boot and has written the UBI volumes; it has
not written the boot partition on the unit before. Each block's raw read-back and the
copy's read through ECC after the write are what cover that on the unit itself.

## Before the sitting

| # | What | State |
|---|---|---|
| 0 | The loader rebuilt with the backlight lit late enough (the owner saw white before the picture from a cold start, 2026-12-22); everything below is on that build | not measured, not built |
| 1 | The admission "from the release" in the loader writer, its refusals tested, and the rehearsal ([above](#loader-copy-1-from-the-running-release)) | designed; not built |
| 2 | The system volume built from the deck project's main, in the root store, and named in the run file's `[rollout] system_volume` | not built |
| 3 | The full campaign from the committed run file on the final bytes: `diagnostic`, `utility`, `recovery` with the rollout, `release`, every case, the host quiet (load below 8) | not run on kernel 5673a1b1 in full: `release` passed in full, `recovery` passed for selected cases, the others stand from kernel bb0d9356 ([validation.json](../reference/validation.json)) |
| 4 | The boot server on the development host running with its store set, and the recovery image selected | the owner starts it |
| 4a | The unit's lease held for the whole sitting by this session, holder `power-standby`, taken before step 1 and released after step 13; no other session uses the unit meanwhile | at the sitting |
| 5 | A whole-NAND snapshot of the unit and a loader capture, taken at the sitting from recovery; the rollout rehearsed again from that snapshot if it differs from the rehearsal's start outside `ubi` | at the sitting |

## The steps

Each row is one step. "Word" marks a write or a restart that waits for the owner's word.

| # | Step | Word | Check before going on |
|---|---|---|---|
| 1 | The deck program is held stopped by the supervisor (`/run/deck.hold`); any stick is taken out | | the release answers over SSH; no `deck` process; the unit still up after 3 minutes, so the watchdog is kicked |
| 2 | The boot partition read whole from the release, twice, and kept with the unit's records; the install package for copy 1 and its restore package made from it | | the two reads equal; compared with the rehearsal's start |
| 3 | Loader copy 1, from the release: plan; install | write | the plan names only copy 1's blocks and the FCBs; the copy reads back through ECC as the package says; the environment and both slots unchanged |
| 4 | A plain restart | restart | entered as the first copy; the console says the new build; the new loader fetches recovery from the boot server's answer |
| 5 | A whole-NAND snapshot and loader capture from recovery. Loader copy 2, from recovery as rehearsed | write | as step 3, for copy 2 |
| 6 | A restart naming the second copy | restart | entered as the second copy; the new build; recovery fetched |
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
