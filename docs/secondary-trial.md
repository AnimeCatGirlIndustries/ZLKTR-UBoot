# Secondary-loader delivery

The current qualification and physical state are recorded in
[arming-readiness.json](../reference/arming-readiness.json); complete emulator
suites and exact source hashes are indexed by
[validation.json](../reference/validation.json). Results apply to those bytes.
The recovery kernel and root come from the stores (specs/recovery-*.toml: kernel
667da933's recovery variant, root ad46b23d from zlktr-xz), and loader packages pin the
writer and restart tools by the root manifest's hashes. The deck cases and monitor
library still come from a pinned xzii snapshot, recorded as `xzii_commit`.

## Layout and persistence

Loader B is the second firmware copy inside **mtd0 (`boot`)**, at data offset
`0x00200000`, with a 1 MiB span. Loader A is at `0x00100000`. `mtd1` is `bb1`;
`kernel_b` is mtd4 at `0x00f00000`. These are different destinations.
The modern image fits four of B's eight erase blocks; its exact page count is
generated from the ROM extent in the build and update manifests.
A retains its captured FCB count of 113; B uses the generated count. The stock image
occupies 114 pages despite its recorded count; this does not justify using that
count for a larger replacement.

B and the four redundant FCB records are persistent writes. A, DBBT, environment,
kernel slots and all other regions remain unchanged. Subsequent byte equality
is measured against the baseline **after installation**, not the factory dump.
The volatile SRC_GPR10[30] selector chooses the firmware copy, not a kernel slot.
Power-on clears selection but cannot undo an installation.

## Stages and implementation

| Stage | Implementation and invariant |
|---|---|
| Build recovery | xzii recovery kernel/root: SSH, debugging, bounded MTD writer, named restart; no deck, USB storage or NAND/UBI mounts |
| Enter recovery | services `xs load`: FIT extraction, hashed RAM staging, kexec, changed boot ID and exact image identity; optional legacy packaging serves our recovery kernel through stock TFTP |
| Release disconnected media | `xs load --stop-deck`: require no block devices, freeze/kill application cgroup, normal unmount; keep PID1, SSH and watchdog alive |
| Capture | `xs bootloader capture`: complete boot and environment, twice, in mainline GPMI data/OOB layout |
| Package | `xzboot boot-package --copy 2`: validate the ROM/plugin build, BCH-encode it with the machine's codec, update the FCB counts and write the exact before/after/steps manifest (xzboot owns the NAND format; xs checks and writes it) |
| Install | `xs bootloader install`: all blocks staged/hashed before erasure; B first, then FCB 3/2/1/0; raw readback after each block and final whole-region comparison |
| Arm | `xs bootloader arm`: verify installed bytes and tool hashes; stage a restart script in RAM. Selector is still unchanged |
| Warm entry | `xs bootloader restart`: recovery RESTART2 `secondary`; standard syscon-reboot-mode masks GPR10[30]; Linux's internal watchdog reset enters ROM |
| Modern B | Native DDR plugin, early selector consumption, display initialization, CRC-checked factory MAC only, bounded DHCP/TFTP, FIT hashes and its full command line |
| Return | Named normal restart after selector consumption, or a fresh power-on, returns to stock A; no NAND restoration occurs |

CLI flags, formats, admission and interruption handling have one home in
[services packaging](../../xzii-services/docs/packaging.md#loader-b-updates).
`xs load` only boots Linux. `xs bootenv write trial` persistently changes the
stock environment and is not the secondary-loader mechanism.

## What the emulator exercises

`loader-install` starts at captured ROM from the unit's state before a B update:
modern U-Boot in copy 1 and the previous B (6466dfd8, from the 2026-11-22 capture)
in copy 2. Modern A fetches the recovery FIT through its real DHCP/TFTP client;
modern U-Boot is FIT-only. (The original stock-A/B starting state used a legacy
envelope, now retired.)
Production services
code then installs B through Linux MTD, with model write guards covering every
undeclared erase block. It compares the entire raw NAND against the expected
delta before freezing a new baseline.

The same running recovery requests a secondary warm restart. No UART command is
sent to modern U-Boot: it fetches a utility FIT automatically, verifies all three
components and enters normal supervisor/deck startup. The check verifies SSH,
MCU responses, advancing emulated display and `xzii.source=tftp`. Production
kexec returns to recovery, which requests normal restart to stock A. A separate
QEMU process boots the same NAND again. Warm and cold returns must preserve
every raw data/OOB byte of the installed baseline.

`loader-faults` interrupts each changed B/FCB erase block during erase and page
programming, including the last programmed page of each B block, and injects
explicit erase/program failures. The writer must stop at that block, without
relocation or a later/protected write. A fresh cold process must still reach
stock A on the resulting NAND without restoring it. The model's cut retains
RAM until reset; the separate process supplies the cold-start assertion.
The current eight-block package produces 24 interruption/error trials. Two
program cuts, at the first B block and last FCB block, also exercise resuming
the saved package from stock A through recovery. They require the complete
intended NAND contents and another unchanged cold return to A.

`secondary-cycle` separately exercises selection from stock U-Boot, a manual
TFTP diagnostic Linux boot and return to A. `recovery-tftp` checks FIT
kexec through services. `utility-recovery` checks disconnected-media
quiescence. NAND slot cases test reads, ECC, bad blocks and FIT rejection;
they construct slot contents on the host and do not qualify a kernel installer.

The watchdog model uses tracked upstream WCR-lock fixes. A running recovery
supervisor enables the watchdog before the reset request, exercising a state
that a diagnostic shell alone did not cover. Guest reset code is unchanged.

## Physical boundary and remaining work

Recovery has entered the controller by kexec, stock legacy TFTP and modern B's
FIT TFTP path. The third secondary trial booted Linux 7.3.4 recovery with the
expected FIT identity, `conf-xz`, `xzii.source=tftp` and supervisor PID 1.
The updated B reproduces stock LAN-hub initialization and gives DHCP/TFTP longer
bounded retries. Its four B erase blocks were updated without another FCB write;
the firmware page count remains 206.

Read-only verification after the successful boot matches the complete boot
partition and environment to the update package, including protected A, DBBT
and FCB bytes. SRC_GPR10[30] is clear. The current identity and readback are indexed
in [arming-readiness.json](../reference/arming-readiness.json). The earlier
all-partition comparison applies to the initial installation; only boot and
environment were reread for this verification.

The first two secondary trials returned to stock UI. Their boot/environment
bytes were unchanged when captured before the LAN-hub update. Stock legacy
recovery booted the same kernel and initramfs between trials. The combined
hub/timeout change resolves recovery startup, but without console evidence its
individual contributions are not isolated. Legacy recovery is now selected on
the server for stock A's next boot. Modern B still requires selecting a FIT
before a secondary restart; a loader-specific server filename is future work.

The read-only audit found open security, good boot/env/kernel regions and an
internal watchdog reset configuration. The external watchdog pin is not wired
for reset. Recovery FIT entry and consumed selection verify the named selection
path. DDR calibration margins, visible display handoff and independent recovery
remain unverified. Earlier
stock-kernel restart trouble does not establish this kernel's behavior.

Returning to stock A does not imply a NAND-only stock application boot: the
captured environment tries network first. The emulator deliberately holds A at
its prompt; it does not claim stock application startup or immutable application
volumes. For a physical application trial, compare boot/environment/kernel
regions explicitly and distinguish intentional application-volume writes.

A kernel-slot installer still needs bounded
bad-block-aware writes, readback, interrupted-update tests and ROM/B startup
with networking absent. Keep stock kernel A intact. A utility FIT nearly fills
the 10 MiB slot, leaving little reserve; measure the exact selected package.
The stock 7 MiB read command cannot load that full utility FIT.
