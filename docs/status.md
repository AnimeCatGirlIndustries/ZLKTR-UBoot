# Current status and remaining work

## Last recorded hardware configuration (2026-12-24)

| Region | Holds | Since |
|---|---|---|
| Loader copies 1 and 2 | build 0c45dcf8: the boot server from its answer to the loader's class, then TFTP (skipped with no link on any of the switch's jacks), then kernel_a, then kernel_b; no factory address record needed; the display from the board tree. Build 64ac92ac (the panel lit once, after its picture) is qualified for copy 1 and not written | 2026-12-24 |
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
| Display and backlight | the mode and clocks from the tree; the 336 pad values read back; PWM1 at 64 % | clean start warm and cold; the hand-over held by every kernel variant |
| Release from flash | booted from kernel_a, held 3 minutes, SSH login, writes only inside ubi | booted, SSH, the supervisor and the deck |
| The cut-over and its way back | the whole path from the unit's own snapshot, restores byte for byte outside ubi | done on the unit, step by step |

The emulator is not the hardware: it proves logic, order and the ROM's rules, not DDR margins,
panel timing or the unit's network ([testing](testing.md#evidence-and-its-limits)).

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
