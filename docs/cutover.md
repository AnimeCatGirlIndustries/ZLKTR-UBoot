# Writing the unit: the loader copies, the kernel slots, the system volume

How the unit's flash is changed, what proves each step, and the way back from each point.
An update is made on the owner's
one go for its printed, rehearsed plan, which covers the plan's writes and restarts and nothing
else; anything outside it is made on the owner's word for that step and that image, given in the session that makes it
([AGENTS.md](../AGENTS.md), "Unit writes and restarts"). The plan is the steps below that the
update takes, each with its image's hash, its save and its restart. From before the first restart through the last: headphones off, the level down
([device-tree](device-tree.md#the-power-controller-across-a-reset)). Each sitting's captures,
packages, restore packages and logs are kept with the unit's records, outside the repository.

## What goes on the unit

| Piece | What | Where it comes from |
|---|---|---|
| Loader | the published build: TFTP, then kernel_a, then kernel_b; kernel_b first when a restart named the second copy | this repository, committed and published (`xzboot publish`) |
| Board tree | the kernel project's tree at its current head, in the loader and in every FIT | `xzboot import-tree`; the kernel key built from the same tree |
| Recovery | the run file's `recovery-hardware` image, packaged for the loader above | kernel key + recovery root store keys in [runs/default.toml](../runs/default.toml) |
| Release | `release-hardware`: kernel and tree, no ramdisk; mounts `ubi0:system` read-only, then config and data read-write | the same kernel key |
| System volume | the run file's `[rollout] system_volume` | zlktr-xz's root store |

The rehearsal and the sitting use the same keys: the run file that names them is
fixed before the rehearsal that the owner's go rests on. It is the committed one, or a private
one, whose name and hash the run's record in validation.json holds.

The regions are in [the NAND's layout](nand-strategy.md#layout), what each holds now in
[status](status.md), and the boot order in [architecture](architecture.md#boot-order-and-fallback).
After the jump to Linux the loader's WDOG1 runs for 60 s; the kernel keeps it alive for 30 s
(`CONFIG_WATCHDOG_OPEN_TIMEOUT`), then the supervisor must. A panic reboots after 10 s.

## The steps

In every step that writes a loader copy or a kernel slot, S is a new capture (`xs bootloader
capture --out S`) taken after the write before it, and I and R are made from that S. A package
is bound to the loader copies its capture held, so one made before a later loader write is
refused at its plan, with nothing written. The plan does not catch every old capture: when only
the slot itself was written since, it can accept the package, and that R puts back the slot's
older contents. Take the new capture every time; do not rely on the plan to ask for it.

| # | Step | Command (from the host) | Writes | Proves |
|---|---|---|---|---|
| 0 | Run file and loader committed and published; every image emulator-qualified on the same bytes; the TFTP server up | | | |
| 1 | Serve the new recovery; restart or power on: the installed loader fetches it | `xs select <recovery>`; restart | none | the new recovery and its writer tools on the unit |
| 2 | A whole-NAND snapshot and a loader capture, kept with the unit's records; compare with the rehearsal's start outside `ubi` (a difference: rehearse again from the new snapshot) | `xs bootloader capture --out <dir>` | none | the unit is what was rehearsed |
| 3 | Copy 2: a capture S (step 2's, if nothing was written since), the install package, then its restore package against the state it leaves; plan, install; a restart selecting copy 2 | `xzboot boot-package --copy 2 --snapshot S --target hardware --out I`; `xzboot boot-package --copy 2 --snapshot S --target hardware --restore S/boot.raw --after I --out R`; the two checks of R ([the way back](#the-way-back)); `xs bootloader plan I`; `xs bootloader install I`; `xs bootloader restart --mode secondary I` | copy 2's declared blocks | the new loader runs on the unit and fetches recovery |
| 4 | Copy 1 the same way, from a new capture (FCBs name copy 2 during the write); a normal restart. An update may write copy 1 alone and leave step 3 until copy 1 has started cold on the unit: copy 2 then stays a loader known to start | as 3 with `--copy 1`, `--mode normal` | copy 1, the FCBs | entered as primary |
| 5 | kernel_b: a new capture, the install package, restore package against its after-state; plan, install | `xzboot slot-package --slot b --snapshot S --fit-package <recovery> --out I`; `xzboot slot-package --slot b --snapshot S --restore S/kernel_b.raw --after I --target hardware --out R`; `xs kernel plan b I`; `xs kernel install b I` | kernel_b | |
| 5a | With nothing served, a restart into the second loader copy, which reads kernel_b first: its recovery starts from flash. I is the loader package written last (an earlier one no longer reads as installed, and the restart is refused) | `xs select --clear`; `xs bootloader restart --mode secondary I` | none | the slot read and verify on the unit |
| 6 | The system volume: plan (must say update), update; its save kept with the unit's records | `xs flashroot plan V`; `xs flashroot update V` | ubi only | config and data proved kept |
| 7 | The release FIT by TFTP once, before it goes into a slot: root mounted, supervisor up, held 3 minutes with no reset | `xs select <release>`; restart | config and data (the supervisor's mounts) | the release on the unit |
| 8 | Back to recovery first (step 7 leaves the release running, and the slot writer runs only from recovery): `xs select <recovery>`, a restart. Then kernel_a: a new capture, the install and restore packages; plan, install | as 5 with `--slot a`, the release package | kernel_a | |
| 9 | Nothing served; a restart, then the owner's power-on | `xs select --clear`; restart; power-on | config and data | the release from kernel_a, warm and cold |
| 10 | Every capture, package, restore package, the flash-root save and the logs kept with the unit's records; a whole-NAND snapshot after; the run file's `[rollout] present`, `installed_system_volume` and `installed-*` images moved to what the unit now holds, at the latest with the next loader build (while the unit's loader is the build under test the cases that install it refuse such a start), and [status](status.md) to what each region holds | | none | the unit can be put back to any point, region by region, and the next rehearsal starts from what the unit holds |

A whole-NAND snapshot is taken after each stage (read only): the record of every region at that
point, and what `xs flashroot restore` can put `ubi` back from. Writing back a whole chip is not qualified
([the NAND](nand-strategy.md#layout)).

Every write is made from recovery. With both loader copies unreadable there is no way back over
the network: what is left is the ROM's USB download and the serial console, and neither has been
exercised on this unit. So a copy is written only while the other is whole: its package is made
only if the other copy decodes cleanly in the capture, and a write of copy 1 also reads copy 2
through ECC on the unit before the first control block is pointed at it. Copy 1 was written on the
unit in 74 s, 12 steps (2026-12-24, build 0c45dcf8, from a release of kernel b895ea0c).

## The way back

| From | If a write is cut or fails | Back |
|---|---|---|
| A loader copy | Every state a power cut can leave starts a complete, known loader: about 900 states checked on the host against the ROM's rules ([testing](testing.md#interrupted-loader-writes)) | the same install package again, which goes on from where the write stopped; then the restore package (the copy's previous bytes), if the old loader is wanted |
| kernel_b | A torn kernel_b is rejected. With nothing served the release in kernel_a starts; recovery is being served, and the network comes first at every boot | its restore package |
| ubi | The system volume is left unmountable (UBI's update marker). The release in kernel_a mounts it: with nothing served it starts, cannot mount its root, panics and restarts, again and again. Serve recovery before any restart | `xs flashroot restore <save>` |
| kernel_a | kernel_a is rejected; recovery starts from kernel_b | its restore package |
| A release that boots but misbehaves | A panic or a watchdog reset loops back through the network to kernel_a | serve recovery, restart, then restore or rewrite kernel_a |
| Any point | | `xs flashroot restore <snapshot>` for ubi, and the restore packages in reverse |

**Before a loader write**, two checks of its restore package R against the install package I.
The writer does not ask for a restore package, so these are the check:

- `xs bootloader plan R` reads every file against the manifest. It must say installed, with
  `done` above 0: the flash still holds exactly what the package puts back.
- `jq -r .files.before.sha256 R/manifest.json` and `jq -r .files.after.sha256 I/manifest.json`
  must print the same hash: R starts from what I leaves. The plan alone does not show this.

`xzboot` makes no restore package that would write nothing, which is what leaving out
`--after I` gives.

**After a cut**, on a new go, finish first, then restore:

1. While recovery still runs (a lost connection, a tool that stopped): no restart. Run
   `xs bootloader install I` again, with the same package. If the unit lost its power, it comes
   up through a complete loader; serve recovery, let it start, then the same command.
2. When it says verified, or that everything already matches, and only if the old
   loader is wanted: `xs bootloader restore R`, from the same recovery, with no restart in between.

`loader-a-cut` runs this for copy 1: the plan of the restore package, a power cut inside
the copy's firmware, the same install finished, the restore, and the whole chip compared with
the start.

The same install package goes on from any point of either copy's write. Its restore
package starts from the finished install, and the writer refuses it in between:

- Copy 1: it is also accepted where all four boot blocks (the FCBs) point at copy 2 and copy 1
  is wholly old or wholly new. No new restore package can be made while a boot block points
  at copy 2 or is torn.
- Copy 2: it is refused at every point in between, unless the write changes one block
  only. A new one can be made from a fresh capture while only copy 2's own blocks have been
  touched, not once a boot block is torn or the boot blocks disagree.

A kernel slot's restore package is accepted over a half-written slot: it covers the same
blocks, and the writer takes any bytes inside them. No emulator case
runs it. A slot package is also bound to the loader copies as they were when it
was made. After a later loader write, make a new restore package from a fresh capture and the
kept slot image (`xzboot slot-package --restore`); no loader write is needed. In the full way
back, run the packages strictly in the reverse of the order they were written: each then finds
the loader copies it was made for. That is the slots first and the
loader copies last.

Recovery is reached from the network, from kernel_b when kernel_a fails verification, or by a
restart that names the second loader copy. The console needs the UART, which is not wired. A
boot count with fallback to recovery was deferred (the owner, 2026-11-30).

## What the rehearsal proves

`rollout` ([testing](testing.md#the-rollout-rehearsal)) runs steps 1 and 4 to 9, with 5a, and the way
back in one emulated machine, from a chip holding what the run file says the unit holds (or the
unit's own whole-NAND snapshot), with each writer allowed only its declared blocks. It also
restarts with nothing served after the loader write and before kernel_b is written (the next
loader must start the installed release from kernel_a). It holds the release 100 s by TFTP and
3 minutes at each boot from kernel_a, with writes allowed inside `ubi` only. The restore
packages are made the way step 3 makes them, before each write. Copy 2 (step 3) is not in it:
`loader-install` runs that write. Nor is step 2's whole-NAND snapshot: the case reads the loader
and slot captures only.

An update that writes copy 1 alone is rehearsed by `rollout-loader` (steps 1 and 4, a start with a link and no file from each copy, a power-on, and
the way back), `loader-a-install`, `loader-a-cut` and `loader-a-states`.

It differs from the sitting in that the release and recovery carry the emulator's tree, and
the returns to recovery after a release, and that restart with nothing served, are a reset of the
machine.

What is left for the loader and the flash is in [status](status.md#remaining-work).
