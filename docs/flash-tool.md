# The unit's tools, and a release as a package

**The adopted design, with no code yet** (the owner, 2027-01-01). Until a writer is replaced, the unit is written as
[writing the unit](cutover.md) says, and the rules there and in AGENTS.md hold. It follows the owner's answers of that day:
one go covers a printed, rehearsed update; a release is a package; small Zig tools in **zlktr-tools** mount,
dismount, format, back up and flash, mainly from the recovery system, and are packaged into its partition;
the tools are stateless, and Services keeps what is a server or manages state and resources; the writers are
lifted over; a release can come from a USB stick with no Mac; and the unit can always be brought back to a known state.

## Who does what

| Project | Holds |
|---|---|
| zlktr-tools | the tools and the libraries under them: the NAND, UBI, the release package. No store, no address, no settings, nothing remembered between two runs |
| ZLKTR-Services | the boot server; the store: releases, backups, the record of each write, the journal; the hold that keeps one command at a time on the unit (`holding.py`); the command on the Mac that runs an update (below), and the one SSH connection it and `xs load` use. It knows no NAND: the order of regions, when each may be written and every refusal are the tools' or stand in `release.json`; it runs them and keeps what they say |
| ZLKTR-UBoot (here) | the loader's source, its build and its published contract; the rehearsal of every tool and of the whole update on the emulator, from the boot ROM's reset; the model of every state a power cut can leave; making a release package, and the FIT packaging (`image/package.py`, which needs mkimage and dtc), moved from Services |
| ZLKTR-XZ | the deck and the supervisor; the recovery, utility and system images. Its recovery image takes the tools from zlktr-tools at a pinned commit, as it takes Core. Its deck shows a release on a stick and takes the go (below) |
| ZLKTR-Linux | the kernel, its recovery variant and the board's tree. Recovery gets what the release kernel has for a stick: the two sockets' USB host, USB storage and exFAT, and no other file system |

What is in zlktr-tools already, the offline packing of the jogs' resources and its inspector, stays as it is. Writing a
jog's firmware is not part of this.

## The tools

Each is one static program of its own for the unit, with its decisions in a library that reads a file in place of the chip, so they are
tested on the Mac. A tool is told everything by its arguments and its input. It prints one JSON object, and ends with 0 done,
1 refused with nothing changed by this run, 2 stopped with something changed. On standard error it says how far it is, one JSON object a line: each region's start and end, and blocks done
of blocks at most four times a second. A line nobody reads is dropped: progress never holds up a write. Names are to be agreed.

REGION is one of `loader-1`, `loader-2`, `kernel_a`, `kernel_b`, `system`, `config`, `data`, `env`, and `ubi`, the whole partition with its
three volumes. A tool finds each by the
partition names and sizes of the running kernel, and refuses a chip that is not laid out so.

| Tool | Arguments | Does |
|---|---|---|
| `zlktr-state` | `[REGION...]` | reads only: what each region holds, by the SHA-256 of its content and the name it gives itself (a loader's build, a FIT's image, a volume's image), its correctable and uncorrectable errors, and whether the volumes are laid out |
| `zlktr-backup` | `REGION` | the region to standard output, read twice and refused when the two differ; on standard error its SHA-256 and one for each erase block, which is the LIST of a later write. `config` and `data` as a whole volume; `ubi` by its good blocks, the bad ones named |
| `zlktr-flash` | `REGION --expect LIST [--plan]`, the new content on standard input; or `kernel_a --close --expect LIST` | writes one region, whose blocks must be what the backup's LIST says, or those of a cut write (below): anything else is refused. Each block is read back. `--plan` prints the blocks in order and writes nothing. `--close` erases only the slot's first block, so that the loader passes the slot over and starts recovery |
| `zlktr-format` | `config`, `data` or `layout --expect LIST` | empties one volume, or lays the whole partition out with its three volumes, the blocks' erase counts kept |
| `zlktr-mount`, `zlktr-dismount` | `config`, `data`, `system`, `usb1` or `usb2`, and a directory | a volume, or the stick in that socket (exFAT), mounted (read-only unless `--write`), and let go, its data on the flash first |
| `zlktr-release` | `check`, `compare`, `apply [--plan] --saves DIR` or `--no-backup`, the package as a file or on standard input | a whole release ([below](#a-release-is-a-package)), over the same libraries as the tools above |
| `zlktr-restart` | `normal` or `secondary` | today's `recovery-reboot`, moved |
| `zlktr-load` | a FIT on standard input | starts that kernel by kexec, with the unit's own address in its tree; writes nothing. This one and `zlktr-release` are in the utility and system images too; there `zlktr-release` only checks and compares |

Rules they all keep, from today's writers:

- They write only when the running system is recovery, with nothing of the flash in use. Recovery says what it is in its kernel's command line (`zlktr.image`); a
  normal start, or one that does not say, is refused. Whether that recovery came from `kernel_b` or the network does not matter to a write.
- No write without a save. A tool has nowhere safe to keep one, as the unit's memory goes with the power, so the save is streamed to the Mac and kept there
  first, and its LIST is the `--expect` of the write. `zlktr-release apply` makes its own, in `--saves` on the stick, read back before the first erase; with no place for
  them it wants `--no-backup` said instead.
- A cut write is finished by running the same command again, with the same LIST. Nothing is remembered: each block must be the old one, the new one or, for the ROM's
  control blocks, the step between them that the order makes; at most two may be none of these, one from a cut on the way there and one from a cut on the way back.
  Anything else was changed by another, or was cut three times, and is refused. The way on is then `zlktr-release apply --no-backup`, which takes the chip as it is. `system` is written as a UBI volume update, whose cut state is
  UBI's own mark: there the rule is that the mark is set and the layout is as it was.
- The first save is the save. A region that already has one from this update, on the Mac or on the stick, is not saved again, and its LIST is the one used: a
  half-written region would else be kept as what was there. The saves of an update are under the package's SHA-256, and are put aside with a date when it is done,
  when its go is cancelled, or when an update to another package starts: their LISTs would not fit the chip any more. Put aside is not deleted: after an unfinished update they are
  still the last whole content, and the command says so.
- What is not written does not change. A write reads the other regions before and after, and is not called done when one differs: `boot`'s other copy, `env` and the
  other slot; `config` and `data` for a write of `system`.
- A FIT is refused when its own tree places the slot, or a partition it attaches (`ubi.mtd=`), elsewhere than the running kernel does.
- Each block is read back through the error correction and its corrected and uncorrectable bits are counted, so that wrong parity does not pass.
- A bad block in a loader copy, a slot or `env` refuses the write; nothing is moved round it. In `ubi` bad blocks are counted and skipped, and a page that is all
  0xFF is left erased, as programming it would spoil a later write of UBI's.
- Everything a write needs is in memory and checked before the first erase, room in `/tmp` included, with the package and the region's own content together.
  Only `ubi` is too large (230 MiB): it is put back from a stream, with the LIST of the new content given too, and each block is checked against that before its erase.
- A tool that writes, restarts or loads takes a lock on the unit (`flock` on a file in `/run`) for its own run, and refuses when another has it: a lost connection
  leaves a writer running, and a second computer may be there. Services' hold is the other half: it is on the Mac, and lasts through an update's restarts.
- A loader copy is written only while the other reads back whole, and in the order that keeps one startable at every moment
  ([architecture](architecture.md#the-loader-copies-and-how-they-are-written)).
- `env`, the unit's identity, is refused by `apply` and `zlktr-format`. `zlktr-flash env` takes only a block that decodes and has this unit's own address and
  serial number, or any that decodes when the one on the chip does not. It is for putting a backup back.
  Today's writer also refuses a block that changes `release`, `rev_boot`, `rev_kernel`, `rev_rootfs`, `rev_apl` or `ubifs_formatted`. That check goes: only the
  stock system read them.
- `bb1` and `bbt` have no name here, so no tool can write them.

Today's loader and slot packages hold the partition before and after, made on the Mac from a capture of the unit. They go. The tool
gets the plain loader or FIT, and writes it through the kernel's error correction; only the ROM's four control blocks are made and written raw.
The first test of the lift is that the chip then holds, bit for bit, what today's package writes. If it does not for a loader copy,
the release carries that copy's raw blocks instead, and the rest of this stands.

## A release is a package

One uncompressed tar file, about 11 MB, which fits recovery's 32 MiB of `/tmp`:

| File | What |
|---|---|
| `release.json` | the release's name and date; its target, the unit or the emulator, and a tool refuses the other's; for each file below its region, size and SHA-256; the commits of the projects it was made from; the loader's build, the kernel's key and the system volume's layout; the rehearsal that passed on it |
| `loader.imx` | the loader, for both copies |
| `release.itb` | the release kernel and tree, for `kernel_a` |
| `recovery.itb` | recovery with these tools in it, for `kernel_b` |
| `system.ubifs` | the system volume |

It never holds `config`, `data` or `env`: those are the unit's own. It is made once, from a run file whose every image passed the
rehearsal, and is not made when one did not. The hashes show damage, not who made it. Signing is not part of this.

## The known state

A unit is **in release R** when `zlktr-release compare` of R says so, by reading the chip:

1. both loader copies read back as R's loader, and the four control blocks agree and name both;
2. `kernel_a` and `kernel_b` hold R's two FITs, and nothing after them;
3. the three volumes are laid out as R says, and `system` holds R's image, with no update left unfinished;
4. no region needed more correction than the chip's code can give;
5. the identity decodes. It is not compared with R, which does not know it;

and when, after a power-on with nothing served, the unit says it runs R's loader, kernel and system volume. That last
part is a check from the Mac, by SSH: recovery cannot see it.

`config` and `data` are kept, and are not part of it. **Back to new** is the same with both emptied by `zlktr-format`.

From recovery, `zlktr-release apply` brings a unit to R from whatever it holds: another release, a cut write, or a damaged region. Recovery is reached
by the network, from `kernel_b`, or by the second loader copy. With both loader copies unreadable none of these is there, which is why one is written
only while the other is whole.

## An update

On the Mac, one command of Services', because an update's sequence, records and way back are state; each write in it is one run of a tool. Its name here is `xs update RELEASE`:

1. It asks what the unit holds while the unit runs what it runs: `zlktr-release compare`, sent to the unit's memory, only reads. It checks that the loader fetches
   the name the boot server serves. It prints every write in order, every backup and where it is kept, every restart, and the rehearsal the release passed.
2. It says headphones off, level down, and waits for the owner's one go, which covers the restarts too. Then it starts recovery and compares again: a plan that is
   no longer the printed one ends it there, with nothing written.
3. For each region that differs and has no save from this update: `zlktr-backup` to the store, then the write with the backup's LIST as `--expect`.
4. The order, which the tools hold to:

   | | Write | A power cut here leaves |
   |---|---|---|
   | a | loader copy 2 | copy 1 and the old release |
   | b | `kernel_b` | the old release |
   | c | a restart into copy 2 with nothing served. `zlktr-restart secondary` asks for both: a loader started as copy 2 by that restart tries `kernel_b` before `kernel_a` ([boot order](architecture.md#boot-order-and-fallback)). The new loader and the new recovery have then both run on the unit. Copy 1 is not written unless the running system says this loader started it | as b |
   | d | loader copy 1 | copy 2, which starts the old release |
   | e | `kernel_a` closed, when `system` or `kernel_a` differs | recovery, by itself |
   | f | `system` | recovery, by itself |
   | g | `kernel_a` | recovery, by itself |

   What does not differ is passed over, and with the same loader so is c. Closing `kernel_a` first is new: today a cut in `system` leaves a release that cannot mount its root
   and restarts without end.
5. A restart with nothing served, and the checks of the known state.

It stops at the first thing that is not as expected and says what the unit holds. The same command again goes on from there, since each region is compared first.
`xs update --back` puts the saves of the last update back by the same tools and in the same order, a to g: the order is what makes a cut safe, whichever way the content goes.
When the recovery put back is from before these tools, the command sends them to the unit's memory. A stick cannot: the first release with them is the oldest it can go back to.

For step c an update clears the boot server's selection (`xs select --clear`), says what was selected and leaves it cleared, as step 5 wants nothing served too; its last lines name the command that selects it again.
Another session may select in between, so the restart is believed only by what the unit then says it runs: copy 2 with this loader, and the `kernel_b` just written. Anything else ends the update before copy 1.
Services' hold is one, around the whole run.

## An update from a stick, with no Mac

The stick is exFAT, as the deck's own are, with room for the saves (up to about 24 MB). The folder `zlktr/` is one a person sees and fills on a computer:

| In it | What |
|---|---|
| `*.tar` | packages, by any name. The deck lists them all, the newest `release.json` first, and the person picks one: none is picked for them |
| `go.json` | the go: the package's file name and its SHA-256. At most one. Written last, to another name, flushed and renamed |
| `saves/` | what each region held before, and its LIST |

The same order, by `zlktr-release apply`:

1. On the running deck, with both decks stopped, the system settings list the releases on the stick. For the one picked the deck runs `zlktr-release compare`, which reads only, and shows the release's name, the regions that
   differ and where the saves go. The person puts headphones off and the level down, and presses to go. That is the one go.
2. The deck writes the go to the stick and starts the recovery that is in the package, by `zlktr-load`. So it does not depend
   on what `kernel_b` holds.
3. Recovery's supervisor looks for a go at each start. With one whose hash is the package's, it reads the package into memory and runs `apply`, with the saves on the stick. The
   screen shows how far it is and what stopped it; `apply` runs the same when the screen does not.
4. After step c's restart, or after a cut that leaves recovery, the same go is found and the work goes on. A running deck that finds a go compares again, whoever wrote it: with
   regions that differ it offers to go on or to cancel, which removes the go; with none it removes the go and says the release is in.
5. The go is removed only by that cancel, or when the chip compares as the release; the unit then restarts. When `apply` refuses or stops, the go stays, and the screen asks for the unit to be turned off and on. The running deck then says which release it is.

Without a go, a stick in recovery does nothing. A unit whose deck does not start, but which comes up in recovery, takes a go that a computer has put on the stick. A stick does not help a
unit whose release starts and then fails before its settings can be reached, as nothing counts failed starts; that one needs the Mac. The way back is a package like any other: an older release on
a stick, or the saves put back from the Mac.

## What moves, and the order

Each step starts with a test that fails: the new tool against the chip today's writer leaves, and against each cut and each refused write. Today's code is removed in the
step that replaces it, so there are never two writers in use.
The list of what a writer must refuse is Services' own tests of today's writers (its branch topic/writer-tests for the slot and loader writers; the volume and
environment writers' follow): each check there has a case for the Zig tool before the Python goes.

| # | Lifted | From | Its first test |
|---|---|---|---|
| 1 | the lock, and the libraries' chip: geometry, a block erased, programmed and read back, `mtd-block-write` and `recovery-reboot` | ZLKTR-XZ `src/recovery/`, `src/os/mtd.zig` | first of all, a loader copy written through the kernel's error correction gives the same bits as today's package, on the emulator; then the recovery start of ZLKTR-XZ, with the programs taken from zlktr-tools |
| 2 | `zlktr-state`, `zlktr-backup` | Services' captures | they say of a prepared chip what it was prepared with; a bad block, and a page past mending, each said |
| 3 | `zlktr-flash kernel_a`, `kernel_b` | `delivery/slot.py`, and `xzboot slot-package` here | `kernel-install`: the same chip, bit for bit, as today's package leaves; then `kernel-cut`, `kernel-refused` |
| 4 | `zlktr-flash loader-1`, `loader-2` | `delivery/bootloader.py`, and `xzboot boot-package` here | the same for both copies; the model's 868 interrupted states over the blocks `--plan` prints; then the cut, refused and lost-connection cases |
| 5 | `zlktr-flash system`, `zlktr-format`, `zlktr-mount`, `zlktr-dismount` | `delivery/flashroot.py` | `config` and `data` the same before and after; a cut in the volume's update, which has no case today |
| 6 | `zlktr-flash env` | `delivery/bootenv.py` | another unit's block refused; a cut write put right from the backup |
| 7 | the package, `zlktr-release`, and `xs update` | new; in the order above | `rollout` runs `xs update` and `xs update --back` in place of its own sequence, so what is rehearsed is what the unit gets; a cut in each of a to g, and what then starts; after a cut in the middle of each region the same command again and then `--back` gives the chip from before the first run; then `apply` from a half-written chip |
| 8 | `zlktr-load`; `xs load NAME` is then the catalog's file sent to it. | `delivery/kexec.py` | an image started from recovery and from a release, with the unit's address; a damaged FIT refused |
| 9 | the stick: recovery's USB host, storage and exFAT (ZLKTR-Linux, can start at once); the go at recovery's start and the progress on its screen; the release in the deck's system settings (ZLKTR-XZ) | new | on the emulator with its stick: an update from the go to the new release with no network; the stick pulled, full, and with a damaged package; a cut in each of a to g |
| 10 | recovery with the tools goes to `kernel_b` with the next release; what of `mtd-utils` is no longer used leaves the image | | the whole suite; then the unit, on the owner's one go |

The unit is not written before step 10 unless the owner asks for it; if it is, by whichever writer its region has at that moment.

`xs deck`, which puts a deck program in the running utility image's memory, is no writer: it stays on the same connection, and takes the unit's lock.

What stays here: the loader and its build, the rehearsal, the ROM's model, the codec the rehearsal reads chips with. `xzboot boot-package` and `slot-package` go with steps 3
and 4, with the rule that a restore package is checked by hand ([writing the unit](cutover.md)), which `--expect` replaces.

## Decided

| Question | The owner's answer, 2027-01-01 |
|---|---|
| How zlktr-tools is published | a session does it: Ops makes the remote, pushes its commits as they are and adds the submodule |
| May an update write both loader copies | yes, copy 2 first |
| A release from a USB stick, with no Mac | yes, now |
| Signing releases | not now. Until then a stick with a go is trusted as the Mac is |
