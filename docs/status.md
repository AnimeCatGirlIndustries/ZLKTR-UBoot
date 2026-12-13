# Current status and remaining work

## On the unit (2026-12-11)

| Region | Holds | Since |
|---|---|---|
| Loader copies 1 and 2 | build 97c90f7b-ab: TFTP (skipped without link on port 0), then kernel_a, then kernel_b; the display from the board tree | 2026-12-11 |
| kernel_a | the release FIT of kernel b895ea0c (no ramdisk; root `ubi0:system`, the supervisor's development plan with SSH) | 2026-12-11 |
| kernel_b | the recovery FIT of kernel b895ea0c (root 8c56fed1) | 2026-12-11 |
| ubi | system volume 0f3f9661 (zlktr-xz 8a878cf); config and data kept since the flash root was laid out | 2026-12-11 |
| env | the unit's identity, never written | stock |

With nothing served by TFTP the unit boots the release from kernel_a. Seen on the unit: the
magenta frame lit cleanly after one whole frame, warm and cold; the kernel holds the handed-over
display (simpledrm, then imx-drm) through its turning off of unused clocks; SSH, the supervisor
and the deck up; the release taking the watchdog over. How it got there, step by step, with the
way back from every point, each with its restore package made before the write, is [cutover](cutover.md).

The loader on the unit is HEAD's u-boot/ (97c90f7b).

## What is proven where

| Area | Emulator (from captured ROM reset) | Unit |
|---|---|---|
| ROM and loader copies | the ROM's choices on the captured ROM; every interrupted loader write (about 900 states) starts a known loader | both copies installed and restored several times through the declared-bytes writer; copy-2 selection and primary entry |
| Network boot | DHCP and TFTP, missing and corrupted files, no link, five ARP tries | TFTP boots on every restart of the sittings; the no-link skip to kernel_a; the TFTP window |
| Kernel slots | reading, ECC, bad blocks, corrupt FITs, fallback A to B, the writers with power cuts | kernel_b and kernel_a written and booted; fallback from a rejected kernel_a to kernel_b |
| Display and backlight | the mode and clocks from the tree; the 336 pad values read back; PWM1 at 64 % | clean start warm and cold; the hand-over held by every kernel variant |
| Release from flash | booted from kernel_a, held 3 minutes, SSH login, writes only inside ubi | booted, SSH, the supervisor and the deck |
| The cut-over and its way back | the whole path from the unit's own snapshot, restores byte for byte outside ubi | done on the unit, step by step |

The emulator is not the hardware: it proves logic, order and the ROM's rules, not DDR margins,
panel timing or the unit's network ([testing](testing.md#evidence-and-its-limits)).

## Remaining work

| Item | What | Weight |
|---|---|---|
| Block-list package schema | the nand-blocks package format for the writers (a document and samples), which xzii-services then reads and writes | before the next format change to the writers |
| Per-case evidence and CI | a suite's result per case with its inputs' hashes, so an edit reruns only what it touches; a CI that runs the host checks | development speed |
| Kernel-slot state check | the host model of interrupted writes covers loader copies; kernel slots rely on the FIT's hashes and fallback (proven by boot) | robustness |
| Boot count | a release that boots but fails reaches recovery only by the network (or a corrupt kernel_a): a count with fallback to kernel_b | deferred by the owner (2026-11-30) |
| DDR calibration report | the plugin runs Pioneer's calibration every boot but does not report it; print it to /bootstage and compare cold and warm | margin evidence |
| Read-disturb refresh, new bad blocks | no refresh of the loader copies or kernel_a; no rule for a block going bad in a slot | long-term |

## Waiting on the owner (2026-12-13)

| Item | What | Next step |
|---|---|---|
| Catalog revisit | xzii-services' controller-lifecycle refactor waits for a one-time live catalog pass on the unit | the owner's go, then services runs it |
| Switch power-off | the kernel project's standby-order check needs one power-off of the unit with its switch | the owner at the unit, with the kernel project |
| Tests and captured data | a rule relayed on 2026-12-12 that no test use real captured data was not confirmed by the owner and is not applied: the emulator suites start from the unit's captured boot ROM and flash, as AGENTS.md requires | the owner's decision |
| Kernel slots and the run file's key | the unit's slots hold FITs packaged from kernel b895ea0c; the run file names bb0d9356, whose every zImage and tree is byte for byte the same, so no write is due | none until a kernel changes |
