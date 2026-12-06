# NAND strategy and constraints

The development strategy preserves the factory partition layout and identity,
qualifies the new loader in disposable emulator images, then qualifies installation
of modern B and volatile ROM selection while retaining stock A. The
[secondary-trial review](secondary-trial.md) defines that sequence and its gaps.
Current physical state, authorization and software qualification live in
[arming-readiness.json](../reference/arming-readiness.json). Geometry and captured
contents below describe the dated read-only audit; private identifiers remain
under ignored `unit/`.

## Confirmed layout

Live Linux MTD, its device tree and the chip log agree: Macronix MX30LF2G18AC,
256 MiB SLC NAND, 2,048-byte data plus 64-byte OOB pages, 64 pages per 128 KiB
erase block, BCH8 per 512 bytes. Offsets below are data offsets, excluding OOB.

The table the unit runs with since the flash root was laid out (2026-12-05), the kernel
project's tree, which the loader's tree carries ([device-tree](device-tree.md)):

| MTD | Name | Offset | Size |
|---|---|---:|---:|
| 0 | boot | `0x00000000` | 3 MiB |
| 1 | bb1 | `0x00300000` | 1 MiB |
| 2 | env | `0x00400000` | 1 MiB |
| 3 | kernel_a | `0x00500000` | 10 MiB |
| 4 | kernel_b | `0x00f00000` | 10 MiB |
| 5 | ubi | `0x01900000` | 230 MiB |
| 6 | bbt | `0x0ff00000` | 1 MiB |

`ubi` spans what stock divided into rootfs, settings, pdj, bb2, core, gui, quickboot and the
second bb2 (`0x01900000` to `0x0ff00000`); stock's contents there are kept in the vault's
snapshots (`../xz-vault/unit/xz-1/flash/20261205-pre-rollout-snapshot/`). There is one bad
block, eraseblock 1486 at `0x0b9c0000`, now inside `ubi` (its PEB 1286), marked at the spare
area's first byte of its first two pages. The audit reported none in boot, env or either
kernel slot. The cut-over's layout, before and after, is in [cutover](cutover.md#the-layout).

The running kernel uses fixed DT partitions; `CONFIG_MTD_CMDLINE_PARTS` is off.
Its old `mtdparts=` command-line text is not the authoritative layout. MTD reports
the partitions writable. Neither Linux's current DT nor U-Boot's compiled `nand`
commands enforce a read-only hardware trial. `ENV_IS_NOWHERE` only removes the
new loader's persistent environment path.

## What was preserved and checked

All 14 partition ranges were streamed to the host through existing BusyBox
`nanddump -n -o --bb padbad` and `/dev/mtdNro`. Boot, environment and both kernel
banks were read twice with identical raw hashes, then compared against separate
ECC-enabled reads. NAND/UBI was unmounted in the running system during capture.
Private captures, commands, stderr and analysis are under
`../xz-vault/unit/xz-1/flash/20261118-physical-and-ecc-reads/`; they are ignored by version control.

The newer installation baseline, all-partition readback and raw-read variation
audit are indexed in [arming-readiness.json](../reference/arming-readiness.json).
That baseline has matching paired reads of all 14 partitions. Earlier GUI raw
cell differences corrected to identical data through BCH; raw equality and
corrected-data equality are recorded separately. Known bad-block cells remain
unreadable and are represented by padding.

Two qualifications matter for restoration:

- Mainline GPMI returns separated data/OOB with the marker swapped. Stock GPMI
  raw captures use physical interleaving. The host analysis reverses the mainline
  transform, checks every page's round trip, and verifies BCH-decoded boot/env/A/B
  bytes against the controller's ECC reads. Feeding the unconverted dump into
  xzii's physical-page codec gives false failures. The rejected direct-decode
  result is labeled and retained with the corrected analysis.
- `padbad` preserves offsets by substituting `0xff`. The cells and OOB of known
  bad block 1486 were not read. Other partitions have one raw capture each;
  corrected-read comparison was performed on boot/env/A/B. This is not a complete,
  restore-qualified chip backup. A full-chip restore is not qualified. The bounded B installer requires good
  boot/environment regions and preserves the captured A and redundant FCBs.

The decoded boot partition matches the earlier xzii capture. The two stock kernel
images are identical after ECC, with valid header/data CRCs and image length
4,359,916 bytes. Their raw bytes differ because of correctable cells (six bits in
A, seven in B, at most one per BCH chunk). The boot decode corrects one bit and
reports 12 uncorrectable BCH chunks in its four differently encoded FCB pages;
all four FCBs independently pass their proper checksum and Hamming checks.
Those expected BCH failures are not evidence that the FCBs are damaged.

The environment has one valid 128 KiB CRC record at the start of its 1 MiB search
region. It includes the unit's Ethernet/serial identity. Active bank is A,
`bootdelay=0`, and `bootcmd` currently runs network boot before NAND fallback.
The prior NAND-only boot-command snapshot is no longer current. At capture, both stock NAND
commands read just `0x700000` bytes (7 MiB).

## Three separate persistence contracts

### Loader and ROM metadata

Retain the current boot-region boundaries while evaluating the modern plugin:
four FCBs at pages 0, 64, 128, 192; four empty DBBT headers at pages 256, 320, 384,
448; firmware starts at pages 512 and 1024 (1 and 2 MiB). The absence of DBBT
entries does not mean the whole chip has no bad blocks.

The ROM length is generated from the modern image and checked by
`xzboot check`; consult build/checks/image-contract.json for the current value.
The current loader occupies four erase blocks within an eight-block span. That
nominal fit leaves four blocks unused. The bounded installer refuses bad
blocks anywhere in boot/environment; it does not relocate firmware or consume
that reserve automatically, and never spills into the other copy or `bb1`.
The `.imx` file starts at its first IVT: it still needs the 0x400-byte NAND prefix,
ROM-length padding, correct FCB fields, Hamming control pages, BCH firmware pages
and DBBT policy. It is not a full NAND image.

The stock FCB says 113 pages while 114 pages are occupied. Its two firmware
copies match, but that length discrepancy remains unexplained. Do not copy the
stock count into a modern image or treat occupied pages as the ROM's definition.
The stock discrepancy remains historical; the new fixture uses the modern
image's declared extent and exercises it through the captured ROM.

The current suite proves header corruption can select copy two. On body-read
failure, the plugin returns failure after cache/MMU teardown and the captured
ROM enters downloader setup. Automatic body-copy fallback and actual USB
recovery transport remain open. Two stored copies alone do not establish those
recovery behaviors.

A mixed stock-A/modern-B fixture is also tested. The ROM's volatile selector
chooses B, and modern board init consumes it so Linux reboot returns to stock A;
a fresh power-on does too. This returns to the stock loader prompt, not the full
stock application. See [the delivery contract](delivery.md#warm-selection-and-cold-return)
for the exact sequence and crash boundary. Preparing B and its FCB length on
hardware persistently replaces the redundant stock copy and modifies shared
metadata. The production installer and interruption tests are described in
[secondary delivery](secondary-trial.md); use the indexed results for qualification.

The fixture must also program padding through the declared read extent. An
erased final page caused the copy API to return `0x33` despite having loaded all
executable bytes; zero padding with BCH parity produces the successful `0xf0`
return. This was checked at the actual plugin return point in the emulator.

The installer stages exact erase-block images, verifies all of B, then replaces
FCB copies 3, 2, 1 and 0, checking raw bytes after each operation. Its manifest
binds the original boot/environment, qualified tools and exact expected result.
An erase/program error stops at that block. Interrupted installation can resume
only from that same package with protected bytes intact and at least two intact
FCB copies. See the canonical
[services contract](../../xzii-services/docs/packaging.md#loader-b-updates).
The factory environment's save operation is not a transactional selector.

### Kernel and root payload

Preserve A/B slot boundaries. The fault suite uses the same current utility FIT
bytes with shell-only boot arguments. At 79 of 80 erase blocks it can exercise
one skipped bad block, but has no useful production growth reserve. It exceeds
the stock 7 MiB read command. A slot reader must validate size,
read only inside that slot, skip bad blocks within it and reject insufficient
capacity. The ROM suite boots FITs from both slots, tests bad-block/ECC
handling and rejection of corrupted FITs, and exercises an explicit RAM-only
A-to-B script. A production slot reader and persistent boot policy are still
separate work; [kernel-slot-b.md](kernel-slot-b.md) plans it.

The utility hardware FIT is the run file's `utility-hardware` image ([runs/default.toml](../runs/default.toml)).
Consult its manifest for the exact current length; it occupies 79 of 80 erase
blocks. It is delivered through TFTP, with erased kernel slots in the emulator
fixture. Nominal fit does not qualify a NAND installer.

Recommended policy to evaluate: a compact NAND payload capped at 9 MiB (72
blocks, reserving eight), with the larger utility image delivered to RAM for
bench work. This cap is a proposed engineering budget, not a chip guarantee.
Alternatives are an external root with its own availability/recovery policy, or
a separately approved storage redesign. Do not silently consume factory rootfs,
settings, quickboot or either `bb2` region to make the current image fit.

Before persistent kernel A/B use, specify full-image verification, bounded retry,
fallback triggers, the xzii success marker, retry-counter storage and power-fail
behavior. Kernel bank B holds a valid stock recovery copy; it is not spare
space merely because kernel A is selected. Development loader B uses the bounded
network policy in [delivery](delivery.md#boot-policy).

### Environment, identity and settings

The modern environment remains RAM-only. The board's identity reader searches
the whole factory environment region, validates ECC reads and CRC, and imports
only a valid MAC. It does not execute saved commands. DHCP supplies the network
server and filename; the FIT supplies bootargs. xzii retains its own identity
reader. No persistent selector or retry counter repurposes factory identity or
settings storage.

The factory environment has no redundant transaction. Stock default-environment
recovery can write NAND automatically; the services trial command writes the
environment too. Neither is a read-only trial mechanism. A future selector needs
its own reviewed persistence contract and ownership, without repurposing identity
or proprietary settings space by assumption.

## Decisions before hardware testing

| Decision | Recommendation / prerequisite |
|---|---|
| First physical entry | Use the qualified secondary-loader sequence after preserving and verifying stock A, shared metadata and a usable recovery route. A kexec recovery bootstrap can supply Linux tools; it does not qualify ROM/DDR entry or recovery. |
| First visible frame | Solid 800×480 magenta is implemented; allow a deliberate dark interval for Linux takeover in the first test. |
| Bench payload | Use the identified Linux 7.3.4 utility FIT via TFTP; require normal `/init` acceptance and modern U-Boot. Preserve the NAND reserve and stock recovery banks. |
| NAND payload | Target a compact image with a stated bad-block reserve; preserve factory partitions. |
| Installation | B/FCB installation is authorized after its actual writer and handoff qualification; kernel-slot updates remain separate. |

The user authorized recovery kexec, then B/FCB installation and arming after
emulator qualification. Physical ROM restart and kernel-slot writes are separate
steps. Preserve the exact installed baseline when comparing later boots.
