# Validation

`uv run xzboot check` runs host tests and source/build/document checks.
`uv run xzboot test` packages its spec and runs every guest case through xzii's
shared emulator lease. It preloads only the captured SoC ROM at address zero.
The ROM reads the plugin and U-Boot from NAND; the kernel arrives through NAND
or the real TFTP client and modeled FEC.

The spec chooses the suite explicitly: `rdinit=/bin/sh` runs the diagnostic cases
below; the utility profile with `rdinit=/init` runs `utility-tftp` and
`utility-recovery` and the display handover `utility-display`; its tree must keep
the display path on (IPU1 enabled), since the machine has no other display. The
recovery profile runs its delivery and installer cases.

The machine has no virtio display, so imx-drm's card is the guest's only display
and the program's first mode set is the takeover. Every lit B prompt must give an
800x480 solid-magenta screendump of ipu1. In
order it requires: B lit and the frame handed over; the framebuffer reserved and
the clock kept; simpledrm on B's framebuffer; the IPU kept at probe; "taken
over" at the mode set with exactly one more IPU reset and memory reset than B
left; frames advancing; imx-drm's the only display card (etnaviv's render card is
allowed); ldb_di0 and ipu1_di0 enabled; and one program start.
Utility acceptance requires its actual
utility kernel/root, `dev` and image identity arguments, and the emulator DTB.
It starts the normal supervisor and deck application. No suite substitutes
another profile's payload or readiness criteria.

The default private inputs are xzii/unit/bench/unit-registers-04/bootrom.bin and
xzii/unit/bench/nand-raw-01/mtd0.raw. The NAND input must be physical interleaved
pages, not a mainline GPMI raw dump. Missing captures are blocked, never a pass.
The ROM capture's last 4 KiB is unreadable and zero-filled; see
[boot components](boot-components.md).

| Case | Required evidence |
|---|---|
| slot-a, slot-b | ROM-loaded modern U-Boot reads the exact FIT from that slot and boots a four-CPU Linux shell |
| slot-bad-block | Complete FIT survives skipping a factory-marked block |
| slot-ecc-correctable | Injected error is corrected, exact payload boots, correction counter advances |
| slot-ecc-uncorrectable | Slot read fails; uncorrectable counter advances; Linux is not entered |
| slot-hash-invalid | Valid NAND ECC cannot hide a modified kernel payload |
| fit-components | Kernel, DTB and initramfs corruptions are individually rejected; original RAM bytes restored/checked |
| slot-fallback | Explicit RAM-only U-Boot script rejects A and boots B; no installed retry policy is claimed |
| environment | A valid synthetic saved environment with conflicting bootcmd/bootdelay is ignored |
| loader-header-fallback | Unreadable first loader header selects copy two |
| fcb-fallback | Missing first FCB is recovered through another control copy |
| fcb-missing, loader-headers-missing | Missing boot metadata/images lead to ROM downloader setup |
| loader-body-fault | Failed body copy returns failure to ROM, avoiding partial firmware; automatic B selection is not claimed |
| tftp-cycle | Real TFTP of a FIT absent from NAND, Linux shell, fresh CPU/RAM cold start on the same unchanged NAND, RAM environment discarded |
| tftp-missing | Real missing-file response returns to the prompt without booting |
| tftp-corrupt | Real transfer succeeds but the changed FIT fails hash verification |
| secondary-cycle | Captured stock A → register selection and stock reset → modern B → TFTP/Linux → Linux reboot -f → stock A; separate cold start also returns to A, all NAND unchanged |
| utility-tftp | ROM/NAND U-Boot → real FEC/TFTP → normal /init; exact kernel and image identity, supervisor PID 1, four CPUs, SSH, MCU nodes/replies, advancing frames and the 800×480 decks view; unchanged NAND |

Boot-only cases trap NAND program/erase, require zero encoding/write-fault counters,
and compares the complete raw chip file with its baseline byte for byte, including
OOB. No restoration occurs between the two cold starts. A new QEMU process gives
fresh CPU/RAM; a VM reset alone would retain modeled RAM.
The mixed-loader case also checks NAND before and after its guest-initiated warm
restarts. Its baseline contains modern B and updated FCB metadata; equality is
with that prepared fixture, not the untouched factory chip. Stock returns to a
manual prompt with a synthetic valid environment, not to the stock application.

Every modern U-Boot prompt checks geometry, 1 GiB RAM, framebuffer/relocation bounds,
display clock values and the display path the machine supports: with xz-emu's IPU
model, a lit panel scanning channel 23 (IPU1 state recorded); without it, the
dark fail-closed path. Linux boots verify three hashes, all four CPUs, that no
IPU shutdown ran, and that the simple-framebuffer handover matches the package
tree (today's emulator trees have no framebuffer node, so B reports none). Diagnostic boots execute a
shell marker; utility boots run the supervisor and application acceptance above.
The utility display check uses xzii's Linux display model. It does not qualify
U-Boot's physical LVDS scanout.
Utility acceptance also rejects program restarts, GPU recovery and interrupt
storms. The native FEC model must route MAC traffic and timestamp events to their
separate IRQ lines; the qualified xzii build carries that upstream-model correction
in its stamped emulator patches. Guest drivers and interrupt handlers are unchanged.

Host tests compare the complete ordered vendor DDR table and the exact permitted
calibration changes; validate headers, ROM load bounds, slot/bad-block limits and
package input admission; and execute actual display C functions with hardware API
doubles. Those doubles test ordering/calculations and have no role in guest boot.

Full-run evidence is indexed by [validation.json](../reference/validation.json).
Detailed manifests, UART, QMP registers, exact argv and result files live in the
referenced build/test directory. The index holds separate diagnostic, utility and recovery
suites; each is updated only after all its cases pass.
Partial runs remain useful diagnostics but do not replace full-suite evidence.
xz-emu's QEMU must match its build record (build/qemu/build.json, unmodified
sources), and that record, the launcher sources and the framework sources must
remain unchanged through the suite. A build
from another source revision is refused even if it can boot a diagnostic shell.
See [status](status.md) for remaining physical qualification.


## Recovery delivery

`xzboot test --spec specs/recovery-emulator.toml` starts at captured ROM with
modern U-Boot in NAND and empty kernel slots. Native FEC/TFTP delivers recovery.
Acceptance checks the kernel, supervisor, four CPUs, SSH, required recovery tools
and absence of deck/probes/display and unused MCU devices. The services regression
then performs an actual FIT kexec load, checking remote hashes, changed
boot IDs and expected identity/source. Only SSH routing substitutes QEMU's host
forward for physical router DNS. The same NAND file is compared including OOB,
then a new QEMU process proves a cold start without restoring the file.

`loader-install` exercises the actual services installer and bounded recovery
writer, named secondary restart, unattended utility FIT startup, kexec return,
normal restart and a fresh cold start. Write guards allow only declared blocks
while installing, then forbid every write. All 256 MiB of raw data/OOB must
match the expected installation delta and remain unchanged afterwards.

`loader-faults` cuts each changed B/FCB erase/program step, plus B's last
programmed pages, and injects explicit erase/program errors: 24 trials for the
current eight-block update. The failed block
is the only permitted partial delta; later and protected blocks must be exact.
A fresh cold start uses the interrupted NAND without restoration and must reach A.
Cuts during the first B block and final FCB block also resume the same saved
package through the production installer. The complete raw NAND must then match
the intended installation and survive another cold boot to A unchanged.

`auto-dhcp-missing`, `auto-tftp-missing` and `auto-fit-corrupt` select B from
stock A and send no commands to modern U-Boot. Each must fail boundedly, restart
to A without entering Linux, and preserve the complete NAND on a fresh cold start.
`auto-linux-hang` is a named fault package of the same kernel, tree and root
with an idle diagnostic shell as init. B must start WDOG1, enter Linux, and
return to A through the watchdog no sooner than its 60 s period.
`utility-recovery` tests the production disconnected-media quiescence path.
The reports fingerprint the services sources as well as the runner and QEMU.
These are emulator claims; physical ROM/reset, DDR and display remain distinct.
