# Testing

`uv run xzboot check` runs the host tests and the source, build and document checks.
`uv run xzboot test --image NAME` runs one emulator suite. This page says what the
suites cover and, as important, what they leave to other projects.

## What a run uses

Every input of a run is named in a run file ([runs/default.toml](../runs/default.toml),
or `--run FILE`): the emulator and services checkouts, the loader build, the
images by kernel and root store key, and each capture by path and SHA-256
([runfile.py](../xzboot/runfile.py)). No code holds a default path. A missing input
blocks the run (exit status 75); it never passes. The result records the run file and
what it resolved to. Packages are kept per loader build (`build/packages/<build id>/<kernel key>/`)
and made on demand.

A capture that holds the unit's identity (a whole-chip snapshot) is named only in a
private run file, `runs/*.local.toml`, which git ignores.

## What every case has in common

Each case starts a fresh machine through the emulator project's `zlktr-emu boot`, at the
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
| utility | `utility` | `utility-tftp`: the loader fetches, verifies and starts the utility image and its kernel reaches init. The `ubi` range is laid out, from the run file's `release_chip`, as on the unit |
| recovery | `recovery` | Unattended boot (`auto-*`: no DHCP, no file, a corrupted file, a kernel that hangs until the watchdog, each kernel slot, fallback between slots, recovery in B chosen over a kernel in A when the second copy was named, TFTP first, an erased environment in `auto-no-identity`, the cable in the switch's port 5 in `auto-other-jack`), the stop at the console (`primary-stop`), the interrupted-write states (`loader-states`, `loader-a-states`), the writers end to end (`loader-install`, `loader-a-install`, `kernel-install`, `kernel-install-a`, each with its restore, and one power cut resumed plus one refused write per kind in `loader-faults`, `loader-a-faults`, `kernel-faults`; after the cut in `loader-a-faults` the restore package made before the write also puts the whole chip back), a connection lost inside a step of that write from recovery (`loader-install-lost`) and `rollout` |
| release | `release` (no ramdisk) | `release-tftp`, `release-slot-a`: a kernel and device tree only, on a chip whose `ubi` holds the run file's system volume, put there by `xs flashroot update` from recovery as on the unit. The kernel mounts `ubi0:system` read-only and starts `/sbin/supervisor` with no NAND write up to init; then it stays up 3 minutes with no reset, writes only inside `ubi`, and answers an SSH login (the development plan, its host key on config) |

Slot cases take their expectations from the build's contract, by the case's entry: a
case that restarts into the second copy from the first expects the recovery order (B, then
A), and a case that starts the first copy expects the plain order (A, then B). The
contract says which source boots, which slots are read first, and which are not read at
all.

## Interrupted loader writes

A loader copy is written block by block. `loader-states` (copy 2) and `loader-a-states`
(copy 1) check every state a power cut can leave, on the host
([states.py](../xzboot/states.py)): each block erased, half erased, and programmed up to
every page, with that page whole or torn. For each state the model applies the boot
ROM's rules and names the loader the ROM would start. Every state must start a complete,
known loader. The rules are the ones the diagnostic suite proves against the captured
ROM. Then one state of each kind is booted from ROM reset with the flash locked, and
must start the loader the model named.

The two cases cover about 900 states and seven boots in about a minute. The model is not vacuous: given the
unsafe order (copy 1 written while the FCBs still name it), it rejects the write from
the first programmed page.

Kernel-slot writes have no host state check yet. A half-written slot is rejected by the
FIT's hashes, which `auto-slot-b-corrupt` and the diagnostic slot cases prove by boot.

## The rollout rehearsal

`rollout` ([rollout.py](../xzboot/rollout.py)) runs the whole write ([writing the unit](cutover.md)) as
one path in one machine, each writer allowed only the blocks its package declares:

1. The chip starts as what the unit holds, by the run file
   ([the start chip](#the-start-chip-kept)). The present loader fetches recovery.
2. The services writer puts the next loader (the run file's build, the one under test) into
   copy 1. Copy 2 keeps the present loader. A restart runs the next loader and it fetches
   recovery.
3. A restart with nothing served: the next loader starts the installed release from
   `kernel_a`. It runs until its data
   volume is mounted, with no write outside `ubi`. Then back to recovery.
4. The slot writer puts recovery into `kernel_b`. A restart into copy 2 with nothing served
   starts it from there, through the present loader. From it the services flash-root tool puts the system
   volume into `ubi` (its plan must say `update`).
5. The release is served once by TFTP, in no slot yet: its root mounts from the new system
   volume and it stays up 100 s, past each watchdog limit once. Then back to recovery, and the
   slot writer puts the release FIT into `kernel_a`.
6. With nothing served, a restart and then a power-on boot the release from `kernel_a`. Up to
   init nothing may be written; then each boot is held 3 minutes, past the kernel's
   watchdog open time-out and the loader's WDOG1 period, with no reset or panic, writes
   allowed inside `ubi` only (the supervisor mounts config and data read-write).
7. The way back, in reverse. Each restore package was made before its write, against the
   state the forward package declares, by the same helper as `--after` on the command line.
   Outside `ubi` the chip must be byte for byte the start. Inside it UBI moves what it
   writes: the changed blocks are bounded and the partition must attach with the good, bad and
   corrupted counts the chip implies, no UBI warning and no write. The start's loader then
   boots again.

With a private run file that names the unit's whole-chip snapshot, the rehearsal starts from
the unit's own flash, its bad block marked. It differs from a sitting in that the FITs
carry the emulator's tree, and the returns to recovery after a release, and step 3's restart, are a reset
of the machine.

## The start chip, kept

`rollout` and `loader-install-lost` start from a chip holding what the unit holds
([start_chip.py](../xzboot/start_chip.py)). Making it takes a machine: a recovery boot and the
installed system volume written by the services' flash-root writer, about three minutes. It is the same bytes whenever its inputs are (four
makings on 2026-12-25 and -26, on two emulator builds, one SHA-256), so it is kept in the
build store, `$ZLKTR_BUILD_DIR/chip/<key>/` with `image.gz` and `manifest.json`
(`xzboot/kept.py`).

The key is the SHA-256 of the kind (`start-chip`) and the inputs as sorted JSON,
the scheme of the kernel's store (`kernel/<key>/`). The inputs, each a SHA-256: the
laid-out chip capture, the boot template capture, the present loader's manifest, the
installed system volume, the FITs in `kernel_a` and `kernel_b`; and a scheme number raised
by hand when the layout code changes the bytes it lays down. The programs that write the
chip (the recovery image, the flash-root writer, the emulator) are not in the key, so a
change to the writer still finds the chip.

The rule, shared with the kernel's store: data in the key; a tool either in the key (the
kernel keys its build image) or left out with a named remake-and-compare. Here the remake is
the full recovery suite, run by whoever runs it before a cut.

A selection of cases (`--case`) takes the kept chip; a miss, or an entry that fails its
check (its manifest is for other inputs, or its image is not the bytes the manifest names),
makes it again and keeps it. An error reading an entry, a full disk among them, ends the run:
it is never taken for a miss. A full suite always makes the chip and compares. If the bytes
differ the suite fails, with both SHA-256s and what wrote the kept entry (its manifest
records the loader commit, whether that tree was modified, the emulator build's commit and
the services commit): either the programs that write the chip changed their bytes or the
making is not repeatable (four equal makings say it is). The scheme number is then raised so
a new entry is kept, and the targeted checks are run again. A sound entry is never replaced
under its key; two runs keeping at once are settled under the directory's lock, and the one
that comes second with other bytes is refused. The `start` of the case's `result.json`
says whether the chip was made or taken (`made`) and its key (`kept`); the checked-in
summary in `reference/validation.json` does not.

The build store holds three forms side by side: the kernel's builds and these chips keyed
by a hash of their inputs, the root images keyed by the image's own hash, and the
emulator's builds by tag.

## Evidence and its limits

The services runners a case starts (the loader, slot and flash-root writers) keep their
records in a store of the case's own, `xs-store` in the case's directory, made by the case;
nothing a case writes goes to the machine's store, which holds the unit's write records. Only
the emulator's lease is taken in the machine's store. A passed case's large before and after
images there are pruned with its other large files.

A full run of a suite writes its entry in [validation.json](../reference/validation.json)
with the hashes of everything it ran. A passed run of selected cases (`--case`) is added
to the suite's list under `selected`, beside the suite's last full pass and never in its place: it is for a
change to an input only those cases read, such as another kernel in the run file's images,
and the next full pass of the suite removes it. One whose every case has a newer pass on the
same loader build may be taken out before that, in a commit that says so. A passed case keeps its logs and records but not
its bulk (captures, package images, network captures); a failed case keeps everything.

The entries in that file are the latest full campaign, each naming the loader, kernel,
roots and emulator it ran on, and the run file it took them from (`run_file`: its name and hash); the rollout runs from the unit's own snapshot when a private run file names one. Per-case evidence, which lets an edit rerun only
the cases it touches, is not built yet.

A campaign is every suite on one loader, kernel and emulator, against a clone of
ZLKTR-Services pinned at one commit (the run file names it), so a change landing there
mid-campaign does not restart the tool under a suite. Suites and selections may run
beside each other, one machine in each of the emulator's places: a counted machine takes one
host thread and its clock does not move with what else the host does.

## The machine's clock

Every machine starts on the emulator's counted clock (the launcher's `--counted`,
`start_argv` in `xzboot/emulator.py`): the guest's time is counted from the instructions it
runs and stands while the machine is stopped. No case asserts a time on the host's clock.

| What | Counted on | Where |
|---|---|---|
| A guard: a wait for a console line, an SSH answer, a services runner | the machine's clock (`/machine` `clock-ns`), for the seconds the case names; and 3,600 s of the host's clock for a machine that has stopped | `Guard`, `guarded`, `Console.until`, `answered` |
| A services runner that says nothing while a line of its is waited for | 600 s of the machine's clock | `Runner.lines` |
| A hold: the release up 180 s with no reset (`release-*`, `rollout`; 100 s for the one `rollout` fetches by TFTP); 5 s for a stopped loader that must not restart | the machine's clock, with no reset in the hold, which makes it the guest's uptime | `machine_wait` |
| The hung kernel returned by the watchdog no sooner than 55 s after the loader started it (`auto-linux-hang`) | the machine's clock, from the loader's `WDOG1 started` line to the reset (`/machine` `reset-ns`) | `network_failure` |
| A time a result reports (`seconds_to_root`, `write_seconds`, `stock_prompt_seconds`) | the machine's clock | |

An emulator that has exited, or whose monitor fails, ends every such wait at its next look,
by name (`MachineGone`).

What the guest computes is counted, so a guest slowed by the host's other work has the same
seconds for it. An idle guest's clock runs at the host's pace. A wait in which the guest
idles while a host program works is therefore bounded only as well as that program gets to
run, and its seconds are set far above what the program takes.

What stays on the host's clock:

- the wait for the emulator's lease and for a started machine's sockets (no machine runs yet);
- the bound for a stopped machine;
- one SSH connection of a case: 5 s to connect and 40 s to answer. A connection that ends
  so is made again until the guest answers, under a guard (`answered`), and the commands
  sent that way can run twice;
- the services runners' own limits: 8 s to connect (`unit.py`), and a time for each command.
  They are the ones the unit is written with and are not retried, so a machine slowed far
  enough can still fail a case there, with the runner's error in the case's log;
- the stamps in `console.times`, which say when this host read a line.

A case whose machine the lease refused within `--lease-wait` ends `blocked` (exit 75) with
its suite: not run, never a failure. A case a fault campaign needs first and runs itself
(`loader-install` for `loader-faults`) is recorded as a case of its own.

On the counted clock the guest's four processors take turns on one host thread, so a guest
that works is slower against the host than before, and one that idles is not. The writer's
cases and their times are in [what a change to the writer reruns](#what-a-change-to-the-writer-reruns).
Of the cases measured on 2026-12-26 (emulator v20261226-2; the life of a case's machines on
the host's clock), these are over ten minutes and so are not targeted checks as they are:

| Case | Time | Instead |
|---|---|---|
| `rollout` | 2,809 s; 4,854 s on 2026-12-27, the whole command, with its attach step; 3,249 s on 2027-01-01, the whole command, with the start from `kernel_b` | the full suite, before a flash |
| `loader-a-faults`, its cut trial | 1,358 s on 2026-12-27, beside other sessions' work (host load 15 to 18): the write finished from a third machine, after the cut and a cold start, then restored | the full suite; a trial cannot be selected by name (not built, as for `kernel-faults`), so a change to the loader writer runs what is [below](#what-a-change-to-the-writer-reruns) |
| `kernel-faults`, its cut trial | 651 s: the resumed write rewrites the slot from a second machine | not built: a campaign's trials selectable by name, so a change to the slot writer runs `kernel-install` (378 s) and the refused erase (225 s), and the cut stays in the full suite |

### What a change to the writer reruns

A change to the writer (zlktr-services `delivery/bootloader.py`, `nand_io.py`, `remote.py`, or the
block writer in the recovery root) reruns these, and nothing longer:

| Check | Shows | Measured |
|---|---|---|
| the services project's host tests | the plan, the position, every refusal | seconds |
| `loader-install` | the whole write of a copy from recovery, the restart into it, the restore | 254 s |
| `loader-faults` | one power cut resumed and one refused write | 267 s and 164 s, after its `loader-install` |
| `loader-install-lost` | the connection lost inside a step: the writer waited for, the same package finishing, the new loader started, the whole chip then the start with the package's boot partition | 295 s |

Measured on 2026-12-26 (emulator v20261226-2, the life of the case's machines on the host's clock,
the wait for the emulator left out, the start chip taken from the build store; making that chip
adds about three minutes). The cases are independent and may run beside each other.

The emulator is not the hardware. These suites prove the loader's logic, the ROM's
choices on the captured ROM image, and the order of the writers' steps. They do not
prove DDR margins, panel timing, the unit's network, or anything about a build that has
not been installed on the unit. The emulator's NAND has no worn cells: it shows no bit error that
was not injected, so not the real margin of the ECC, no block goes bad during a write, and an
erase or a program takes no time, so not how long a step takes on the unit. [status.md](status.md) lists what is proven where.
