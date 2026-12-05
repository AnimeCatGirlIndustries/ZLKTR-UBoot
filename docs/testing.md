# Testing

`uv run xzboot check` runs the host tests and the source, build and document checks.
`uv run xzboot test --image NAME` runs one emulator suite. This page says what the
suites cover and, as important, what they leave to other projects.

## What a run uses

Every input of a run is named in a run file ([runs/default.toml](../runs/default.toml),
or `--run FILE`): the emulator, services and framework checkouts, the loader build, the
images by kernel and root store key, and each capture by path and SHA-256
([runfile.py](../xzboot/runfile.py)). No code holds a default path. A missing input
blocks the run (exit status 75); it never passes. The result records the run file and
what it resolved to. Packages are kept per loader build (`build/packages/<build id>/`)
and made on demand.

A capture that holds the unit's identity (a whole-chip snapshot) is named only in a
private run file, `runs/*.local.toml`, which git ignores.

## What every case has in common

Each case starts a fresh machine through the emulator project's `xz-emu boot`, at the
reset vector of the SoC's captured boot ROM. Only the ROM is preloaded: the loader comes
from the NAND image, and a kernel arrives by the loader's own TFTP client or from a
kernel slot. A write guard refuses every NAND program and erase except the blocks a
writer case's package declares, and each case compares the flash against what it
expected. There are no entry trampolines and no patched guest code.

## Where this project's tests stop

The loader's job ends when it hands a verified image to Linux. So do its tests: a boot
case passes when Linux has started from the expected source, on the image's own command
line, and reached its init. What the image then does is its own project's test:

- the deck program, the supervisor, the display takeover and the microcontroller links:
  ZLKTR-XZ and ZLKTR-Linux;
- loading one image from another by kexec, and the NAND writers' behaviour at every
  interruption: ZLKTR-Services (its own writer fault matrix and kexec runs).

## The suites

| Suite | Image | What it covers |
|---|---|---|
| diagnostic | `diagnostic` (a console shell as init) | The loader's own mechanisms at its prompt: reading a FIT from each kernel slot, bad blocks, correctable and uncorrectable ECC, a corrupted FIT and corrupted components, slot fallback, the RAM-only environment, TFTP delivery, missing and corrupted files, the ROM's choices (`fcb-fallback`, `fcb-missing`, `fcb-redirect`, `loader-header-fallback`, `loader-headers-missing`, `loader-body-fault`), selecting copy 2 from the stock loader (`secondary-cycle`), and no Ethernet link (`hub-no-link`) |
| utility | `utility` | `utility-tftp`: the loader fetches, verifies and starts the utility image and its kernel reaches init. Refused NAND writes from the kernel's UBI attach on an unlaid chip are recorded, not failed |
| recovery | `recovery` | Unattended boot (`auto-*`: no DHCP, no file, a corrupted file, a kernel that hangs until the watchdog, each kernel slot, fallback between slots, TFTP first), the stop at the console (`primary-stop`), the interrupted-write states (`loader-states`, `loader-a-states`), the writers end to end (`loader-install`, `loader-a-install`, `kernel-install`, `kernel-install-a`, each with its restore, and one power cut resumed plus one refused write per kind in `loader-faults`, `loader-a-faults`, `kernel-faults`), and `rollout` |
| release | `release` (no ramdisk) | `release-tftp`, `release-slot-a`: a kernel and device tree only; the kernel mounts `ubi0:system` read-only and starts `/sbin/supervisor`, with no NAND write |

A build made with `--slot-order ab` runs the same recovery and release images as suites
`recovery-ab` (the cases the order changes) and `release-ab`. Slot cases take their
expectations from the build's contract: which source boots, which slots are read first,
and which are not read at all.

## Interrupted loader writes

A loader copy is written block by block. `loader-states` (copy 2) and `loader-a-states`
(copy 1) check every state a power cut can leave, on the host
([states.py](../xzboot/states.py)): each block erased, half erased, and programmed up to
every page, with that page whole or torn. For each state the model applies the boot
ROM's rules and names the loader the ROM would start. Every state must start a complete,
known loader. The rules are the ones the diagnostic suite proves against the captured
ROM. Then one state of each kind is booted from ROM reset with the flash locked, and
must start the loader the model named.

The two cases cover about 900 states and seven boots in about a minute. They replace
matrices that booted the emulator about 130 times. The model is not vacuous: given the
unsafe order (copy 1 written while the FCBs still name it), it rejects the write from
the first programmed page.

Kernel-slot writes have no host state check yet. A half-written slot is rejected by the
FIT's hashes, which `auto-slot-b-corrupt` and the diagnostic slot cases prove by boot.

## The rollout rehearsal

`rollout` ([rollout.py](../xzboot/rollout.py)) runs the whole change as one path in one
machine: the present loader fetches recovery; the services writer puts the next loader
(the run file's `next` build) into copy 2 and then copy 1, each followed by a restart
that runs it and fetches recovery; the slot writer puts recovery into `kernel_b` and the
release FIT into `kernel_a`; then, with no file on the server, a restart and a power-on
both boot the release from `kernel_a`. Before each write its restore package is made
from that moment's capture. At the end the restores run in reverse, and the chip must be
byte for byte what it was at the start and boot as it did.

With a private run file that names the unit's whole-chip snapshot, the rehearsal starts
from the unit's own flash. It differs from a sitting on the unit in three ways: the
release FIT uses the emulator's device tree; the UBI partition is laid out beforehand;
and restarts go through the writer's restart tool.

## Evidence and its limits

A full run of a suite writes its entry in [validation.json](../reference/validation.json)
with the hashes of everything it ran. A passed case keeps its logs and records but not
its bulk (captures, package images, network captures); a failed case keeps everything.

The entries committed in that file were recorded before the test rework described here
and do not describe the current cases. Per-case evidence, which lets an edit rerun only
the cases it touches, is not built yet.

The emulator is not the hardware. These suites prove the loader's logic, the ROM's
choices on the captured ROM image, and the order of the writers' steps. They do not
prove DDR margins, panel timing, the unit's network, or anything about a build that has
not been installed on the unit. [status.md](status.md) lists what is proven where.
