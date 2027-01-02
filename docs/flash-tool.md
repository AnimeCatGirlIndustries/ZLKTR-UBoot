# The unit's tools, and a release as a package

**The adopted design** (the owner, 2027-01-01). Of its code, the package of step 1 of [the lift](#what-moves-and-the-order) is there. Until the tools are, the unit is written as [writing the unit](cutover.md) says,
on the owner's one go for a printed, rehearsed plan ([AGENTS.md](../AGENTS.md)). That rule is for sessions; on the deck the go is the press of the person at it ([from a stick](#an-update-from-a-stick-with-no-mac)). The design follows the owner's answers of that day:
one go covers a printed, rehearsed update; a release is a package; small Zig tools in **zlktr-tools** mount,
dismount, format, back up and flash, mainly from the recovery system, and are packaged into its partition;
the tools are stateless, and Services keeps what is a server or manages state and resources; the writers are
lifted over; a release can come from a USB stick with no Mac; and the unit can be brought back to a known state.

## Who does what

| Project | Holds |
|---|---|
| zlktr-tools | the tools and the libraries under them: the NAND, UBI, the release package, the order of an update. No store, no address, no settings, nothing remembered between two runs |
| ZLKTR-Services | the boot server; the store: releases, saves, the record of each write, the journal; the hold that keeps one command at a time on the unit (`holding.py`); the command on the Mac that runs an update, and the one SSH connection it and `xs load` use. It knows no NAND: the order and every refusal are the tools'; it runs them and keeps what they say |
| ZLKTR-UBoot (here) | the loader's source, its build and its published contract; the rehearsal of every tool and of the whole update on the emulator, from the boot ROM's reset; the model of every state a power cut can leave; making a release package, and the FIT packaging (`image/package.py`, which needs mkimage and dtc), moved from Services |
| ZLKTR-XZ | the deck and the supervisor; the recovery, utility and system images. Its recovery image takes the tools from zlktr-tools at a pinned commit, as it takes Core. Its deck shows a release on a stick and takes the go |
| ZLKTR-Linux | the kernel, its recovery variant and the board's tree. Recovery gets what the release kernel has for a stick: the two sockets' USB host, USB storage and exFAT, and no other file system |

What is in zlktr-tools already, the offline packing of the jogs' resources and its inspector, stays as it is. Writing a
jog's firmware is not part of this.

## The tools

Each is one static program of its own for the unit, with its decisions in a library that reads a file in place of the chip, so they are
tested on the Mac. A tool is told everything by its arguments and its input. It prints one JSON object, and ends with 0 done,
1 refused with nothing changed by this run, 2 stopped with something changed. On standard error it says how far it is, one JSON object a line: each region's start and end, and blocks done
of blocks at most four times a second. Each line says the whole picture, so that a reader that starts in the middle needs no other: what is being brought in, the step and how many, the region, and whether it reads, saves, writes, restarts, is done, refused or stopped, the last
three with a reason of at most 56 characters (ASCII and Latin-1). The result is the last line there too. A line nobody reads is dropped, and a closed pipe ends nothing: progress never holds up a write.

REGION is one of `loader-1`, `loader-2`, `kernel_a`, `kernel_b`, `system`, `config`, `data`, `env`, and `ubi`, the whole partition with its
three volumes. A tool finds each by the partition names and sizes of the running kernel, and refuses a chip that is not laid out so. Content is taken without its erased tail: the `system` volume is
64 MiB and its image about 4.

| Tool | Arguments | Does |
|---|---|---|
| `zlktr-state` | `[REGION...]` | reads only: what each region holds, by the SHA-256 of its content and the name it gives itself (a loader's build, a FIT's image, a volume's image), its corrected and unreadable pages, and whether the volumes are laid out. A page that cannot be read, or that reads differently twice, goes into the hash as one fixed mark, and so does a volume whose update was cut, which the kernel does not let be read: a half-written region has a hash too |
| `zlktr-backup` | `REGION` | the region to standard output, read twice; its SHA-256 in the last line on standard error. A region with pages that cannot be read, or read differently twice, comes as far as it reads and is marked not whole; a volume whose update was cut gives nothing but that mark. `ubi` comes by its good blocks, the bad ones named, with the SHA-256 of each block |
| `zlktr-flash` | `REGION --expect SHA256 [--plan]`, the new content on standard input; or `kernel_a --close --expect SHA256` | writes one region. `--expect` is what `zlktr-state` said of it just before: anything else is refused. `--plan` prints the blocks in order and writes nothing. `--close` erases only the slot's first block, so that the loader passes the slot over and starts recovery |
| `zlktr-format` | `config`, `data` or `layout`, `--expect SHA256` | empties one volume, or lays the whole partition out with its three volumes, the blocks' erase counts kept. `layout` refuses a partition that has the three volumes, unless `--again` is said |
| `zlktr-mount`, `zlktr-dismount` | `config`, `data`, `system`, `usb1` or `usb2`, and a directory | a volume, or the stick in that socket (exFAT), mounted (read-only unless `--write`), and let go, its data written out first |
| `zlktr-release` | `check`, `compare [--saves DIR]`, `apply --saves DIR` or `--no-backup`, the package as a file or on standard input | a whole release, over the same libraries. `compare` prints what differs and the steps that are left, in order, or that the update is done. Of DIR it reads only the open set's record ([saves](#the-steps-of-an-update)); from the Mac the command sends that file |
| `zlktr-restart` | `normal` or `secondary` | today's `recovery-reboot`, moved |
| `zlktr-load` | a FIT on standard input, or `--release FILE` for the recovery in a package; `--start` | puts that kernel in memory for kexec, with the unit's own address in its tree; writes nothing. The start is the supervisor's own orderly stop, which finds a loaded kernel and starts it: `--start` asks for it, and the deck asks itself. `--release` adds the word `zlktr.go` to the command line; it is the deck's way, and the Mac sends the FIT. `--unload` takes a loaded kernel out again, as the deck does when the restart is not reached, removing the go with it: a later restart would else start recovery. This one and `zlktr-release` are in the utility and system images too; there `zlktr-release` only checks and compares |

Rules they all keep:

- They write only when the running system is recovery (the word `recovery` on its command line), with nothing of the flash in use.
- What is not written does not change. A write reads the other regions before and after, and is not called done when one differs: the other loader copy, `env` and the
  other slot; `config` and `data` for a write of `system`.
- A FIT is refused when its own tree places the slot, or a partition it attaches (`ubi.mtd=`), elsewhere than the running kernel does.
- Each block is read back through the error correction and its corrected and unreadable bits are counted, so that wrong parity does not pass.
- A bad block in a loader copy, a slot or `env` refuses the write; nothing is moved round it. In `ubi` bad blocks are counted and skipped, and a page that is all
  0xFF is left erased, as programming it would spoil a later write of UBI's.
- Everything a write needs is in memory and checked before the first erase, room in `/tmp` included, with the package and the region's own content together.
  Only `ubi` is too large (230 MiB): it is put back from a stream, with its blocks' hashes given too, and each block is checked against those before its erase.
- A loader's image ends in its own length and SHA-256, from the next build on; the two the unit holds today (0f33bab8, 0c45dcf8) the tools know by their hashes. So whether a copy's content is good is read from the copy itself, whatever package is at hand.
  Reading without an error is not enough, as erased blocks do too.
- The ROM's four control blocks belong to both copies, and while copy 1 is written they send the ROM to copy 2. So copy 2 is **whole** when its content is good, and copy 1 when its content is good, at least one control block that decodes names it, and none names copy 2 in its place.
  A copy **differs** from T when its content does, or when one of the four blocks does not say of it what T does. A copy is written only while the other is whole, and in the order that keeps one startable at every moment
  ([architecture](architecture.md#the-loader-copies-and-how-they-are-written)). A layout that puts a control block inside a loader copy is refused.
- `system` is written only while `kernel_a` is closed.
- A tool that writes, restarts or loads takes a lock on the unit (`flock` on a file in `/run`) for its own run, and refuses when another has it: a lost connection
  leaves a writer running, and a second computer may be there. Services' hold is the other half: it is on the Mac, and lasts through an update's restarts.
- `env`, the unit's identity, is refused by `apply` and `zlktr-format`. `zlktr-flash env` is for putting a backup back. It takes only a block that decodes and has this unit's own address and
  serial number, or any that decodes when the one on the chip does not. Today's writer also refuses a block that changes `release`, `rev_boot`, `rev_kernel`, `rev_rootfs`, `rev_apl` or `ubifs_formatted`; that check goes:
  only the stock system read them. AGENTS.md and [nand-strategy.md](nand-strategy.md) say the environment is never written; step 6 of the lift changes them, and they hold until then.
- `bb1` and `bbt` have no name here, so no tool can write them.

Today's loader and slot packages hold the partition before and after, made on the Mac from a capture of the unit. They go. The tool
gets the plain loader or FIT, and writes it through the kernel's error correction; only the ROM's four control blocks are made and written raw.
The kernel writes a loader copy as today's package does, every bit that the error correction covers (`loader-kernel-ecc`, 2027-01-01, on the emulator; [testing](testing.md)). What differs is the last two bytes of each
written page's 2,112, which lie past the four corrected blocks (10 + 4 x 525 = 2,110 bytes): today's package has them 0, as the unit's captured stock loader does, and the kernel leaves them erased. The release carries no raw blocks for that. What says it does not matter:
the ROM reads a firmware page through the error-correction engine, which gives out the data, the metadata and a status for each block, and nothing of those two bytes; and the captured ROM, run on the emulator, starts both copies written so.
The proof on the unit is step 6 of an update, where copy 2 starts while copy 1 is as it was. If copy 2 does not start there, the unit is turned off and on: the choice of copy 2 does not outlive the power, so copy 1 and the release start, and `--back` puts copy 2 back when it was saved. An update that changes nothing but copy 2, or copy 2 and `kernel_b`, makes that restart too, before it is called done; with `--no-backup` the tool says that it is due.
A copy written the new way no longer matches a package of `xzboot boot-package` made from an earlier capture, which compares raw bytes: that package is refused, and a new one is made from a fresh capture.

## A release is a package

One uncompressed tar file, about 11 MB, which fits recovery's 32 MiB of `/tmp`:

| File | What |
|---|---|
| `release.json` | the tar's first file. Its form's version; the release's name and date; its target, the unit or the emulator, and a tool refuses the other's; for each file below its region, size and SHA-256; the commits of the projects it was made from; the loader's build, the kernel's key and the system volume's layout; the rehearsal that passed on it, and the releases and loaders that rehearsal started from |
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
part is a check from the Mac, by SSH, or read on the deck's own screen: recovery cannot see it.

`config` and `data` are kept, and are not part of it. **Back to new** is the same with both saved, then emptied by `zlktr-format`.

`zlktr-release apply` brings a unit to R from another release, a cut write, or a damaged loader copy, slot or `system`. It does not put right, and says so: volumes that are not laid out, which it refuses
(`zlktr-format layout`, then again); an identity that does not decode, which it reports and leaves (`zlktr-flash env` from the backup); and two loader copies that are both not whole, which it refuses. That last unit starts only
by the processor's USB downloader, which is why one copy is written only while the other is whole.

## The steps of an update

There is no fixed list to lose one's place in. `zlktr-release compare` works out the steps that are left from three things: what the chip holds, what the running system is, and the record of the open set of saves. The update does the first, compares again, and is **done** when none is left: the chip compares as T, and step 6 is not due.
So a cut, a second run, another release after an unfinished one and the way back are all the same thing. T is what the unit is being brought to; a region T does not name counts as the same.

The first of these that applies is the next step:

| | When | Step | A power cut in it leaves |
|---|---|---|---|
| 1 | copy 1 is not whole | copy 1, and the control blocks, made the same as copy 2 | copy 2 starts, as before |
| 2 | `kernel_a` would not start (closed, its FIT does not verify, or `system`'s update was cut), and `kernel_b`'s FIT does not verify either | `kernel_b` | nothing worse: this unit is running a served recovery |
| 3 | `kernel_a` would not start | `kernel_a` closed if it is not, `system` if it differs, `kernel_a` | recovery, by itself |
| 4 | copy 2 differs | copy 2 | copy 1, and the release |
| 5 | `kernel_b` differs | `kernel_b` | the release |
| 6 | copy 1, `system` or `kernel_a` differs, or the open set of saves holds copy 2 or `kernel_b` and does not note that T's loader and recovery have run; and the running system is not T's recovery from `kernel_b` (`zlktr.source=nand-b`), started by T's loader for copy 2 | `zlktr-restart secondary`, with nothing served. It asks for both: a loader so started tries `kernel_b` first ([boot order](architecture.md#boot-order-and-fallback)). The new loader and the new recovery have then both run on the unit | the release |
| 7 | copy 1 differs | copy 1 | copy 2, which starts the release |
| 8 | `system` or `kernel_a` differs | as 3 | recovery, by itself |

- `kernel_b` is written only while `kernel_a` starts, and `kernel_a` is closed only while `kernel_b` starts, so one slot is always there. In steps 1 to 3 the unit is put right with the loader and the recovery it has, before they are changed.
- The loaders the unit holds tell Linux their build, not their copy. With them `zlktr.source=nand-b` is what says it was copy 2 while `kernel_a` starts, as copy 1 would have started that; the build says it was T's. A loader that reads [the word a restart leaves](architecture.md#the-word-a-restart-leaves) tries `kernel_b` first from either copy, so it also says which copy it is, `zlktr.copy=1` or `2`, and step 6 then asks for `zlktr.copy=2` as well. A set of saves may hold two loaders, as the unit does today: T's is then the one for copy 2.
- A step whose content T does not have, as in a set of saves that never held that region or holds it not whole, ends the update there with nothing changed by it. A release package has every region.
- When the restart of step 6 comes up as anything else, the update ends there, before copy 1. The set of saves notes the restart before it is made, and when T's recovery comes up from `kernel_b` by T's loader the note becomes one that they have run. Both notes name the SHA-256 of the loader and of the recovery they are about, and count for no others, as the open set may serve another package next. While the first note stands nothing restarts by itself: the
  update stops and says so. A person's new go, on the Mac, on the deck or written on the stick by a computer, removes it, so an update cut after the restart is finished as any other. With `--no-backup` there is no set to note it in: `apply` only says that the restart is next. Nor is it known later whether the two have run, so without `--saves` `compare` and `apply` say of a chip that compares as T that this is not known, and call the update done only when the running system is T's recovery from `kernel_b`, started by T's loader.
- Closing `kernel_a` is new: today a cut in `system` leaves a release that cannot mount its root and restarts without end.

**Saves.** A tool has nowhere safe to keep what it is about to overwrite, as the unit's memory goes with the power. So before its first write a region's content is streamed to the Mac, or put on the stick, and read back there.

- There is one open set of saves for a unit in each place, the Mac's store and the stick. The first write or restart of an update opens it and notes the T it is for; it is closed, with a date, when the update is done. Its record, one small file, holds that T, each region saved with its SHA-256, and the restart's note. A region that is in the open set is not saved again, whichever package comes next:
  the open set is always the last whole state its place saw. Cancelling leaves it open. An update begun from a stick and ended from the Mac, or the other way, has its way back in the first place: `xs update --back --saves DIR` takes a set copied from a stick.
- A region that is not whole is saved as far as it reads, marked so, and does not stop the update; the plan says it.
- The way back is an update whose T is the set of saves: the open one, or else the last closed one. The way back saves as any update does, so a way back that was cut goes on with the T its open set notes, and does not turn round. Once a way back is done, its own set is the last closed one: a second `--back` brings the newer release in again, and the printed plan says which it is. A region whose save is not whole cannot be put back; the plan says that too, and a release package is the way then.
- After a cut, a change that something else made to a region before the second run is not noticed: it is written over. The journal says who wrote.

## An update from the Mac

One command of Services', because an update's saves and records are state; each write in it is one run of a tool. Its name here is `xs update RELEASE`, and `xs update --back`:

1. It asks what the unit holds while the unit runs what it runs: `zlktr-release compare`, sent to the unit's memory, only reads. It checks that the loader fetches
   the name the boot server serves, and that no stick with a go is in the unit, now and after each restart: with one it stops until the stick is out. It prints every step in order, every save and where it is kept, every restart, and the rehearsal the release passed.
2. It says headphones off, level down, and waits for the owner's one go, which covers the restarts too. When the rehearsal did not cover what the unit holds, as its start or as what a cut in it leaves, the update is not a rehearsed one, and it
   asks before each write and each restart instead.
3. It clears the boot server's selection (`xs select --clear`), says what was selected and leaves it cleared. It starts the recovery that is in the package, by `zlktr-load`, so the tools that write are the ones rehearsed. For `--back` it is the recovery of the release that is being left, from its package.
4. It does the steps. Each new `compare` must give what is left of the printed plan; anything else ends the update. Another session may select an image in between, so a restart is believed only by what the unit then says it runs.
5. In step 3 or 8, between `system` and `kernel_a`, it starts the release once by `zlktr-load` on the new volume and makes its checks, then restarts, which comes to recovery as `kernel_a` is closed. A release that fails them is never put in the slot.
6. A restart with nothing served, and the checks of the known state. Its last lines name the command that selects the old image again.

It stops at the first thing that is not as expected and says what the unit holds. Services' hold is one, around the whole run.
When the recovery put back is from before these tools, the command sends them to the unit's memory. A stick cannot: the first release with them is the oldest it can go back to.

`cutover.md`'s whole-chip snapshots before and after go: what is written is saved, what is not is read before and after. `zlktr-backup ubi` remains for a person who wants `config` and `data` kept too.

## An update from a stick, with no Mac

The stick is exFAT, as the deck's own are, with room for the saves (24 MB is enough). The folder `zlktr/` is one a person sees and fills on a computer:

| In it | What |
|---|---|
| `*.tar` | packages, by any name. The deck lists them, the newest `release.json` first, and the person picks one: none is picked for them. It reads eight at most, and says when there are more |
| `go.json` | the go: the package's file name and its SHA-256. At most one. Written last, once, under its own name, flushed and read back: a rename on exFAT can leave two names for one file. One that does not read whole, or whose hash is not the package's, is no go |
| `result.json` | how the last run ended: the package's name and SHA-256; done, refused or stopped; the region and the reason. The deck shows it, as nothing on the unit holds a release's name |
| `saves/` | the sets of saves, each unit's in a folder named by the first 16 hexadecimal digits of the SHA-256 of its Ethernet address's six bytes |

The same steps, by `zlktr-release apply`:

1. On the running deck, with both decks stopped, the system settings list the releases on the stick. For the one picked the deck runs `zlktr-release compare`, which reads only, and shows the release's name, the regions that
   differ, where the saves go, and whether the rehearsal started from what the unit holds. The person takes the network cable out, puts headphones off and the level down, and presses to go. That is the one go.
2. The deck writes the go to the stick and starts the recovery that is in the package, by `zlktr-load`. So it does not depend on what `kernel_b` holds.
3. A program of zlktr-tools in recovery's plan, the runner, looks for a go when recovery came from `kernel_b` or was started with the word `zlktr.go`: a served recovery, and one that Services started, leave a stick alone. With a go whose hash is the
   package's, it reads the package into memory and runs `apply`, with the saves on the stick. It puts the current progress line in a file in `/run`, replaced whole, and waits for no reader; a program of ZLKTR-XZ's paints it, woken by the file's change; `apply` runs the same when that one does not. The runner never ends, with no go or after a refusal or a stop, as the supervisor would start it again; it does not try again until the unit is started again.
4. After step 6's restart, or after a cut that leaves recovery, the same go is found and the work goes on. A running deck that finds a go compares again with the saves on the stick, whoever wrote it: with
   steps left it offers to go on or to cancel, which removes the go, and with the update done it removes the go and says the release is in. When the first note stands, step 6's restart was asked for and T's recovery was not seen to come up: the deck says that first, and that the release before is the way back.
5. The go is removed only by that cancel, or when the update is done; the unit then restarts. When `apply` refuses or stops, the go stays, and the screen asks for the unit to be turned off and on. A person with
   a computer can also take the stick and change or remove the go there.

Without a go, a stick in recovery does nothing. A unit whose deck does not start, but which comes up in recovery, takes a go that a computer has put on the stick. The release is not tried before it goes into the slot, as it is
from the Mac. So a stick does not help a unit whose release starts and then fails before its settings can be reached, as nothing counts failed starts; that one needs the Mac. The way back is an older release on
a stick, or the saves put back from the Mac.

## What moves, and the order

Each step starts with a test that fails: the new tool against the chip today's writer leaves, and against each cut and each refused write. Today's code is removed in the
step that replaces it, so there are never two writers in use.
The list of what a writer must refuse is Services' own tests of today's writers (its branch topic/writer-tests for the slot and loader writers; the volume and
environment writers' follow): each check there has a case for the Zig tool before the Python goes.

| # | Lifted | From | Its first test |
|---|---|---|---|
| 1 | the lock, and the libraries' chip: geometry, a block erased, programmed and read back, `mtd-block-write` and `recovery-reboot` | ZLKTR-XZ `src/recovery/`, `src/os/mtd.zig` | `loader-kernel-ecc` and the package (done); then the recovery start of ZLKTR-XZ, with the programs taken from zlktr-tools |
| 2 | `zlktr-state`, `zlktr-backup` | Services' captures | they say of a prepared chip what it was prepared with; a bad block, and a page past mending, each said |
| 3 | `zlktr-flash kernel_a`, `kernel_b`; the FIT packaging comes here | `delivery/slot.py`, `image/package.py`, and `xzboot slot-package` here | `kernel-install`: the same chip as today's package leaves, but for each page's last two bytes; then `kernel-cut`, `kernel-refused`, and a closed slot |
| 4 | `zlktr-flash loader-1`, `loader-2` | `delivery/bootloader.py`, `image/bootloader.py`, and `xzboot boot-package` here | a loader's own length and hash at its end, in the build here; the same for both copies; the model's every interrupted state over the blocks `--plan` prints; then the cut, refused and lost-connection cases |
| 5 | `zlktr-flash system`, `zlktr-format`, `zlktr-mount`, `zlktr-dismount` | `delivery/flashroot.py` | `config` and `data` the same before and after; a power cut in the volume's update (today's case stops the write, not the power) |
| 6 | `zlktr-flash env` | `delivery/bootenv.py` | another unit's block refused; a cut write put right from the backup |
| 7 | the package, `zlktr-release`, and `xs update` | new; the steps above | the steps as a model: from every state the chip can be in, the control blocks at each point of copy 1's write and the restart's two notes among them, each cut leaves a unit that starts if it did before, and the steps end at T, with step 6 made once: also for an update, and a way back, of only copy 2 or `kernel_b`, cut before that restart and after it, and for a copy 2 that does not start; then `rollout` runs `xs update` and `xs update --back` in place of its own sequence, with a cut in each step, followed by the same package, by another and by `--back`; once the new `system` and `kernel_a` under the old loader and recovery, which step 3 can leave for a while |
| 8 | `zlktr-load`; `xs load NAME` is then the catalog's file sent to it. It is needed by 7's command and may come before it | `delivery/kexec.py` | an image started from recovery and from a release, with the unit's address; a damaged FIT refused |
| 9 | the stick: recovery's USB host, storage and exFAT (ZLKTR-Linux, can start at once); the go at recovery's start and the progress on its screen; the release in the deck's system settings (ZLKTR-XZ) | new | on the emulator with its stick: an update from the go to the new release with no network; the stick pulled, full, and with a damaged package; a cut in each step |
| 10 | recovery with the tools goes to `kernel_b` with the next release; what of `mtd-utils` is no longer used leaves the image | | the whole suite; then the unit, on the owner's one go |

The unit is not written before step 10 unless the owner asks for it; if it is, by whichever writer its region has at that moment.

`xs deck`, which puts a deck program in the running utility image's memory, is no writer: it stays on the same connection, and takes the unit's lock.

What stays here: the loader and its build, the rehearsal, the ROM's model, the codec the rehearsal reads chips with. `xzboot boot-package` and `slot-package` go with steps 3
and 4, with the rule that a restore package is checked by hand ([writing the unit](cutover.md)), which `--expect` and the saves replace.

## Decided

| Question | The owner's answer, 2027-01-01 |
|---|---|
| How zlktr-tools is published | a session does it: Ops makes the remote, pushes its commits as they are and adds the submodule |
| May an update write both loader copies | yes, copy 2 first |
| A release from a USB stick, with no Mac | yes, now |
| Signing releases | not now. Until then a stick with a go is trusted as the Mac is |
