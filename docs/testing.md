# Testing

`uv run xzboot check` runs the host tests and the source, build and document checks.
`uv run xzboot test --image NAME` runs one emulator suite. This page says what the
suites cover and, as important, what they leave to other projects.

## What a run uses

Every input of a run is named in a run file ([runs/default.toml](../runs/default.toml),
or `--run FILE`): the emulator and services checkouts, the loader build, the
images by kernel and root store key, and each capture by path and SHA-256
([runfile.py](../xzboot/runfile.py)). No code holds a default path. A missing input
is an error before anything starts. The result records the run file and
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
| diagnostic | `diagnostic` (a console shell as init) | The loader's own mechanisms at its prompt: the board as it leaves it and a FIT read from a kernel slot (`slot-a`), correctable and uncorrectable ECC (`slot-ecc-*`), each part of a FIT refused when corrupted (`fit-components`), the audio links' pads off the links after a restart that left them there (`audio-pads`), and the ROM's choices (`fcb-fallback`, `fcb-mended`, `fcb-missing`, `fcb-redirect`, `loader-header-fallback`, `loader-headers-missing`, `loader-body-fault`) |
| utility | `utility` | `utility-tftp`: the loader fetches, verifies and starts the utility image and its kernel reaches init |
| recovery | `recovery` | The first copy at a power-on: recovery fetched (`recovery-tftp`, with an erased environment in `auto-no-identity`, with the cable in the switch's port 5 in `auto-other-jack`), a damaged kernel_a refused and recovery started from kernel_b (`primary-slot-b`), each word a restart can leave, with the picture, the slot and the command line that go with it (`start-words`), and the stop at the console with no file (`primary-stop`) or no cable (`hub-no-link`). The second copy by its own policy (the other `auto-*`): no DHCP, no boot server, no file, a corrupted file, a kernel that hangs until the watchdog, each kernel slot, bad blocks before and inside the FIT, a FIT too long or corrupted, fallback between slots, recovery in B chosen over a kernel in A, TFTP first. The writes, over the loader the unit holds: every interrupted state (`loader-states`, `loader-a-states`), each writer whole with its restore (`loader-install`, `loader-a-install`, `kernel-install`), with one power cut resumed and then restored (`*-cut`) and with one refused erase (`*-refused`), a connection lost inside a step (`loader-install-lost`), both loader copies written by the kernel from the plain loader (`loader-kernel-ecc`), what the unit's own tools say of a chip (`flash-state`), a kernel put in memory and started by them (`slot-load`), and `rollout` |
| release | `release` (no ramdisk) | `release-tftp`, `release-slot-a`: a kernel and device tree only, on a chip whose `ubi` holds the run file's system volume, put there by `xs flashroot update` from recovery as on the unit. The kernel mounts `ubi0:system` read-only and starts `/sbin/supervisor` with no NAND write up to init; then it stays up 3 minutes with no reset, writes only inside `ubi`, and answers an SSH login (the development plan, its host key on config) |

Every case is selectable by name (`--case`) and starts from its own chip, laid down by one
function ([chip.py](../xzboot/chip.py)): the run file's laid-out chip, the loaders the case names in
the two copies, a made identity whose saved boot command must never run, and the kernel slots
erased but for what the case puts there. The write cases start from the run file's `present`
loader in both copies. Where a loader copy is written whole, cut or refused, or its states are checked, copy 2 has `present_second`, if the run file names one, at its own length;
with one loader for both, copy 2 is declared a page longer, so the FCBs name two lengths and every write rewrites them, as between builds of two sizes. The kernel-slot cases have the build under test in copy 2. Every loader start
is checked by its build line and its entry line ([boot.py](../xzboot/boot.py)), so a case cannot pass on the wrong copy.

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

## A loader copy written by the kernel

`loader-kernel-ecc` gives recovery's kernel the plain loader for both copies, through its own error correction, and
compares the chip with the loader package: every byte is the same but the last two of each written page's 2,112, which
lie past the four ECC blocks. The package has them 0, the kernel leaves them erased. The captured ROM then starts copy 1,
and copy 2 with copy 1's header erased. It is the ground of the writer to come ([flash tool](flash-tool.md)); about a minute and a half.

## What the unit's tools say of a chip

`flash-state` ([tools.py](../xzboot/tools.py)) starts recovery on a chip whose every region is known: two loaders, both slots, the system volume and the identity,
with a page that is mended and one past mending, bad blocks in a slot, the identity's partition and among the volumes', a control block the ROM mends, one it passes over and one that names the other copy,
a volume's block whose erase header is lost and one whose volume header shares its page with a loss. `zlktr-state` names each region by the hash of its content and says each of those.
`zlktr-backup` gives a slot, a volume and the whole `ubi` partition, each compared with what the chip holds, and `ubi` with the hash of each block; it marks a slot with a lost page not whole, refuses a region it has no name for, and ends with 1 when its reader goes away.
A block that does not say whose it is leaves no volume whole, and a partition of two makings is refused by the tool and by the kernel.
Then the kernel has the volumes attached: they have the same hashes, such a block is still said, and a copy of what the kernel writes to is refused. A volume whose update was cut is said, attached and not.
Up to the attach the chip is compared and is unchanged; from there the kernel writes to the `ubi` partition, and the case shows only that nothing else was written. The tools are the recovery image's own ([flash tool](flash-tool.md)): both this case and `slot-load` need a recovery root that has them, 1a87f824 or later.

`slot-load` has recovery refuse, by `zlktr-load` and with nothing left in memory, an image that is cut, one with a bit turned, the unit's own on the emulator, and
a slot with a page lost in its image; one lost past the image's end does not matter. It loads one, is refused a second beside it, and takes it out again.
Then it starts recovery from kernel_b, and that recovery starts the release from kernel_a: no reset of the SoC, no loader between,
the unit's Ethernet address and the loader's copy handed on, and no write until the release mounts its volumes.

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
   starts it from there, through the loader that copy keeps. From it the services flash-root tool puts the system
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

`rollout-loader` is the same path for an update that writes the loader's copy 1 alone: steps 1 to 3; a restart into
copy 2 with nothing served, whose loader starts the installed recovery from `kernel_b`; a power-on into the installed
release, held 3 minutes; and copy 1 put back. Copy 2 holds the run file's `present_second` where the unit has another loader there than in copy 1.

With a private run file that names the unit's whole-chip snapshot, the rehearsal starts from
the unit's own flash, its bad block marked. It differs from a sitting in that the FITs
carry the emulator's tree, and the returns to recovery after a release, and step 3's restart, are a reset
of the machine.

## The start chip, kept

`rollout` and the release cases start from a chip that holds a system volume (`start_chip` in
[chip.py](../xzboot/chip.py)). Making it takes a machine: a recovery boot and the volume written by the services'
flash-root writer, about three minutes. It is the same bytes whenever its inputs are (four
makings on 2026-12-25 and -26, on two emulator builds, one SHA-256), so it is kept in the
build store, `$ZLKTR_BUILD_DIR/chip/<key>/` with `image.gz` and `manifest.json`
(`xzboot/kept.py`). The FITs in the kernel slots are laid down afterwards, and are not part of it.

The key is the SHA-256 of the kind (`start-chip`) and the inputs as sorted JSON,
the scheme of the kernel's store (`kernel/<key>/`). The inputs, each a SHA-256: the
laid-out chip capture, the boot template capture, the loader's image and the
system volume; and a scheme number raised
by hand when the layout code changes the bytes it lays down. The programs that write the
chip (the recovery image, the flash-root writer, the emulator) are not in the key, so a
change to the writer still finds the chip.

The rule, shared with the kernel's store: data in the key; a tool either in the key (the
kernel keys its build image) or left out with a named remake-and-compare. Here the remake is
a full suite that uses it.

A selection of cases (`--case`) takes the kept chip; a miss, or an entry that fails its
check (its manifest is for other inputs, or its image is not the bytes the manifest names),
makes it again and keeps it. An error reading an entry, a full disk among them, ends the run:
it is never taken for a miss. A full suite makes the chip once and compares. If the bytes
differ the suite fails, with both SHA-256s and what wrote the kept entry (its manifest
records the loader commit, whether that tree was modified, the emulator build's commit and
the services commit). The scheme number is then raised so
a new entry is kept, and the targeted checks are run again. A sound entry is never replaced
under its key; two runs keeping at once are settled under the directory's lock, and the one
that comes second with other bytes is refused. The `start` of the case's `result.json`
says whether the chip was made or taken (`made`) and its key (`kept`).

## Evidence and its limits

The services runners a case starts (the loader, slot and flash-root writers) keep their
records in a store of the case's own, `xs-store` in the case's directory, made by the case;
nothing a case writes goes to the machine's store, which holds the unit's write records. A passed case's large before and after
images there are pruned with its other large files.

A full run of a suite writes its entry in [validation.json](../reference/validation.json)
with the hashes of everything it ran. A passed run of selected cases (`--case`) is added
to the suite's list under `selected`, beside the suite's last full pass and never in its place: it is for a
change to an input only those cases read, such as another kernel in the run file's images,
and the next full pass of the suite removes it. One whose every case has a newer pass on the
same loader build may be taken out before that, in a commit that says so. A passed case keeps its logs and records but not
its bulk (captures, package images, network captures); a failed case keeps everything.

The entries in that file are each suite's latest full pass, each naming the loader, kernel,
roots and emulator it ran on, and the run file it took them from (`run_file`: its name and hash); the rollout runs from the unit's own snapshot when a private run file names one. 
A loader is qualified by every suite on one loader, kernel and emulator, against a clone of
ZLKTR-Services pinned at one commit (the run file names it), so a change landing there
does not change the tool under a suite. Suites and selections may run
beside each other. Nothing limits how many machines run: look at `zlktr-emu status` and the
host's load first. A counted machine takes one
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
| The hung kernel returned by the watchdog no sooner than 55 s after the loader started it (`auto-linux-hang`) | the machine's clock, from the loader's `WDOG1 started` line to the reset (`/machine` `reset-ns`) | `second_copy` |
| A time a result reports (`seconds_to_root`, `watchdog_seconds`) | the machine's clock | |

An emulator that has exited, or whose monitor fails, ends every such wait at its next look,
by name (`MachineGone`).

What the guest computes is counted, so a guest slowed by the host's other work has the same
seconds for it. An idle guest's clock runs at the host's pace. A wait in which the guest
idles while a host program works is therefore bounded only as well as that program gets to
run, and its seconds are set far above what the program takes.

What stays on the host's clock:

- the wait for a started machine's sockets, 30 s (no machine runs yet);
- the bound for a stopped machine;
- one SSH connection of a case: 5 s to connect and 40 s to answer. A connection that ends
  so is made again until the guest answers, under a guard (`answered`), and the commands
  sent that way can run twice;
- the services runners' own limits: a time to connect and one for each command, ten times
  the ones the unit is written with (`tests/emulator/machine.py` there). They are not retried, so a machine slowed far
  enough can still fail a case there, with the runner's error in the case's log;
- the stamps in `console.times`, which say when this host read a line.

On the counted clock the guest's four processors take turns on one host thread, so a guest
that works is slower against the host than before, and one that idles is not. The writer's
cases and their times are in [what a change to the writer reruns](#what-a-change-to-the-writer-reruns).
Measured on 2027-01-01 (emulator v20270101-1, two or three machines at once, host load 4 to 12; a case from
its start to its result, on the host's clock), these are over ten minutes and so are not targeted checks:

| Case | Time | Instead |
|---|---|---|
| `rollout` | 5,044 s | before a flash; a targeted change runs the case of the step it touches |
| `release-tftp`, `release-slot-a` | 1,953 s and 1,511 s; the first made its start chip. The release's guest works all through its 3 minutes, so it runs far behind the host | `release-slot-a` for the slot path, `release-tftp` for the fetch, never both for one change |
| `loader-cut` | 686 s: two boots, the write finished from the second, then restored | `loader-a-cut` (571 s) cuts the same writer in the longer of its two orders |

The boot-policy cases take about a minute each, the two states cases 20 and 45 s, and the whole diagnostic suite five minutes.

### What a change to the writer reruns

A change to the writer (zlktr-services `delivery/bootloader.py`, `nand_io.py`, `remote.py`, or the
block writer in the recovery root) reruns these, and nothing longer:

| Check | Shows | Measured |
|---|---|---|
| the services project's host tests | the plan, the position, every refusal | seconds |
| `loader-install` | the whole write of copy 2 from recovery, the restart into it, the restore | 550 s |
| `loader-a-cut` | a power cut in copy 1, finished by the same package, then restored | 571 s |
| `loader-a-refused` | one refused erase, which stops the writer | 230 s |
| `loader-install-lost` | the connection lost inside a step: the writer waited for, the same package finishing, the new loader started, the whole chip then the start with the package's blocks | 292 s |

A change to the slot writer runs `kernel-install` (479 s), `kernel-cut` (530 s) and `kernel-refused` (398 s).
The cases are independent and may run beside each other.

The emulator is not the hardware. These suites prove the loader's logic, the ROM's
choices on the captured ROM image, and the order of the writers' steps. They do not
prove DDR margins, panel timing, the unit's network, or anything about a build that has
not been installed on the unit. The emulator's NAND has no worn cells: it shows no bit error that
was not injected, so not the real margin of the ECC, no block goes bad during a write, and an
erase or a program takes no time, so not how long a step takes on the unit. [status.md](status.md) lists what is proven where.
