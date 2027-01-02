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
| Kernel slots | reading, ECC, bad blocks, corrupt FITs, fallback A to B (`primary-slot-b`) and B to A, the writers with power cuts | kernel_b and kernel_a written and booted; fallback from a rejected kernel_a to kernel_b |
| Display and backlight | the mode and clocks from the tree; the 336 pad values read back; PWM1 at 64 % | clean to magenta at two power-ons and a wake from standby ([display](display.md)); 20 kHz at 64 % kept by the kernel (32,046 of 50,000 ns read back); the hand-over held by every kernel variant |
| Release from flash | booted from kernel_a, held 3 minutes, SSH login, writes only inside ubi | booted, SSH, the supervisor and the deck |
| The whole write and its way back | the whole path, from the unit's own snapshot and from a chip built to hold what the unit holds; restores byte for byte outside ubi | done on the unit, step by step |

The emulator is not the hardware: it proves logic, order and the ROM's rules, not DDR margins,
panel timing or the unit's network ([testing](testing.md#evidence-and-its-limits)).

## What has run on build 0f33bab8

Every case of every suite has passed on the published copy (manifest d68c0303), on emulator v20270101-1 with the
kernel, roots and system volume the unit holds ([validation.json](../reference/validation.json)), on 2027-01-01. The build was written to the unit
before that, on the cases its change touched: the owner decided it on 2026-12-31 for this build alone, because
it differs from the last one in the backlight. The rule in [testing](testing.md) stands for every other build.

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
([architecture](architecture.md#the-network-step)).

## Remaining work

| Item | What | Weight |
|---|---|---|
| Two loading screens | a picture for the player's start and one for recovery operations, chosen by the image's command line ([display](display.md#two-loading-screens-planned-not-built)); the owner decides the flag, then the pictures, the code and the checks | asked for by the owner, 2027-01-01 |
| Block-list package schema | the nand-blocks package format for the writers (a document and samples), which zlktr-services then reads and writes | before the next format change to the writers |
| Per-case evidence and CI | a suite's result per case with its inputs' hashes, so an edit reruns only what it touches; a CI that runs the host checks | development speed |
| Kernel-slot state check | the host model of interrupted writes covers loader copies; kernel slots rely on the FIT's hashes and fallback (proven by boot) | robustness |
| Boot count | a release that boots but fails reaches recovery only by the network (or a corrupt kernel_a): a count with fallback to kernel_b | deferred |
| DDR calibration report | the plugin runs Pioneer's calibration every boot but does not report it; print it to /bootstage and compare cold and warm | margin evidence |
| The run file's start | `runs/default.toml` writes what the unit holds (kernel 6820ceec, recovery 94b8ecc7, system volume 7973e579) over what it held before 2027-01-01 (loader 0c45dcf8, kernel 5673a1b1, system volume 2521eee2). The unit's loader is the build under test, and every case that writes a loader refuses a start that already holds it | with the next loader build |
| Read-disturb refresh, new bad blocks | no refresh of the loader copies or kernel_a; no rule for a block going bad in a slot | long-term |
