# The unit's tools, and a release as a package

**The adopted design** (the owner, 2027-01-01). Of its code, steps 1 and 2 of [the lift](#what-moves-and-the-order) are there, and of step 8 `zlktr-load` but for `--release`. Until the tools are, the unit is written as [writing the unit](cutover.md) says,
on the owner's one go for a printed, rehearsed plan ([AGENTS.md](../AGENTS.md)). That rule is for sessions; on the unit the go is the press of the person at it, in the maintenance menu ([from a stick](#an-update-from-a-stick-with-no-mac)). The design follows the owner's answers of that day:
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
| ZLKTR-XZ | the deck and the supervisor; the recovery, utility and system images. Its recovery image takes the tools from zlktr-tools at a pinned commit, as it takes Core, and has the **maintenance program**: the menu, the order of an operation and the screen in one process, which starts the tools and writes no flash itself. The go is given there. Its deck only says that a stick has releases or that an update is waiting, and starts recovery |
| ZLKTR-Linux | the kernel, its recovery variant and the board's tree. Recovery gets what the release kernel has for a stick: the two sockets' USB host, USB storage and exFAT, and no other file system |

What is in zlktr-tools already, the offline packing of the jogs' resources and its inspector, stays as it is. Writing a
jog's firmware is not part of this.

## The tools

Each is one static program of its own for the unit, with its decisions in a library that reads a file in place of the chip, so they are
tested on the Mac. A tool is told everything by its arguments and its input. It prints one JSON object, and ends with 0 done,
1 refused with nothing changed by this run, 2 stopped with something changed. On standard error it says how far it is, one JSON object a line: each region's start and end, and blocks done
of blocks at most four times a second. Each line says the whole picture, so that a reader that starts in the middle needs no other: what is being brought in, the step and how many, the region, and whether it reads, saves, writes, restarts, is done, refused or stopped, the last
three with a reason of at most 56 characters (ASCII and Latin-1). The result is the last line there too. A line nobody reads is dropped, and a closed pipe or a lost terminal (SIGHUP) ends nothing: progress never holds up a write.

A tool that holds the unit's lock also keeps its current line in `/run/zlktr-tools.progress`, a new file renamed over the old. Each line names its run, by process number and start time. The last line, the result, is written before the lock goes,
so a free lock with no result means that the tool died. The line is renewed at least every 5 s, from the loop that does the work and never from a timer, so a tool that hangs is seen by its line.
Whoever asks such a tool to stop signals it through a pidfd opened for that process number, once the start time is found to be the line's. No option asks for it, so a screen shows an update whoever started it. The tools that only read take no lock and leave the file alone, and `mtd-block-write` does not keep it.

REGION is one of `loader-1`, `loader-2`, `kernel_a`, `kernel_b`, `system`, `config`, `data`, `env`, and `ubi`, the whole partition with its
three volumes. A tool finds each by the partition names and sizes of the running kernel, and refuses a chip that is not laid out so. Content is taken without its erased tail: the `system` volume is
64 MiB and its image about 4.

| Tool | Arguments | Does |
|---|---|---|
| `zlktr-state` | `[REGION...]` | reads only: what each region holds, by the SHA-256 of its content and the name it gives itself (a loader's build, a FIT's image, a volume's image), its corrected and unreadable pages, and whether the volumes are laid out. With no REGION named it is all but `ubi`. A page that cannot be read, or that reads differently twice, goes into the hash as one fixed mark. A volume whose update was cut, which the kernel does not let be read, has a mark of its own as its hash: a half-written region has a hash too. A slot and `env` are taken as their good blocks one after the other, as the loader reads them, and a loader copy straight on, as the ROM does. Of the partition it says whether the kernel would attach it, and how many blocks hold something and do not say whose it is: while there is one, no volume is called whole. It is run before the first attach, as attaching may erase such a block |
| `zlktr-backup` | `REGION` | the region to standard output, read twice; its SHA-256 in the last line on standard error. A region with pages that cannot be read, or read differently twice, comes as far as it reads and is marked not whole; a volume whose update was cut gives nothing but that mark. `ubi` comes by its good blocks, the bad ones named, with the SHA-256 of each block |
| `zlktr-flash` | `REGION --expect SHA256 [--plan]`, the new content on standard input; or `kernel_a --close --expect SHA256` | writes one region. `--expect` is what `zlktr-state` said of it just before: anything else is refused. `--plan` prints the blocks in order and writes nothing. `--close` erases only the slot's first block, so that the loader passes the slot over and starts recovery |
| `zlktr-format` | `config`, `data` or `layout`, `--expect SHA256` | empties one volume, or lays the whole partition out with its three volumes, the blocks' erase counts kept. `layout` refuses a partition that has the three volumes, unless `--again` is said |
| `zlktr-mount`, `zlktr-dismount` | `config`, `data`, `system`, `usb1` or `usb2`, and a directory | a volume, or the stick in that socket (exFAT), mounted (read-only unless `--write`), and let go, its data written out first |
| `zlktr-drive-state`, `zlktr-drive-format` | [zlktr-drive-state](https://github.com/AnimeCatGirlIndustries/ZLKTR-Tools/blob/main/docs/zlktr-drive-state.md), [zlktr-drive-format](https://github.com/AnimeCatGirlIndustries/ZLKTR-Tools/blob/main/docs/zlktr-drive-format.md) | planned: which drive is in a socket, and that drive made an empty exFAT one, in recovery alone. They are for a USB drive and write nothing of the flash. The format takes the unit's lock as every writer does; the other takes none. A drive that holds a go or a set of saves is refused unless that was asked for |
| `zlktr-release` | `check`, `compare [--saves DIR]`, `apply --saves DIR` or `--no-backup`, the package as a file or on standard input | a whole release, over the same libraries. `compare` prints what differs and the steps that are left, in order, or that the update is done. Of DIR it reads only the open set's record ([saves](#the-steps-of-an-update)); from the Mac the command sends that file |
| `zlktr-restart` | `normal` or `secondary`, and `maintenance` or `update` | today's `recovery-reboot`, with [the word for the next start](#the-word-for-the-next-start) |
| `zlktr-load` | a FIT on standard input, `--release FILE` for the recovery in a package, or `--slot a` or `b`, with `--start`; or `--unload` | puts that kernel in memory for kexec, with the unit's own address in its tree; writes nothing. The start is the supervisor's own orderly stop, which finds a loaded kernel and starts it: `--start` lets the unit's lock go and asks for it; the deck and the maintenance program ask themselves. `--release`, which is planned, adds `zlktr.start=update` to the command line; the Mac sends the FIT, and no word. `--slot` reads that slot through the error correction and checks the FIT as the loader does. A kernel that is already loaded refuses the load. `--unload` takes a loaded kernel out again, as whoever loaded it does when the restart is not reached: a later restart would else start it. This one and `zlktr-release` are to be in the utility and system images too; there `zlktr-release` only checks and compares |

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
- The ROM's four control blocks belong to both copies, and while copy 1 is written they send the ROM to copy 2. So copy 2 is **whole** when its content is good, and copy 1 when its content is good, at least one control block that decodes names it, and none names copy 2 in its place. A block `zlktr-state` gives as null is not known to be passed over: the ROM does not look at a block's sum, and the tool does.
  A copy **differs** from T when its content does, or when one of the four blocks does not say of it what T does. A copy is written only while the other is whole, and in the order that keeps one startable at every moment
  ([architecture](architecture.md#the-loader-copies-and-how-they-are-written)). A layout that puts a control block inside a loader copy is refused.
- `system` is written, `ubi` put back and the volumes laid out only while `kernel_a` is closed.
- A tool that writes, restarts or loads takes a lock on the unit (`flock` on `/run/zlktr-tools.lock`) for its own run, and refuses when another has it: a lost connection
  leaves a writer running, and a second computer may be there. Services' hold is the other half: it is on the Mac, and lasts through an update's restarts.
  A program that only wants to know whether a tool runs reads the lock's line in `/proc/locks` and does not try the lock, which would refuse a writer for that moment. Only the supervisor takes it, at a stop, so that no writer starts before the power goes.
- A tool asked to stop (SIGTERM) ends with 2, stopped, where what it writes is sound: after the erase block in hand in a loader copy, the four control blocks and the two slots; between two writes of the volume's update in `system`, and between two blocks of `layout` and of `ubi`,
  which are sound because `kernel_a` is closed by then. `env` is one short write and is finished. A stop before step 6's restart writes no note and makes no restart.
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
- The loaders the unit holds tell Linux their build, not their copy. With them `zlktr.source=nand-b` is what says it was copy 2 while `kernel_a` starts, as copy 1 would have started that; the build says it was T's. A loader that reads [the word for the next start](#the-word-for-the-next-start) tries `kernel_b` first from either copy, so it also says which copy it is, `zlktr.copy=1` or `2`, and step 6 then asks for copy 2 as well. Step 6's restart carries the word only when T's loader says its copy. A set of saves may hold two loaders, as the unit does today: T's is then the one for copy 2.
- A step whose content T does not have, as in a set of saves that never held that region or holds it not whole, ends the update there with nothing changed by it. A release package has every region.
- When the restart of step 6 comes up as anything else, the update ends there, before copy 1. The set of saves notes the restart before it is made, and when T's recovery comes up from `kernel_b` by T's loader the note becomes one that they have run. Both notes name the SHA-256 of the loader and of the recovery they are about, and count for no others, as the open set may serve another package next. While the first note stands nothing restarts by itself: the
  update stops and says so. A person's new go, on the Mac, in the maintenance menu or written on the stick by a computer, removes it, so an update cut after the restart is finished as any other. With `--no-backup` there is no set to note it in: `apply` only says that the restart is next. Nor is it known later whether the two have run, so without `--saves` `compare` and `apply` say of a chip that compares as T that this is not known, and call the update done only when the running system is T's recovery from `kernel_b`, started by T's loader.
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
| `*.tar` | packages, by any name. The maintenance menu lists them, the newest `release.json` first, and the person picks one: none is picked for them. It reads eight at most, and says when there are more |
| `go.json` | the go: the package's file name and its SHA-256. At most one. Written last, once, under its own name, flushed and read back: a rename on exFAT can leave two names for one file. One that does not read whole, or whose hash is not the package's, is no go |
| `result.json` | how the last run ended: the package's name and SHA-256; done, refused or stopped; the region and the reason. The maintenance menu shows it, as nothing on the unit holds a release's name |
| `saves/` | the sets of saves, each unit's in a folder named by the first 16 hexadecimal digits of the SHA-256 of its Ethernet address's six bytes |

The same steps, by `zlktr-release apply`:

1. The deck looks at a stick once, when it is mounted, and reads no package. Its row says that the stick has releases, or that an update is waiting. With both decks stopped, a press and its box load a recovery by `zlktr-load` and stop: the recovery in the go's own package when a go waits,
   as a cut may have left `kernel_b` half written, and `kernel_b`'s when none does. When `kernel_b` does not verify and no go waits, the recovery of a package on the stick is offered.
2. In recovery the maintenance menu lists the releases. For the one picked it runs `zlktr-release compare`, which reads only, and shows the release's name, the regions that
   differ, where the saves go, and whether the rehearsal started from what the unit holds. The person takes the network cable out, puts headphones off and the level down, and presses to go. That is the one go, and it is given nowhere else on the unit.
3. The program writes the go to the stick and starts the recovery that is in the package, by `zlktr-load --release`. So the tools that write are the package's, whatever `kernel_b` holds.
4. The maintenance program of that recovery looks for a go when it was started with `zlktr.start=update`, or came from `kernel_b` with no word, as after a power cut. Started with `zlktr.start=maintenance` it shows the menu and leaves a go alone, as a served recovery does and one that Services started.
   With a go whose hash is the package's, it reads the package into memory and runs `apply`, with the saves on the stick, and shows its progress. It does not run it again in the same start after a refusal or a stop.
5. After step 6's restart, or after a cut that leaves recovery, the same go is found and the work goes on. After a cut that leaves the release, the deck's row says that an update is waiting, and the press goes on with it. The menu compares again with the saves on the stick, whoever wrote the go: with
   steps left it offers to go on or to cancel, which removes the go, and with the update done it removes the go and says the release is in. When the first note stands, step 6's restart was asked for and T's recovery was not seen to come up: the menu says that first, and that the release before is the way back.
6. The go is removed only by that cancel, or when the update is done; the unit then restarts. When `apply` refuses or stops, the go stays, and the screen asks for the unit to be turned off and on. A person with
   a computer can also take the stick and change or remove the go there.

**The screen comes before the tool, and no update depends on it.** With a go to carry out the program tries the display once and shows one picture, that the unit is being updated and must stay on. It then starts the tool, whatever became of the display, at most 3 s after the attempt began.
The tool is a process of its own, and goes on when the program ends. A program started again while a tool runs starts none, and repeats no tool that refused or stopped in this start. How the program does this is [its spec](https://github.com/AnimeCatGirlIndustries/ZLKTR-XZ/blob/main/docs/components/maintenance/spec/README.md).

Without a go, a stick in recovery does nothing. A unit whose deck does not start, but which comes up in recovery, has the menu there, and takes a go that a computer has put on the stick. The release is not tried before it goes into the slot, as it is
from the Mac. So a stick does not help a unit whose release starts and then fails before its settings can be reached, until the word `failed` is in the loader and the release; that one needs the Mac until then. The way back is an older release on
a stick, or the saves put back from the Mac.

## The word for the next start

A restart can leave one word for the loader, kept in the processor across a warm restart and gone with the power: `maintenance`, start recovery; `update`, start recovery and go on with the update with no input, or `failed`, start recovery because the deck program would not stay up. `zlktr-restart` sets the first two together with the loader's copy, so that a restart without a word leaves none from before; `failed` is asked by the unit's supervisor alone.
The loader reads and clears it before anything can hang, so a watchdog's reset does not repeat it. It shows the picture for recovery in place of the one for a start of the release, tries `kernel_b` before `kernel_a`, and gives Linux the word as `zlktr.start=maintenance`, `update` or `failed`.
The word is one number in bits 4:2 of the register `SRC_GPR10`: 0 none, as after a power-on, 1 `normal`, 2 `maintenance`, 3 `update`, 4 `failed`; any other is none. The loader clears those bits and bit 30, which chooses copy 2, and keeps bits 0 and 1, which are the kernel's. All of them come into the loader in one build, with `zlktr.copy=`, so a loader that says its copy knows every word.

It is a hint and no state. It carries no go and never writes by itself: with no go whose hash is the package's, `update` does nothing. Losing it loses nothing, as the next step is worked out from the chip, the go and the saves. It stands beside step 6's note and never replaces it: the note outlives a power cut,
and names the loader and the recovery it is about. The loaders the unit holds know no word, so the first update that brings it in goes on by the go alone.

## What moves, and the order

Each step starts with a test that fails: the new tool against the chip today's writer leaves, and against each cut and each refused write. Today's code is removed in the
step that replaces it, so there are never two writers in use.
The list of what a writer must refuse is Services' own tests of today's writers (its branch topic/writer-tests for the slot and loader writers; the volume and
environment writers' follow): each check there has a case for the Zig tool before the Python goes.

| # | Lifted | From | Its first test |
|---|---|---|---|
| 1 | the lock, and the libraries' chip: geometry, a block erased, programmed and read back, `mtd-block-write` and `recovery-reboot` | ZLKTR-XZ, which takes both programs from zlktr-tools | done: `loader-kernel-ecc`, and the recovery start of ZLKTR-XZ |
| 2 | `zlktr-state`, `zlktr-backup` | Services' captures | done: `flash-state`, they say of a prepared chip what it was prepared with; a page mended, a page past mending, bad blocks, damaged headers, changed control blocks, a partition the kernel refuses and a cut volume, each said |
| 3 | `zlktr-flash kernel_a`, `kernel_b`; the FIT packaging comes here | `delivery/slot.py`, `image/package.py`, and `xzboot slot-package` here | `kernel-install`: the same chip as today's package leaves, but for each page's last two bytes; then `kernel-cut`, `kernel-refused`, and a closed slot |
| 4 | `zlktr-flash loader-1`, `loader-2` | `delivery/bootloader.py`, `image/bootloader.py`, and `xzboot boot-package` here | a loader's own length and hash at its end, in the build here; the same for both copies; the model's every interrupted state over the blocks `--plan` prints; then the cut, refused and lost-connection cases |
| 5 | `zlktr-flash system`, `zlktr-format`, `zlktr-mount`, `zlktr-dismount` | `delivery/flashroot.py` | `config` and `data` the same before and after; a power cut in the volume's update (today's case stops the write, not the power) |
| 6 | `zlktr-flash env` | `delivery/bootenv.py` | another unit's block refused; a cut write put right from the backup |
| 7 | the package, `zlktr-release`, and `xs update` | new; the steps above | the steps as a model: from every state the chip can be in, the control blocks at each point of copy 1's write and the restart's two notes among them, each cut leaves a unit that starts if it did before, and the steps end at T, with step 6 made once: also for an update, and a way back, of only copy 2 or `kernel_b`, cut before that restart and after it, and for a copy 2 that does not start; then `rollout` runs `xs update` and `xs update --back` in place of its own sequence, with a cut in each step, followed by the same package, by another and by `--back`; once the new `system` and `kernel_a` under the old loader and recovery, which step 3 can leave for a while |
| 8 | `zlktr-load`; `xs load NAME` is then the catalog's file sent to it. It is there from standard input and from each slot, as the maintenance menu needs it before 3; `--release`, its place in the utility and system images and `xs load` are left | `delivery/kexec.py` | an image started from recovery and from a release, with the unit's address, from standard input, a package and each slot; a damaged FIT refused, and a second load: `slot-load` starts both slots from recovery and loads from standard input; the package, a start from a running release and a start of an image from standard input are left |
| 9 | the stick: recovery's USB host, storage and exFAT (ZLKTR-Linux, can start at once); the maintenance program, with the go at recovery's start and the progress on its screen; the deck's row (ZLKTR-XZ) | new | on the emulator with its stick: an update from the go to the new release with no network; the stick pulled, full, and with a damaged package; a cut in each step; the tool run to its result with no display card, and with the end of a frame held back |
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
| Where the go is given on the unit | only in the maintenance menu, in recovery. The pop at an output when one kernel starts another is not accepted: the kernel's stop has to be quiet |
| The program in recovery | one: the menu, the order and the screen, with every write a tool it starts; the display tried once before the tool |
| What the maintenance menu formats | the NAND's volumes and a USB drive. The drive has a yes of its own, that names it. It may also be initialised there, which puts our folder and library on it: that contract is ZLKTR-Core's |
| An update of several starts | a word kept in memory between two starts: the loader shows the picture that goes with it and passes it to the kernel, so that the update goes on with no input and as little state as possible |
| Signing releases | not now. Until then a stick with a go is trusted as the Mac is |
