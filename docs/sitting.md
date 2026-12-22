# The next flash sitting

What is to be written to the unit, in what order, what is checked at each step, and what must
be true before the first write. The way of each write, its packages and its way back are in
[cutover](cutover.md); this page is the list for one sitting and is removed when the sitting
is done and [status](status.md) says what the unit holds.

Every write below is its own step and is made only on the owner's word for that step, given
at the sitting. Before every restart: headphones off, the level down. The environment
partition is never written.

## What is to be written

| Region | Holds now | To hold | From |
|---|---|---|---|
| Loader copy 2, then copy 1 | build 97c90f7b-ab | build fa124c35 | the loader store; this repository's main |
| kernel_b | the recovery FIT of kernel b895ea0c | the run file's `recovery-hardware` image on kernel 5673a1b1 | [runs/default.toml](../runs/default.toml) |
| ubi, the system volume | system volume 0f3f9661 | a system volume built from the deck project's main | not built yet; see Before the sitting |
| kernel_a | the release FIT of kernel b895ea0c | the run file's `release-hardware` image on kernel 5673a1b1 | [runs/default.toml](../runs/default.toml) |

What the new loader changes on the unit: it takes its boot server only from a boot server's
answer to its class, so the router names nothing; a plain start reads kernel_a, then
kernel_b; a restart that names the second copy reads kernel_b first; it says its build on
the console. What the new kernel changes: kexec in every variant, the release included.

## Open before anything else

How the unit reaches recovery for the first write. The installed loader (97c90f7b-ab) takes
its boot server from the lease. The router no longer names one, and the boot server on the
development host answers only the new loader's class. With nothing else done the installed
loader boots the release from kernel_a at every start, and the writers run only from
recovery. The owner chooses one:

| Way | What it takes | State |
|---|---|---|
| A boot entry on the router for the sitting only, removed once both copies hold the new loader | no new code; the rehearsed path | recommended; needs the owner's word: it is the entry he had removed |
| The loader written from the running release over SSH | the write tools delivered to the release, the writer taught to run there, a new rehearsal | not built, not rehearsed |
| A serial console at the unit: the installed loader stopped at its prompt and given the server by hand | a serial adapter and the owner at the unit | not rehearsed with this loader |

The router way, exactly. One boot entry in the router's DHCP configuration and nothing else:
no address reservation, no host entry, no name for the unit. The entry names the development
host as the boot server by the address that host holds at that moment, read at the sitting.
The installed loader reads only the server from it; it asks for its own file name.

```sh
# set, on the router, at step 1
uci add dhcp boot
uci set dhcp.@boot[-1].filename='xdj/boot.itb'
uci set dhcp.@boot[-1].serveraddress='<the development host's address, read then>'
uci commit dhcp && /etc/init.d/dnsmasq restart
# removed, at step 6
uci delete dhcp.@boot[-1]
uci commit dhcp && /etc/init.d/dnsmasq restart
```

It is in place from step 1 to step 6 and is checked gone there: the generated configuration
holds no boot line, and step 6 is repeated without it. It is an address in the router for
those steps. It is recommended all the same, because it is the only way whose every step,
and whose way back, has run end to end in the rehearsal, and because it is needed once: from
step 4 the new loader finds the boot server by itself.

Whether the installed loader would take its server from a second, proxy answer beside its
lease is unknown. Its build has no setting for it, and it is not tried on the unit.

## Before the sitting

| # | What | State |
|---|---|---|
| 1 | The owner's choice above | open |
| 2 | The system volume built from the deck project's main, in the root store, and named in the run file's `[rollout] system_volume` | not built |
| 3 | The full campaign from the committed run file on the final bytes: `diagnostic`, `utility`, `recovery` with the rollout, `release`, every case, the host quiet (load below 8) | not run on kernel 5673a1b1 in full: `release` passed in full, `recovery` passed for selected cases, the others stand from kernel bb0d9356 ([validation.json](../reference/validation.json)) |
| 4 | The boot server on the development host running with its store set, and the recovery image selected | the owner starts it |
| 4a | The unit's lease held for the whole sitting by this session, holder `power-standby`, taken before step 1 and released after step 13; no other session uses the unit meanwhile | at the sitting |
| 5 | A whole-NAND snapshot of the unit and a loader capture, taken at the sitting from recovery; the rollout rehearsed again from that snapshot if it differs from the rehearsal's start outside `ubi` | at the sitting |

## The steps

Each row is one step. "Word" marks a write or a restart that waits for the owner's word.

| # | Step | Word | Check before going on |
|---|---|---|---|
| 1 | The delivered program the unit runs now is ended (it is a deck program put there by `xs deck`, not the system volume's own). Then recovery reaches the unit by the way chosen above | restart | recovery answers; its write tools are the qualified ones |
| 2 | Snapshot and loader capture, kept with the unit's records | | repeated reads equal; compared with the rehearsal's start |
| 3 | Loader copy 2: install package and its restore package made; plan; install | write | the plan names only copy 2's blocks; the copy reads back through ECC as the package says |
| 4 | Restart naming the second copy | restart | the console says `Build: fa124c35`; the new loader fetches recovery from the boot server's answer, with no router entry in play |
| 5 | Loader copy 1 the same way | write | as step 3, for copy 1 and the FCBs |
| 6 | A plain restart | restart | entered as the first copy; `Build: fa124c35`; recovery fetched. If the router held a boot entry for the sitting, it is removed here and this step is repeated without it |
| 7 | kernel_b: the recovery image | write | the slot reads back as the package says |
| 8 | Nothing served; a restart naming the second copy | restart | recovery starts from kernel_b: `zlktr.source=nand-b` |
| 9 | The system volume: plan must say update; update | write | config and data kept; the save kept with the unit's records |
| 10 | The release served once by TFTP before it goes into a slot. The audio timing and the watchdog's margin are measured here (below) | restart | root mounted, the supervisor and the deck up, held 3 minutes with no reset; no late audio period; the margin inside 60 s. A late period stops the sitting before kernel_a is written |
| 11 | kernel_a: the release image | write | the slot reads back as the package says |
| 12 | Nothing served; a restart, then the owner's power-on from cold. The audio timing and the watchdog's margin are measured again, from flash | restart | the release from kernel_a, warm and cold: `zlktr.source=nand-a`; the figures as at step 10 |
| 13 | Records kept; a whole-NAND snapshot after; the run file's `[rollout] present` and [status](status.md) moved to what the unit holds | | |

The way back from any step is that step's restore package, made before its write
([cutover](cutover.md#the-way-back)).

## Measured at the sitting

None of these has been measured on the unit with these builds. The audio timing and the
watchdog's margin are taken at step 10, before kernel_a is written, and again at step 12; the
rest once the release runs from flash.

| What | How | Passes when |
|---|---|---|
| The display at a cold start | the owner watches the panel from power-on | said: whether white shows before the loader's magenta, or between the magenta and the deck's picture. This settles the loader's display start; a change there is a new loader build and a new sitting |
| Standby | SHIFT with the standby key, no deck playing, the deck run by the supervisor | the unit powers down to the power controller's standby in under a second; said: what is lit |
| Wake | the standby key alone | the unit starts from cold and the deck comes up |
| Standby refused | SHIFT with the standby key while a deck plays | nothing happens; the log says `standby refused: a deck is playing` |
| Audio timing under the release kernel | the audio thread's period wake on its isolated core, read from the deck's own counters over a held run | no late period; the figures recorded with the kernel key |
| The watchdog's margin | the time from the loader's jump to the release's root mounted, from `/bootstage` | well inside the loader's 60 s |
| The boot server's answer | a start with the boot server running and an image selected, then one with it stopped | with it, the image is fetched; without it, `serverip not set` and the slots are read at once |
