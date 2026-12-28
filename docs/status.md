# Current status and remaining work

## Last recorded hardware configuration (2026-12-24)

| Region | Holds | Since |
|---|---|---|
| Loader copies 1 and 2 | build 0c45dcf8: the boot server from its answer to the loader's class, then TFTP (skipped with no link on any of the switch's jacks), then kernel_a, then kernel_b; no factory address record needed; the display from the board tree. Build 64ac92ac (the panel lit once, after its picture) is not written; what has run on it is below | 2026-12-24 |
| kernel_a | the release FIT of kernel 5673a1b1 (no ramdisk; root `ubi0:system`, the supervisor's development plan with SSH; kexec) | 2026-12-24 |
| kernel_b | the recovery FIT of kernel 5673a1b1 (root 185ec1d3) | 2026-12-24 |
| ubi | system volume 2521eee2 (zlktr-xz da531f1, zlktr-core dfcca8f); config and data kept since the flash root was laid out | 2026-12-24 |
| env | the unit's identity, never written | stock |

With nothing served by TFTP the unit boots the release from kernel_a. Seen on the unit: the
magenta frame recorded as lit cleanly warm and cold (contradicted since: white at a cold start on 2026-12-23 and 2026-12-24, [display](display.md)); the kernel holds the handed-over
display (simpledrm, then imx-drm) through its turning off of unused clocks; SSH, the supervisor
and the deck up; the release taking the watchdog over. How it got there, step by step, with the
way back from every point, each with its restore package made before the write, is [cutover](cutover.md).

## What is proven where

| Area | Emulator (from captured ROM reset) | Unit |
|---|---|---|
| ROM and loader copies | the ROM's choices on the captured ROM; every interrupted loader write (about 900 states) starts a known loader | both copies installed and restored several times through the declared-bytes writer; copy-2 selection and primary entry |
| Network boot | DHCP and TFTP, missing and corrupted files, no link, five ARP tries | TFTP boots on every restart of the sittings; the no-link skip to kernel_a; the TFTP window |
| Kernel slots | reading, ECC, bad blocks, corrupt FITs, fallback A to B, the writers with power cuts | kernel_b and kernel_a written and booted; fallback from a rejected kernel_a to kernel_b |
| Display and backlight | the mode and clocks from the tree; the 336 pad values read back; PWM1 at 64 % | white before the picture at a cold start and a wake, clean at a restart with the power kept, up to build 0c45dcf8 ([display](display.md)); build 64ac92ac not seen; the hand-over held by every kernel variant |
| Release from flash | booted from kernel_a, held 3 minutes, SSH login, writes only inside ubi | booted, SSH, the supervisor and the deck |
| The cut-over and its way back | the whole path from the unit's own snapshot, restores byte for byte outside ubi | done on the unit, step by step |

The emulator is not the hardware: it proves logic, order and the ROM's rules, not DDR margins,
panel timing or the unit's network ([testing](testing.md#evidence-and-its-limits)).

## Evidence by loader build

The four full suites (diagnostic, utility, recovery, release) passed on build 0c45dcf8, the
build on the unit (2026-12-23; the entries of the release and utility suites in
validation.json have since been replaced by their passes on 64ac92ac, as a suite's entry is
its last full pass). The recovery suite's 33 cases are held as three selected runs (21, 10 and 2
cases) beside an older full pass, because one run of all of them exceeds the two hours a
background run is allowed here. On build 64ac92ac, which differs in the board's display code
and one video driver option, these have run and passed: the release suite; diagnostic
`slot-a`, `tftp-cycle`, `secondary-cycle`, `hub-no-link`; recovery `loader-install`,
`kernel-install`, `loader-faults`, the sixteen `auto-*` cases, the five `release-write` cases and `rollout`.
Since 2026-12-26 the machines run on the emulator's counted clock ([testing](testing.md#the-machines-clock)).
The change that moved them reached the harness, its tests, the run file's emulator and these
documents, not the loader.
Where each case last passed on that clock, by the commit whose `xzboot` sources its record in
validation.json names (a case another needs first, such as `loader-install`, is in that one's
evidence):

| Sources | Cases |
|---|---|
| e7002047, the last of the change | `auto-linux-hang`, `loader-install`, `loader-faults`, `loader-install-lost`, `kernel-install`, `kernel-faults`, `release-write-admitted`, `release-write-refused`, `rollout` |
| 1e9a56e4, before the waits on SSH and on services runners took their last form | `release-write` and its two cut cases, `loader-a-install`, `loader-a-faults`, `recovery-tftp`, `auto-slot-b`, `auto-tftp-missing`, `auto-server-missing`, `primary-stop`, `slot-a`, `secondary-cycle`, `hub-no-link`; the utility and release suites |
| none: they last passed on the host's clock | the other 12 `auto-*` cases, `kernel-install-a`, `loader-states`, `loader-a-states` and the other 17 cases of diagnostic |

The full suite runs before a loader build goes to the unit.

`rollout` attaches the restored UBI partition only when the run file's start is a laid-out
chip, which no run file here names, so its pass above does not show that step. The step's own
lines were run by hand on 2026-12-27, twice over, in recovery on a copy of the kept start
chip: 1840 blocks good, none bad or corrupted, no UBI warning and no write.

`boot-fit --stage` fails on the recovery image, before this change as after it: the file
arrives, and the check of it in the guest asks for its hash program with `which`. The image's
file list has `sha256sum` and neither `which` nor `md5sum`.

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
| Read-disturb refresh, new bad blocks | no refresh of the loader copies or kernel_a; no rule for a block going bad in a slot | long-term |

## Evidence boundaries

A fresh checkout can verify the loader build and host tests. ROM-reset tests
use hash-pinned device captures and a provisioned run file. A passing host
test provides no evidence about installed slots or the hardware power sequence.
Verify the live catalog and current slot hashes before planning a write.
