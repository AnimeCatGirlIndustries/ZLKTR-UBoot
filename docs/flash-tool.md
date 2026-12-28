# The flash tool (proposed)

A proposal for the owner's review. Nothing here is built. It answers the direction that
ZLKTR-Services is to be a simple wrapper for running things and that flashing is a separate
tool, routine and largely automated, with backups and rollback as its safety.

## What exists today

ZLKTR-Services (c2b1777) is 4,837 lines of Python. By what they do:

| Part | Lines | Modules |
|---|---|---|
| NAND writers and what they stand on | 1,489 | `delivery/bootloader.py`, `slot.py`, `flashroot.py`, `bootenv.py`, `nand_io.py`, `device.py`, `remote.py` |
| Image and package formats | 746 | `image/` |
| Leases | 648 | `lease.py` |
| The boot server, the catalog and the selection | 701 | `catalog.py`, `delivery/tftp/`, `delivery/bootserver/` |
| Running something on the unit now, nothing written | 292 | `delivery/kexec.py`, `delivery/program.py` |
| Reaching the unit | 107 | `unit.py` |
| The command line and utilities | 854 | `cli.py`, `util/` |

The package formats the writers take (`nand-boot`, `nand-slot`), the rehearsal of every write
on the emulator, and the procedure for a sitting ([cutover](cutover.md)) are in this
repository. The writers are in Services. So one write is specified here, implemented there,
tested here through a runner kept there, and a change to either needs both.

## What the flash tool is

One command that changes the unit's NAND and nothing else:

| It does | From |
|---|---|
| captures the boot regions, the environment and both kernel slots, each read twice | the unit |
| writes a loader copy, block by block, each read back, resumable | a `nand-boot` package |
| writes a kernel slot | a `nand-slot` package |
| writes the system volume, config and data kept | a system volume image |
| writes the environment | only a capture the tool itself took from this unit |
| restores any of the above | the restore package or save it made before the write |

Every write keeps its rule: the package is made from a fresh capture, its restore is made
before it, the plan is read-only and says what will change, each block is read back, and a
write that stops is resumed from the same package.

The tool refuses to write without a checked restore. Before the first erase it reads the
restore package or save whole against its manifest, and finds that it puts back exactly what
the flash holds at that moment and starts from what the write will leave; without one, or with one that does not, nothing is written.
Today's writers do not ask: `xs bootloader install` starts with no restore package made, and
the check is a step of the sitting.

## One update, one command

Today a sitting is about twenty commands typed in order from [cutover](cutover.md). Proposed:

    xzboot flash update            what the run file names, against what the unit holds
    xzboot flash status            what the unit holds, against the run file
    xzboot flash rollback          the last update undone, from the records it kept

`update` reads the unit, compares it with the run file, and prints what it will write, in
order, and where each restore is kept. It then does the whole sequence: capture, packages
and restore packages, plan, write, read back, the restarts between, and the checks after
each restart. It stops by itself at the first check that fails, leaving the unit at a
point `rollback` or a second `update` continues from. Every piece it writes was
emulator-qualified on the same bytes; it refuses one that was not.

The single verbs (`capture`, `plan`, `write`, `restore` for one piece) stay, for a sitting
that needs one step.

## Where it lives

| | In this repository, as `xzboot flash` | A repository of its own |
|---|---|---|
| Format, writer and rehearsal | together: one change, one review, one landing | the format here, the writer there, as now |
| The rehearsal | calls the writer as the unit will | through a runner in the other repository, as now |
| A new repository to pin, publish and lease | no | yes |
| Against | this repository grows by about 1,500 lines and its name says loader | a clean name |

Recommended: in this repository. The cost of today's split is exactly that format and
writer are apart.

## What Services keeps

Leases; reaching the unit (`unit status`, `unit ssh`); the boot server with its catalog and
selection; running an image or a deck build on the unit now (`load`, `deck`), which write
nothing to the NAND. The command groups `bootloader`, `kernel`, `flashroot` and `bootenv`
leave it.

The flash tool takes the unit's lease as every other tool does, by running under
`xs lease run`, and reaches the unit with Services' own `unit ssh`. It holds no lease code
and no address.

## The order of the move

Each step moves code unchanged, switches its callers, and is requalified before the next.
Nothing is rewritten on the way.

| # | Moves | Requalified by |
|---|---|---|
| 1 | the loader writer with `nand_io`, `device`, `remote`, and their host tests | the host tests; `loader-install`, `loader-faults`, `loader-install-lost`, `release-write-admitted`, `release-write-refused` |
| 2 | the kernel slot writer | `kernel-install`, `kernel-install-a`, `kernel-faults` |
| 3 | the system volume writer | `rollout`, the release suite |
| 4 | the environment writer | its host tests; one restore on the emulator |
| 5 | `update`, `status`, `rollback` written over the moved verbs | a rehearsal of the whole update and of its rollback, from the unit's snapshot |
| 6 | the four groups, their runners and tests deleted from Services | Services' remaining tests; the full recovery suite before the next flash |

The unit is written with the moved tool only after step 6 and a full campaign.

## For the owner to decide

| # | Question | Recommended |
|---|---|---|
| 1 | Where the tool lives | this repository, as `xzboot flash` |
| 2 | One word for an update: the tool prints the whole sequence, and the owner's go for that printed sequence covers its writes and its restarts. Today each write and each restart needs its own word | yes, for a sequence rehearsed on the same bytes. Before the first restart the tool still says: headphones off, level down, and waits for a key |
| 3 | The environment: captured at every update and kept with the unit's records; written only from such a capture, by `rollback` or a named restore. Today it is never written | yes |
| 4 | Services keeps the boot server, catalog, `load` and `deck`, as above, or shrinks further to leases and running a command, with the boot server a tool of its own | keep them for now; decide again after the move |
| 5 | The image and package format code in Services (746 lines) beside this repository's own packager | not part of this move; a second proposal after step 6 |
