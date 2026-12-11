# Current status and remaining work

## On the unit (2026-12-06)

| Region | Holds | Since |
|---|---|---|
| Loader copies 1 and 2 | build 58680191-ab: TFTP, then kernel_a, then kernel_b; the display from the board tree | 2026-12-06 |
| kernel_a | the release FIT of kernel 5def0f99 (no ramdisk; root `ubi0:system`, the supervisor's development plan with SSH) | 2026-12-06 |
| kernel_b | the recovery FIT of kernel 5def0f99 (root 1a1adf75) | 2026-12-06 |
| ubi | system volume 112ab4dc (zlktr-xz); config and data kept since the flash root was laid out | 2026-12-06 |
| env | the unit's identity, never written | stock |

With nothing served by TFTP the unit boots the release from kernel_a. Seen on the unit: the
magenta frame lit cleanly after one whole frame, warm and cold; the kernel holds the handed-over
display (simpledrm, then imx-drm) through its turning off of unused clocks; SSH, the supervisor
and the deck up; the release taking the watchdog over. How it got there, step by step, with the
way back from every point and every restore package in the vault, is [cutover](cutover.md).

Builds since the unit's loader change nothing the loader does: a91d84ee (HEAD) differs from
58680191 only by the kernel tree's comments and the panel microcontroller's node, which the loader
does not use.

## What is proven where

| Area | Emulator (from captured ROM reset) | Unit |
|---|---|---|
| ROM and loader copies | the ROM's choices on the captured ROM; every interrupted loader write (about 900 states) starts a known loader | both copies installed and restored several times through the declared-bytes writer; copy-2 selection and primary entry |
| Network boot | DHCP and TFTP, missing and corrupted files, no link, five ARP tries | TFTP boots on every restart of the sittings |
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
| Network wait | set from the unit's /bootstage (2026-12-10): link up 2.2 to 2.3 s after the loader starts, DHCP 1.1 to 1.4 s after the link, cold and warm. Since 97c90f7b: a 5 s link wait (no cable: the slots at about 7 s), a 10 s DHCP window, TFTP asking for 1468-byte blocks and a window of 16. The 3.9 MB recovery took 31 s by TFTP at 512-byte blocks: xzii-services' server is to negotiate the larger blocks and the window | measure the transfer again once the server does |
| DDR calibration report | the plugin runs Pioneer's calibration every boot but does not report it; print it to /bootstage and compare cold and warm | margin evidence |
| Read-disturb refresh, new bad blocks | no refresh of the loader copies or kernel_a; no rule for a block going bad in a slot | long-term |
| Loader on the unit | 58680191 is functionally HEAD's; update only with the next change that matters to the loader | none |
