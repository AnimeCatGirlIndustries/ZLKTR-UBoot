# Current status and remaining work

## What the unit holds (2027-01-01)

| Region | Holds |
|---|---|
| Loader copy 1 | build 0f33bab8 |
| Loader copy 2 | build 0c45dcf8, the way back. A start from it shows white before the picture, and runs the backlight at 50 kHz |
| kernel_a | the release FIT of kernel 6820ceec (no ramdisk; root `ubi0:system`, the supervisor's development plan with SSH; kexec) |
| kernel_b | the recovery FIT of kernel 6820ceec (root 94b8ecc7) |
| ubi | system volume 7973e579 (zlktr-xz b4a29e7b); config and data |
| env | the unit's identity, never written |

Both loaders boot by the same order: the boot server's image by TFTP, skipped with no link on any
of the switch's jacks; then kernel_a; then kernel_b. With nothing served the unit starts the
release from kernel_a, seen warm and cold.

## What is proven where

| Area | Emulator (from captured ROM reset) | Unit |
|---|---|---|
| ROM and loader copies | the ROM's choices on the captured ROM; every interrupted loader write (about 900 states) starts a known loader | both copies installed and restored several times through the declared-bytes writer; copy-2 selection and primary entry |
| Network boot | DHCP and TFTP, missing and corrupted files, no link, five ARP tries | TFTP boots on every restart of the sittings; the no-link skip to kernel_a; the TFTP window |
| Kernel slots | reading, ECC, bad blocks, corrupt FITs, fallback A to B, the writers with power cuts | kernel_b and kernel_a written and booted; fallback from a rejected kernel_a to kernel_b |
| Display and backlight | the mode and clocks from the tree; the 336 pad values read back; PWM1 at 64 % | clean to magenta at two power-ons and a wake from standby ([display](display.md)); 20 kHz at 64 % kept by the kernel (32,046 of 50,000 ns read back); the hand-over held by every kernel variant |
| Release from flash | booted from kernel_a, held 3 minutes, SSH login, writes only inside ubi | booted, SSH, the supervisor and the deck |
| The whole write and its way back | the whole path, from the unit's own snapshot and from a chip built to hold what the unit holds; restores byte for byte outside ubi | done on the unit, step by step |

The emulator is not the hardware: it proves logic, order and the ROM's rules, not DDR margins,
panel timing or the unit's network ([testing](testing.md#evidence-and-its-limits)).

## What has not run on build 0f33bab8

Its records are in [validation.json](../reference/validation.json), under build manifests d68c0303
(the published copy) and 0ab189b0 (another checkout's build of the same id). These cases have none there; their last
passes are on build 64ac92ac, which differs from it in the backlight's settings, the 64-bit
arithmetic of U-Boot's backlight driver and the power controller's name in the board tree:
`utility-tftp`, `auto-linux-hang`, `loader-install`, `loader-faults`, `kernel-install`,
`kernel-install-a`, `kernel-faults`, and the `release-write` cases.

It was written without the full suite. That was decided on 2026-12-31 for this build alone, because
it differs from the last one in the backlight; the rule in [testing](testing.md) stands for every
other build.

On the unit, not done with this build: a start with no cable, a start from copy 2 or of the
recovery in kernel_b, and the whole-NAND snapshots before and after the write of 2027-01-01
([writing the unit](cutover.md), steps 2 and 10). The boot partition, the environment and both
kernel slots were captured before each slot's write.

Build 410c3644, a 65,531-level backlight on a driver that overflowed, lights the panel near full
current and is never to be written. Build 2f225ed5 is void: 0f33bab8 takes its place.

## Measured on the unit, and owed

The loader's stages from `/bootstage` (2026-12-24, build 0c45dcf8, whose network code is the
same): the picture at 0.95 s, link 1.87 s, DHCP 3.0 s, the jump to Linux 3.62 s; with no DHCP
answer the jump at 15.95 s.

Owed: the watchdog's margin (the loader's jump to the release's root mounted) as a stated
figure, and a start with no cable, with whether port 6 reports a link then
([architecture](architecture.md#the-network-step)). Owed by the deck's side, listed here until its
project has them: audio period lateness over a held run with a track playing and the jog moved,
the lights of PLAY, CUE, LOOP IN and LOOP OUT in each state, what the jog displays show in
standby, and a jog trace across a start and stop.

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
