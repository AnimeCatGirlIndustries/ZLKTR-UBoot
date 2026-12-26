# Loader copy 1 from the running release

A unit whose installed loader cannot reach recovery by itself (it finds no boot server, and its
release cannot name a restart of the second copy) takes a new loader copy 1 from its running
release. This is that write, its admission and what was shown of it.

Built (zlktr-services 1e0629b) and rehearsed on build 0c45dcf8; the results are under
[Rehearsed](#rehearsed) and [On the unit](#on-the-unit).

Read from the unit, 2026-12-22, read-only, the release from kernel_a running:

| Asked | Found |
|---|---|
| The boot partition | an MTD named `boot`, writable, no bad block; not attached to UBI |
| Naming a restart of the second copy | impossible: no reboot-mode class (the recovery trees alone have it) |
| The tools | BusyBox has `nanddump`, `sha256sum`, `pidof`, `nohup`. `/sbin/mtd-block-write` and `/sbin/recovery-reboot` are absent |
| `/tmp` | tmpfs, 31 MB free, not `noexec` |
| Mounted | the UBI system volume read-only as root; config and data read-write; RAM |
| Running | the supervisor as process 1, and under it one deck program. The image is a development one: its supervisor knows `/run/deck.hold`, and while that file exists it does not start the program and still kicks the watchdog |

Nothing else is ever written from a release: copy 2, the kernel slots and the system volume are
recovery's to write.

Before the write, the boot server is shown to answer the unit. The restart after the write
enters the new loader, which must fetch recovery; with no server answering it would find none
and start the release again with nothing gained. So the recovery image is selected (`xs
select`), and the unit's release reads the image's first block across the LAN (it has no TFTP
client: a read request sent with its `nc`); the 512 bytes read must be the selected image's
first 512, and the server's journal must show that read for that image's hash. Without this
the write is not made. The boot server is started from a terminal outside the login
multiplexer: started inside it, macOS refused its sends to the LAN ("No route to host",
measured 2026-12-23).

Why copy 1 and not copy 2. The release cannot name a restart of the second copy, and a
plain restart starts copy 1. A new copy 2 could not be started from here.

The write is the one recovery makes, unchanged (zlktr-services, `delivery/bootloader.py`):
the same nand-boot package for copy 1, its steps in its order, the position check and the
raw read-back at each step, the other copy read through ECC before the first redirect, this
copy read through ECC before the FCBs return, the environment and both kernel slots read
before and after, the same resume from the same package.

What differs is one admission, "from the release", beside the recovery one. Which applies
is decided by what the unit runs, not by an option, and it relaxes nothing it does not name:

| # | The admission requires | Refused otherwise |
|---|---|---|
| 1 | the release image, by its command line, on the package's target | any image that is neither that nor recovery |
| 2 | a package for copy 1 | a package for copy 2: it could not be started |
| 3 | the bounded block writer staged to `/tmp` from the recovery build in the store, its hash the package's `tools_sha256` writer, run from there; `/tmp` with room and not `noexec` | a writer whose hash differs; never the general `nandwrite` |
| 4 | the boot partition not attached to UBI; everything mounted from a device is on the `ubi` partition; no storage plugged in | boot attached to UBI; a stick mounted |
| 5 | no deck program running: the supervisor holds it (`/run/deck.hold` present, no `deck` process), so nothing is loaded and nothing reads the chip for sound; no library share mounted | a deck program running, the image's own or a delivered one; a share mounted |
| 6 | the boot partition exactly as the package's capture has it. The capture (`xs bootloader capture`, read from the running release before the write) reads it whole twice and is kept on the development host; the writer compares the partition with the package before the first erase | a capture whose two reads differ; a partition that is at none of the package's steps |

There is no named restart, so nothing is armed. The restart afterwards is an ordinary one,
on the owner's word.

The deck is held stopped for the write. The hold file is written, the program is asked to
stop, and the supervisor does not start it again while the file exists; it goes on kicking
the watchdog every 2 s (the driver's period is 60 s). The supervisor is a separate process
from the writer, so the kicks do not depend on how long a step takes; a single step is
bounded at 120 s by its caller and the rehearsal records the longest. The restart after the
write starts the deck again: `/run` is RAM.

Rows 4 and 5 are checked at admission and again immediately before the first erase, with
the other per-step checks.

What runs where. The development host drives the write over SSH, one command for each
step. On the unit, each step is one run of the bounded writer on one staged erase block:
erase, program, exit. All blocks are staged and checked on the unit before the first erase,
so no step needs the host for its bytes. Where the write has got to is not kept in a file:
it is read from the chip, by comparing the boot partition with the package's steps.

| Lost | Then |
|---|---|
| The connection, or the host process, between steps | nothing runs on the unit; the partition is at a step boundary |
| The connection, or the host process, inside a step | the writer on the unit is not tied to the connection and finishes its block, then exits; the partition is at a step boundary. If it is killed with the connection, the block is partial and is the next step's |
| Afterwards | the host, started again with the same package, first waits until no writer runs on the unit and refuses if one still does after 120 s; it never starts a second. Then it finds the position from the chip and writes the remaining steps. A partition that is at none of the package's steps, or differs outside the next step's block, is refused |

What a power cut can leave. The package's order is: each of the four FCB blocks pointed at
copy 2, the first block last; copy 1 block by block; each FCB pointed back at copy 1, the
first block last. The DBBT blocks are not written. The ROM uses the first FCB that
validates, in page order, and an FCB torn by a cut fails its checksum, so at every moment
three of four FCBs are whole and each whole one names a complete copy: the old copy 1
before the redirect is complete, the old copy 2 while copy 1 is written, the new copy 1
once the first FCB returns. `loader-a-states` builds every state a cut can leave in this
write, the cuts inside each FCB block's erase and each of its pages included (442 states), names what the ROM starts in each, and boots one of each kind from ROM
reset. That check is of the bytes on the chip and does not depend on which system wrote
them. The worst case is not a cut. It is both copies unreadable, which needs a second fault
during the window in which the unit depends on copy 2: copy 2 is read whole through ECC
immediately before the first redirect, and is not written at any step.

If both copies were unreadable there is no way back in from the network. What is left is
the ROM's USB download and the serial console. Neither has been exercised on this unit: the
console's UART is not wired, and whether the ROM's download can be reached physically has
not been established. That is the risk this one write carries, and it is the same risk the
write of copy 1 carries from recovery.

The rehearsal, on the emulator from a whole-chip snapshot holding what the unit held then
(97c90f7b-ab in both copies, the release and recovery of kernel b895ea0c in the slots, the
installed system volume):

1. The release boots from flash. Copy 1 is written from it by the recovery build's writer:
   that writer on that kernel and its MTD driver is the pairing the unit ran.
2. A plain restart. The console says the new build; recovery is fetched from the boot host.
3. Copy 2 and the rest from recovery, then every region restored byte for byte.
4. The writer cut by a power loss, started from the release, once inside copy 1 and once
   inside an FCB block: each must leave a unit that starts, and the write must resume.
5. The connection killed inside a step of copy 1, then the same package again: the writer
   on the unit is waited for, no second one starts, and the write resumes and completes.
   Rehearsed from the release until 2026-12-26 (`release-write-lost`); since then from
   recovery (`loader-install-lost`), see [What a change reruns](#what-a-change-reruns).
6. The refusals: rows 2, 3 and 5 and a named restart on the emulator; rows 1, 4 and 6 by the services project's host tests.

What the rehearsal does not show. The emulator's chip is a file of raw pages behind a model
of the controller and of the BCH block. It computes and checks the same parity, so layout,
order, parity and every byte written are proven. It has no worn cells: no bit errors that
were not injected, so the real margin of the ECC on this chip is not shown; no block goes
bad during a write; and an erase or a program takes no real time, so the length of a step
on the unit, and what the deck's reads would have waited, are not shown. The release
kernel's driver has read this chip at every boot and has written the UBI volumes; it
wrote the boot partition on the unit for the first time on 2026-12-24 (the release of kernel
b895ea0c). Each block's raw read-back and the copy's read through ECC after the write are
what cover that on the unit itself, for that kernel then and for any later release's.

## What a change reruns

A change to the writer (zlktr-services `delivery/bootloader.py`, `nand_io.py`, `remote.py`,
or the block writer in the recovery root) reruns these, and nothing longer:

| Check | Shows | Measured |
|---|---|---|
| the services project's host tests | the plan, the position, every refusal | seconds |
| `loader-install` | the whole write of a copy from recovery, the restart into it, the restore | not measured by itself on the host's clock |
| `loader-faults` | one power cut resumed and one refused write | 6 min 3 s with its `loader-install` (2026-12-25) |
| `loader-install-lost` | the connection lost inside a step, from recovery: the writer waited for, the same package finishing, the new loader started, the whole chip then the start with the package's boot partition | 226 s, of which 56 s waiting for a place |
| `release-write-refused` | each refusal of the release admission, nothing written | 143 s |
| `release-write-admitted` | the release admits the write: the deck held, the capture, the package, the recovery writer staged to `/tmp` and run on the installed kernel, the first step erased, programmed and read back; the chip then the start with that one block changed; the plan finds the write at step 1 | 488 s, of which 276 s waiting for the timed start; the machine lived 204 s |

Each time is one whole command on the host's clock, one machine at a time, the three last on
2026-12-26 with the start chip taken from the build store. A timed start waits for both of
the emulator's places and a quiet host before its machine starts, and that wait is inside
the figure: without it `release-write-admitted` is about 3 min 30 s.

On the emulator's counted clock (`--counted`: the machine's time counted in instructions)
no case starts yet. It was tried on 2026-12-26 from a trial branch; those runs are not in
`reference/validation.json`. They read, for one machine alone, 276 s for `loader-install`
and 1,684 s for `release-write` end to end, in which the capture from the release took
193 s and a plan 70 s of the host's clock. `release-write-admitted` has not run on it. From
those readings it is expected under ten minutes there; if it is not, leaving out the plan
after the first step takes about 70 s off, and the chip comparison still shows the step.

These run only in the full recovery suite, before a flash: `release-write` end to end
(14 min 39 s on the host's clock, 2026-12-25), `release-write-cut-firmware`,
`release-write-cut-fcb` and `rollout`. They are what shows the eleven remaining steps written
from the release, the restart into the new loader with the deck held past the watchdog's
period, and a write resumed from the release after a power loss.

What the lost connection no longer shows since it left the release image. The host's code
is one for both admissions: the wait for a writer (`nand_io.writer_done`), the position read
from the chip, the remaining steps. What differs is the image the block writer runs on, and
no case now shows on the release image that the writer staged to `/tmp` outlives its
connection under that image's supervisor, BusyBox and SSH server, nor that the plan waits
for it there. On the unit, the write of 2026-12-24 lost no connection, so the unit has not
shown it either. The resume from the release is still shown by the two cut cases, in the
suite before a flash.

## Rehearsed

On the emulator (v20261222-1), loader build 0c45dcf8, kernel 5673a1b1, recovery root
185ec1d3, from a chip holding what the unit held then: 97c90f7b-ab in both copies, the release
and recovery of kernel b895ea0c in the slots, system volume 0f3f9661. All five cases passed
(2026-12-23):

| Case | Shown |
|---|---|
| `release-write` | copy 1 written from the release by the recovery build's writer staged to `/tmp`, 12 blocks, 278 s on the host; the deck held stopped throughout with no reset; an ordinary restart entered the new loader as the first copy, it said its build and fetched recovery; copy 2 from recovery and a restart naming it ran the new loader; both copies restored; everything outside `ubi` byte for byte the start; a cold boot starts the installed loader and release again |
| `release-write-refused` | on the running machine, with nothing written: the deck not held (row 5), a package for copy 2 (row 2), a writer whose hash differs and no writer (row 3), a named restart. Rows 1, 4 and 6 are refused in the services project's host tests, not on the emulator |
| `release-write-lost` | the host's writer and its connection killed inside copy 1's second step, the block writer on the machine held in that step, before its erase, waiting for its staged block: the next plan waited for it, the writer then wrote its block, and the same package completed the write |
| `release-write-cut-firmware` | power lost inside a block of copy 1: the unit started; the same package completed the write |
| `release-write-cut-fcb` | power lost inside an FCB block during the first redirect (a cut while an FCB returns to copy 1 is not rehearsed from a release; `loader-a-states` builds and boots those states): the installed loader started the release again; the same package completed the write from its first step |

Also on this build, in the emulator: with the environment erased the loader says it has no
factory address, takes a random one and fetches recovery (`auto-no-identity`); with the
cable in the switch's port 5 it finds the link there and fetches recovery
(`auto-other-jack`).

Run again on 2026-12-25 from what the unit holds since the sitting (loader 0c45dcf8 in both
copies, the release and recovery of kernel 5673a1b1, system volume 2521eee2), writing build
64ac92ac: the same five cases passed, and so did the rollout from that start. The run file
names that state as its start.

Since 2026-12-26 `release-write-lost` is `loader-install-lost`, from recovery, and
`release-write-admitted` is new; both passed on 64ac92ac that day.

## On the unit

Done once, 2026-12-24, the owner at the unit: from the release of kernel b895ea0c with loader
97c90f7b-ab in both copies, the deck held, the capture read twice and equal, copy 1 written
with build 0c45dcf8 in 12 steps and 74 s, every step read back, the other regions byte for
byte as before; an ordinary restart entered the new loader, which found the boot server by
itself and fetched recovery. Copy 2, both kernel slots and the system volume were then written
from recovery by the ordinary way ([cutover](cutover.md)).
