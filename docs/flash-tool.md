# The flash tool (proposed)

A proposal for the owner's review, brought up to date on 2027-01-01. Nothing here is built. It
answers two directions of the owner's: flashing is a tool of its own and ZLKTR-Services a simple
wrapper for running things; and flashing is a routine, largely automated part of development, with
backups and rollback as its safety.

## What exists today

One write of the unit is about twenty commands, typed in order from [cutover](cutover.md), each write
and each restart on its own word from the owner. The write of 2027-01-01 was done that way.

The work is split over two repositories. The package formats, the procedure and the rehearsal of every
write on the emulator are here. The writers are in Services, and the rehearsal runs them through
runners kept there, so a change to a format or a writer needs both.

ZLKTR-Services (main fa243991) is 4,275 lines of Python:

| Part | Lines | Modules |
|---|---|---|
| The NAND writers | 1,254 | `delivery/bootloader.py`, `slot.py`, `flashroot.py`, `bootenv.py`, `nand_io.py` |
| The loader package's reader, which only the loader writer uses | 149 | `image/bootloader.py` |
| What the writers share with the commands that stay | 501 | `unit.py`, `delivery/device.py`, `delivery/remote.py`, `holding.py`, `image/loader.py` |
| Image packaging | 451 | the rest of `image/` |
| The boot server, the catalog and the selection | 702 | `catalog.py`, `delivery/tftp/`, `delivery/bootserver/` |
| Running something on the unit now, nothing written | 391 | `delivery/kexec.py`, `delivery/program.py` |
| The command line and utilities | 827 | `cli.py`, `util/`, the package file |

Already in place, and kept as they are:

- each writer's plan is read-only, each block is read back, and a cut write is finished by the same package;
- a restore package is made before its write, against the state the write will leave;
- one command at a time changes the unit: a second is refused, and told who holds it (exit status 75);
- the whole write and its way back are rehearsed in one machine (`rollout`), and each writer with a power cut,
  a refused erase and a restore ([testing](testing.md)).

Missing:

- one command for the sequence, and one for the way back;
- a writer that refuses to start with no restore. `xs bootloader install` starts without one; the check is
  two steps a person does;
- a command that says what the unit holds against what the run file names.

## One update, one command

    xzboot flash status            what the unit holds, against the run file; reads only
    xzboot flash update            writes what differs
    xzboot flash rollback          undoes the last update, from the records it kept

`status` reads the boot partition, both kernel slots and the system volume, and names each by its build,
image or store key, or says that it knows none.

`update` prints what it will write, in order, where each restore will be kept, and each restart. On the
owner's go it does the steps of [cutover](cutover.md#the-steps): for each piece a fresh capture, its package
and its restore package, the plan, the write, the read-back; between them the restarts, and after each the
check that what started is what was written. A piece that already matches is not written.

It stops at the first check that fails and says which one, what the unit holds now and what to run next.
`update` run again goes on from there, and `rollback` goes back from there.

The unit is held for the whole sequence, restarts included, so no other command changes it between two steps.
The hold ends with the process: an `update` that was killed leaves the unit free. And it does not stop a person or
a session that works on the unit through `xs unit ssh`.

It refuses, with nothing written:

- a piece with no restore that was checked: read whole against its manifest, putting back exactly what
  the flash holds at that moment, and starting from what the write will leave;
- a loader, kernel, root or system volume with no passing rehearsal in
  [validation.json](../reference/validation.json) by the same key. The unit's image differs from the
  rehearsed one in its device tree alone, which is the board's and not the emulator's;
- a loader copy while the other copy does not read back whole.

Two limits stay. With both loader copies unreadable there is no way back over the network, which is why one
is written only while the other is whole. And `rollback` is the way back of this project's own writes: it
does not put the factory's system back. That is kept as a backup, and no tool packages it.

## Where it lives

Recommended: in this repository, as `xzboot flash`. The format, the writer and the rehearsal then change
together, in one review and one landing. The alternative, a repository of its own, has the clean name but
keeps the format here and the writer there, which is today's cost, and adds a repository to pin and publish.

The writers stand on modules that `xs load`, `xs deck` and packaging use too: reaching the unit, reading
its partitions, putting files on it, holding it, the loader's contract, and Services' `util/`, which has the store,
the journal and the saves. Those stay in Services in one copy, and the flash tool imports them from it. The loader
writer and the slot writer also ask `kexec.clean_runtime` whether the running system is quiet; that check moves to
`delivery/remote.py`. This is the one place where a project here imports another's code instead of running its
command, so Services' tests must cover those modules as an interface.

The saves and the journal stay where they are, in Services' store (`bootloader/`, `slots/`, `flashroot/`,
`bootenv/`), with the same names: `rollback` reads them, those of writes made before the move too.

Services keeps: reaching the unit (`unit status`, `unit ssh`), the boot server with its catalog and selection,
packaging, and running an image or a deck build on the unit now (`load`, `deck`), which write nothing to the
NAND. The groups `bootloader`, `kernel`, `flashroot` and `bootenv` leave it.

## The order of the work

The commands come first, over the writers as they are in Services, because they are what makes flashing routine. The
writers then move unchanged, one at a time, under commands that no longer change.

| # | What | Proven by |
|---|---|---|
| 1 | `status`, and the checked restore asked for by every write | host tests; the write cases |
| 2 | `update` and `rollback`, over today's writers, imported from Services: each `xs` command takes the hold for itself, so the sequence cannot be made of those | `rollout` runs the two commands in place of its own sequence, so what is rehearsed is what the unit gets; a cut and a failed check in the middle, each ended by `update` and by `rollback` |
| 3 | The loader writer, its package reader and `nand_io.py` move here with their host tests; the import changes, the commands do not | `loader-install`, `loader-a-cut`, `loader-a-refused`, `loader-install-lost` |
| 4 | The slot writer | `kernel-install`, `kernel-cut`, `kernel-refused` |
| 5 | The system volume writer | `rollout`, the release suite |
| 6 | The environment writer | its host tests; one restore on the emulator, a case that does not exist yet |
| 7 | The four groups and their runners are deleted from Services | Services' tests; every suite here |

After step 2 the unit can be written with the one command. Steps 3 to 7 change no behaviour, and the unit is next written after
step 7, not between them.

## For the owner to decide

| # | Question | Recommended |
|---|---|---|
| 1 | One word for an update: the tool prints the whole sequence, and the owner's go for that printed sequence covers its writes and its restarts. Today each write and each restart needs its own word | yes, for a sequence rehearsed on the same keys. Before the first restart the tool still says headphones off, level down, and waits for a key |
| 2 | The environment (the unit's identity): saved at every update with the unit's records, and written only from such a save, by a restore that names it. An update never writes it. Today it is never written | yes |
| 3 | Where the tool lives: here as `xzboot flash`, or a repository of its own | here |
| 4 | The order: the commands first, then the move | yes |
