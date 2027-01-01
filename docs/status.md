# Current status and remaining work

## Last recorded hardware configuration (2027-01-01)

| Region | Holds | Since |
|---|---|---|
| Loader copy 1 | build 0f33bab8: as copy 2's below, with the panel lit once, after its picture, and the backlight at 20 kHz | 2027-01-01 |
| Loader copy 2 | build 0c45dcf8: the boot server from its answer to the loader's class, then TFTP (skipped with no link on any of the switch's jacks), then kernel_a, then kernel_b; no factory address record needed; the display from the board tree. Kept as the way back: a start from it shows white before the picture | 2026-12-24 |
| kernel_a | the release FIT of kernel 6820ceec (no ramdisk; root `ubi0:system`, the supervisor's development plan with SSH; kexec) | 2027-01-01 |
| kernel_b | the recovery FIT of kernel 6820ceec (root 94b8ecc7) | 2027-01-01 |
| ubi | system volume 7973e579 (zlktr-xz b4a29e7b); config and data kept since the flash root was laid out | 2027-01-01 |
| env | the unit's identity, never written | stock |

With nothing served by TFTP the unit boots the release from kernel_a. Seen on the unit: the
magenta frame recorded as lit cleanly warm and cold (contradicted since: white at a cold start on 2026-12-23 and 2026-12-24, and gone with build 0f33bab8, [display](display.md)); the kernel holds the handed-over
display (simpledrm, then imx-drm) through its turning off of unused clocks; SSH, the supervisor
and the deck up; the release taking the watchdog over. How it got there, step by step, with the
way back from every point, each with its restore package made before the write, is [cutover](cutover.md).

## What is proven where

| Area | Emulator (from captured ROM reset) | Unit |
|---|---|---|
| ROM and loader copies | the ROM's choices on the captured ROM; every interrupted loader write (about 900 states) starts a known loader | both copies installed and restored several times through the declared-bytes writer; copy-2 selection and primary entry |
| Network boot | DHCP and TFTP, missing and corrupted files, no link, five ARP tries | TFTP boots on every restart of the sittings; the no-link skip to kernel_a; the TFTP window |
| Kernel slots | reading, ECC, bad blocks, corrupt FITs, fallback A to B, the writers with power cuts | kernel_b and kernel_a written and booted; fallback from a rejected kernel_a to kernel_b |
| Display and backlight | the mode and clocks from the tree; the 336 pad values read back; PWM1 at 64 % | white before the picture at a cold start and a wake, clean at a restart with the power kept, up to build 0c45dcf8; clean to magenta on build 0f33bab8 at two power-ons and a wake from standby ([display](display.md)); its 20 kHz kept by the kernel whose tree has it (6820ceec: 32,046 of 50,000 ns read back); the hand-over held by every kernel variant |
| Release from flash | booted from kernel_a, held 3 minutes, SSH login, writes only inside ubi | booted, SSH, the supervisor and the deck |
| The cut-over and its way back | the whole path, from the unit's own snapshot and from a chip built to hold what the unit holds; restores byte for byte outside ubi | done on the unit, step by step |

The emulator is not the hardware: it proves logic, order and the ROM's rules, not DDR margins,
panel timing or the unit's network ([testing](testing.md#evidence-and-its-limits)).

## Evidence by loader build

The four full suites (diagnostic, utility, recovery, release) passed on build 0c45dcf8, now
in copy 2 (2026-12-23; the entries of the release and utility suites in
validation.json have since been replaced by their passes on 64ac92ac, as a suite's entry is
its last full pass). The recovery suite's 33 cases are held as three selected runs (21, 10 and 2
cases) beside an older full pass, because one run of all of them exceeds the two hours a
background run is allowed here.
Build 64ac92ac differs in the board's display code and one video driver option; every case has
passed on it, as below.
Since 2026-12-26 the machines run on the emulator's counted clock ([testing](testing.md#the-machines-clock)).
The change that moved them reached the harness, its tests, the run file's emulator and these
documents, not the loader.
Where each case last passed on that clock, by the commit whose `xzboot` sources its record in
validation.json names (a case another needs first, such as `loader-install`, is in that one's
evidence):

| Sources | Cases |
|---|---|
| df5bd475, with zlktr-services cb2c1cb (2026-12-27 and 28) | `loader-a-install`, `loader-a-faults` (the way back after a cut, whole), 12 `auto-*` cases, `kernel-install-a`, `loader-states`, `loader-a-states`, 17 cases of diagnostic |
| a3e406ab | `release-write` |
| e7002047, the last of the clock's change | `auto-linux-hang`, `loader-install`, `loader-faults`, `loader-install-lost`, `kernel-install`, `kernel-faults`, `release-write-admitted`, `release-write-refused` |
| 1e9a56e4, before the waits on SSH and on services runners took their last form | the two cut cases of `release-write`, `recovery-tftp`, `auto-slot-b`, `auto-tftp-missing`, `auto-server-missing`, `primary-stop`, `slot-a`, `secondary-cycle`, `hub-no-link`; the utility and release suites |

Every case has passed on that clock, on loader build 64ac92ac (emulator v20261226-2); `rollout`
last on 0f33bab8 (emulator v20261231-1).

Build 0f33bab8 differs from 64ac92ac in the backlight's period, levels and default in the
board tree, the power controller's name there, and 64-bit arithmetic in U-Boot's
pwm-backlight driver. What ran on it (2026-12-31 and 2027-01-01, emulator v20261226-2, kernel 5673a1b1, all
passed; the `selected` records of build manifest d68c0303 and the one of `loader-install-lost`):

| What | Shows |
|---|---|
| `loader-install-lost` | the write as it was then made on the unit: from a chip holding what the unit holds (0c45dcf8 in both copies, the release and recovery in the slots), copy 1 written from recovery, the host's writer killed in a step, the same package finishing it, the new loader starting and fetching recovery, the whole chip then the start with the package's boot partition |
| `loader-a-install`, `loader-a-faults`, `loader-states`, `loader-a-states` | the write, its power cut and its way back, and every interrupted state, from the stock loader's and the 2026-11-22 loader's chip |
| the 20 diagnostic cases, `recovery-tftp`, 15 `auto-*` cases, `primary-stop`, both release cases | the boot paths; in the 17 cases that record it (16 diagnostic, `recovery-tftp`), PWM1 enabled at 64 % with period 3298 and sample 2115 |

Every interrupted state of that write from the unit's own contents (the start chip 7152b41b6f22
of `loader-install-lost`) was also checked, on 2026-12-31 and again on 2027-01-01, by the same
model as `loader-a-states` but a script that is not kept: 12 steps, 442 states, each starting a
complete loader, 0c45dcf8 or the new one. The count equals that of `loader-a-states` because the
steps are the same; the starting chip is not.

Not run on 0f33bab8: `release-write` and its cases, `auto-linux-hang`,
`loader-install`, `loader-faults`, the kernel-slot writers and the utility suite. The write was
made from recovery and changed copy 1 only; the last passes of those cases are on 64ac92ac,
above. `rollout` ran on it afterwards, with kernel 6820ceec ([below](#the-write-of-kernel-6820ceec-on-the-unit-2027-01-01)). So the full suite did not run on this build: the coordinating session decided that on
2026-12-31, for this build alone, because the difference between the builds is the backlight.
The rule in [testing](testing.md) stands for every other.

Build 410c3644, the 65,531-level setting before the overflow was fixed, would light the panel
near full current and is never to be written; it was packaged for tests and not published.
Build 2f225ed5, the 3,300-level setting with the same unfixed driver, lights the panel rightly
(the product fits in 32 bits there). It was published, is void, and 0f33bab8 takes its place.

The 20 kHz lasts past the loader only under a kernel whose tree has it. Kernel 6820ceec, in
both slots since 2027-01-01, has it: the release started from flash reads 32,046 of 50,000 ns
back from PWM1, the loader's 64 %. Kernel 5673a1b1, in both slots before, has 20,000 ns and 248
levels: it takes PWM1 from period 3298 and sample 2115 to 1318 and 846, the same 64 % at 50 kHz.

`rollout` on df5bd475 ran its last step, which the passes before it had skipped: the UBI
partition, updated and then restored from the update's save, attaches with 1840 blocks good,
none bad or corrupted, no UBI warning and no write.

## The write of build 0f33bab8 on the unit, 2027-01-01

From recovery (kernel 5673a1b1, over TFTP), on the owner's word, copy 1 alone: 12 steps in
24 s, each read back; copy 2, the environment and both kernel slots byte for byte as
before. The capture taken first held the same boot partition, `kernel_b` and environment as
the last capture of the 2026-12-24 sitting, and `kernel_a` as written after that capture. Then three starts with the power off before them, the boot
server serving the deck's image on kernel 6820ceec: two power-ons by the switch and a wake
from standby, each clean to magenta (the owner). The logs of the second power-on and the
wake were read: loader 0f33bab8, a cold start, the config and data volumes mounted with
no recovery. The first power-on's log was not read. Not done on the unit with this build: a
start with no network, a start from copy 2. Its starts from flash with nothing served are below.

## The write of kernel 6820ceec on the unit, 2027-01-01

On the owner's word, given once in the session that made it for a list naming each write and
restart, in the order `rollout` rehearsed it that morning on
loader 0f33bab8 (emulator v20261231-1, the record in validation.json: every step and the whole
way back, the chip outside `ubi` then byte for byte the start's). The rehearsal wrote loader
copy 1 as well; on the unit that was done before, above. It did not start the recovery written to
kernel_b; `rollout` does since, and passed whole again the same day, after the write, with every
start's loader checked (the later record). Each slot's restore package was made
from a fresh capture before its write, and the system volume's old contents were saved first.

| Step | Result |
|---|---|
| The new recovery by TFTP | up |
| kernel_b, from recovery | 30 blocks, each read back; the boot partition, the environment and kernel_a unchanged |
| The system volume | updated to 7973e579, config and data kept |
| The release by TFTP, on the new system volume | held more than four minutes with no reset |
| kernel_a, from recovery by TFTP again | 20 blocks, each read back; the boot partition, the environment and kernel_b unchanged |
| A restart with nothing served | the release from kernel_a (`zlktr.source=nand-a`); a warm start, the mute open |
| The owner's power-off and power-on, nothing served | the release from kernel_a; a cold start, the mute closed, open at 9.1 s of the kernel's clock |

After both starts from flash the health tool read every link, the programs, the screen, both
decks and the network good, and no error in the kernel log. It could not judge the two sound
outputs: it reads `/proc/asound`, which the release kernel leaves out (`SND_PROC_FS`). With the
release started by TFTP the deck held both outputs open and its counts showed no underrun. The
DMA controller's one interrupt count, which the two share, rose by about 700 a second then and
after both starts from flash. The owner then used the
controller on this build from flash (as the coordinating session passed it on): no regression,
playback with no pops or drop-outs. UBI
attached with 1839 blocks good, eraseblock 1486 bad as before, none corrupted.

Not done: a start of the new recovery from kernel_b ([cutover](cutover.md), step 5a), a start
with no network, and the whole-NAND snapshots before and after the write (steps 2 and 10). What
was compared with the earlier captures is the boot partition, the environment and both kernel
slots, from the captures made before each slot's write.

## Measured on the unit on 2026-12-24, and not

Seen by the owner: a cold start, standby (everything dark but the standby key's light), the
wake by that key as a cold start, standby refused while a deck plays and taken with both
paused, white before the loader's picture at the cold start and the wake. Measured: the
loader's stages from `/bootstage` (the picture at 0.95 s, link 1.87 s, DHCP 3.0 s, the jump
3.62 s; with no DHCP answer the jump at 15.95 s); the deck's turn cost from its counters after
hours of use (no turn over budget, mean 53 us, longest 386 us; no underrun).

Not taken, and still owed: the watchdog's margin (the loader's jump to the release's root
mounted) as a stated figure; a start with no cable; audio period lateness over a held run with
a track playing and the jog moved; the lights walk (PLAY, CUE, LOOP IN, LOOP OUT in each
state); what the jog displays show in standby; a jog trace across a start and stop.

## Remaining work

| Item | What | Weight |
|---|---|---|
| Block-list package schema | the nand-blocks package format for the writers (a document and samples), which zlktr-services then reads and writes | before the next format change to the writers |
| Per-case evidence and CI | a suite's result per case with its inputs' hashes, so an edit reruns only what it touches; a CI that runs the host checks | development speed |
| Kernel-slot state check | the host model of interrupted writes covers loader copies; kernel slots rely on the FIT's hashes and fallback (proven by boot) | robustness |
| Boot count | a release that boots but fails reaches recovery only by the network (or a corrupt kernel_a): a count with fallback to kernel_b | deferred |
| DDR calibration report | the plugin runs Pioneer's calibration every boot but does not report it; print it to /bootstage and compare cold and warm | margin evidence |
| The run file's start | `runs/default.toml` still starts from what the unit held before 2027-01-01 (loader 0c45dcf8, kernel 5673a1b1, system volume 2521eee2) and builds its images on kernel 5673a1b1. The unit's loader is the build under test, and the rollout and release-write cases refuse a start that already holds it | with the next loader build |
| Read-disturb refresh, new bad blocks | no refresh of the loader copies or kernel_a; no rule for a block going bad in a slot | long-term |

## Evidence boundaries

A fresh checkout can verify the loader build and host tests. ROM-reset tests
use hash-pinned device captures and a provisioned run file. A passing host
test provides no evidence about installed slots or the hardware power sequence.
Verify the live catalog and current slot hashes before planning a write.
