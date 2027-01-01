# Writing the unit: the loader copies, the kernel slots, the system volume

How the unit's flash is changed, what proves each step, and the way back from each point. It
was done this way for the cut-over of 2026-12-06 (the A-first loader in both copies, recovery in
kernel_b, the release in kernel_a, the system volume updated; the unit's state since is in
[status](status.md)), and every later update follows the same steps. Every NAND write and every
restart is made only on the owner's word, given for that step in the session that runs it; a
peer's relay is not that word. Before each restart: headphones off, the level down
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
fixed before the rehearsal that the owner's word rests on. It is the committed one, or a private
one, whose name and hash the run's record in validation.json holds.

## The layout

256 MiB SLC NAND (Macronix MX30LF2G18AC), 2,048 + 64-byte pages, 128 KiB erase blocks, BCH8 per
512 bytes. The kernel's 7-partition table, which the loader's tree carries:

| Region | Offset | Size | Before the cut-over | Since (2026-12-06) |
|---|---|---|---|---|
| boot: FCBs (pages 0, 64, 128, 192), DBBTs (256 to 448) | `0x0000000` | blocks 0 to 7 | stock | FCBs name copy 2 only while copy 1 is written |
| boot: loader copy 1 | `0x0100000` | 1 MiB | 386283b6 | 58680191-ab |
| boot: loader copy 2 | `0x0200000` | 1 MiB | 386283b6 | 58680191-ab |
| bb1 | `0x0300000` | 1 MiB | untouched | untouched |
| env (the unit's identity: read, never written) | `0x0400000` | 1 MiB | untouched | untouched |
| kernel_a | `0x0500000` | 10 MiB, 80 blocks | the stock uImage, which a FIT-only loader rejects | the release FIT, kernel 5def0f99 |
| kernel_b | `0x0f00000` | 10 MiB, 80 blocks | the old recovery FIT | the recovery FIT, kernel 5def0f99 |
| ubi | `0x1900000` | `0xe600000`, 1,840 blocks; eraseblock 1486 bad | laid out: system, config, data | system volume 112ab4dc; config and data kept |
| bbt | `0xff00000` | 1 MiB | untouched | untouched |

After the cut-over a boot is: the network (DHCP, then TFTP of `xdj/boot.itb`); kernel_a;
kernel_b; and if all fail, the console (entered as primary) or a restart of the primary
(entered as copy 2). The loader starts WDOG1 for 60 s at the jump; the kernel keeps it
alive for 30 s (`CONFIG_WATCHDOG_OPEN_TIMEOUT`), then the supervisor must. A panic reboots
after 10 s.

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
| 1 | Serve the new recovery; restart or power on: the installed loader fetches it, when it is one that finds the boot server by itself (build 0c45dcf8 and later; 97c90f7b-ab and older do not). A unit whose loader is older writes loader copy 1 from its running release first ([the write from the release](release-write.md)) | `xs select <recovery>`; restart on the owner's word | none | the new recovery and its writer tools on the unit |
| 2 | A whole-NAND snapshot and a loader capture, kept with the unit's records; compare with the rehearsal's start outside `ubi` (a difference: rehearse again from the new snapshot) | `xs bootloader capture --out <dir>` | none | the unit is what was rehearsed |
| 3 | Copy 2: a capture S (step 2's, if nothing was written since), the install package, then its restore package against the state it leaves; plan, install; a restart selecting copy 2 | `xzboot boot-package --copy 2 --snapshot S --target hardware --out I`; `xzboot boot-package --copy 2 --snapshot S --target hardware --restore S/boot.raw --after I --out R`; the two checks of R ([the way back](#the-way-back)); `xs bootloader plan I`; `xs bootloader install I`; `xs bootloader restart --mode secondary I` | copy 2's declared blocks | the new loader runs on the unit and fetches recovery |
| 4 | Copy 1 the same way, from a new capture (FCBs name copy 2 during the write); a normal restart. An update may write copy 1 alone and leave step 3 until copy 1 has started cold on the unit: copy 2 then stays a loader known to start | as 3 with `--copy 1`, `--mode normal` | copy 1, the FCBs | entered as primary |
| 5 | kernel_b: a new capture, the install package, restore package against its after-state; plan, install | `xzboot slot-package --slot b --snapshot S --fit-package <recovery> --out I`; `xzboot slot-package --slot b --snapshot S --restore S/kernel_b.raw --after I --target hardware --out R`; `xs kernel plan b I`; `xs kernel install b I` | kernel_b | |
| 5a | Only while kernel_a holds no FIT (the first cut-over): a restart with nothing served: kernel_a's uImage rejected, kernel_b's recovery starts from flash. On a unit whose kernel_a holds a release FIT the same restart starts that release, so it proves nothing about kernel_b. There, restart into the second loader copy instead, which reads kernel_b first: `--mode secondary`, with I the loader package written last (an earlier one no longer reads as installed, and the restart is refused) | `xs select --clear`; restart, or `xs bootloader restart --mode secondary I` | none | the slot read and verify on the unit |
| 6 | The system volume: plan (must say update), update; its save kept with the unit's records | `xs flashroot plan V`; `xs flashroot update V` | ubi only | config and data proved kept |
| 7 | The release FIT by TFTP once, before it goes into a slot: root mounted, supervisor up, held 3 minutes with no reset | `xs select <release>`; restart | config and data (the supervisor's mounts) | the release on the unit |
| 8 | Back to recovery first (step 7 leaves the release running, and the slot writer runs only from recovery): `xs select <recovery>`, a restart on the owner's word. Then kernel_a: a new capture, the install and restore packages; plan, install | as 5 with `--slot a`, the release package | kernel_a | |
| 9 | Nothing served; a restart, then the owner's power-on | `xs select --clear`; restart; power-on | config and data | the release from kernel_a, warm and cold |
| 10 | Every capture, package, restore package, the flash-root save and the logs kept with the unit's records; a whole-NAND snapshot after; the run file's `[rollout] present`, `installed_system_volume` and `installed-*` images moved to what the unit now holds, at the latest with the next loader build (while the unit's loader is the build under test the cases that install it refuse such a start), and [status](status.md) to what each region holds | | none | the unit can be put back to any point, and the next rehearsal starts from what the unit holds |

A whole-NAND snapshot is taken after each stage (read only), so the unit can be recreated
from any point.

## The way back

| From | If a write is cut or fails | Back |
|---|---|---|
| A loader copy | Every state a power cut can leave starts a complete, known loader: about 900 states checked on the host against the ROM's rules ([testing](testing.md#interrupted-loader-writes)) | the same install package again, which goes on from where the write stopped; then the restore package (the copy's previous bytes), if the old loader is wanted |
| kernel_b | A torn kernel_b is rejected. With nothing served, a release FIT in kernel_a starts; at the first cut-over kernel_a's uImage is rejected too, so the loader stops at its console. The network comes first at every boot and recovery is being served | its restore package |
| ubi | The system volume is left unmountable (UBI's update marker). At the first cut-over nothing boots it yet. A release already in kernel_a mounts it: with nothing served it starts, cannot mount its root, panics and restarts, again and again. Serve recovery before any restart | `xs flashroot restore <save>` |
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

**After a cut**, finish first, then restore:

1. While recovery still runs (a lost connection, a tool that stopped): no restart. Run
   `xs bootloader install I` again, with the same package. If the unit lost its power, it comes
   up through a complete loader; serve recovery, let it start, then the same command.
2. When it says verified, or that everything already matches, and only if the old
   loader is wanted: `xs bootloader restore R`, from the same recovery, with no restart in between.

`loader-a-faults` runs this for copy 1: the plan of the restore package, a power cut inside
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

This was read on the host on 2026-12-27 from both copies' packages of an emulator run, at every
step and with each step's block erased; a boot-block step in a copy-2 write, which only a
loader of another length has, by reading alone.

A kernel slot's restore package is accepted over a half-written slot: it covers the same
blocks, and the writer takes any bytes inside them. This too was read on the host; no
emulator case runs it. A slot package is also bound to the loader copies as they were when it
was made. After a later loader write, make a new restore package from a fresh capture and the
kept slot image (`xzboot slot-package --restore`); no loader write is needed. In the full way
back, run the packages strictly in the reverse of the order they were written: each then finds
the loader copies it was made for. After the cut-over that is the slots first and the loader
copies last.

After the cut-over the network is the only way to recovery: kernel_a boots, so kernel_b is
reached only when kernel_a fails verification, and the console needs the UART, which is not
wired. A boot count with fallback to recovery was deferred (the owner, 2026-11-30).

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

It differs from the sitting in that the release and recovery carry the emulator's tree, and
the returns to recovery after a release, and that restart with nothing served, are a reset of the
machine.

## Open

What is left for the loader and the flash is in [status](status.md#remaining-work).
