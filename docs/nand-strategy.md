# The NAND: layout and rules

The chip's geometry, the regions the loader owns, and the rules the loader, the kernel slots and
the flash root keep. What each region holds now is in [status](status.md); how it is written, and
the way back, in [writing the unit](cutover.md).

## Layout

Macronix MX30LF2G18AC, 256 MiB SLC NAND: 2,048-byte data plus 64-byte OOB pages, 64 pages per
128 KiB erase block, BCH8 per 512 bytes. Offsets are data offsets, excluding OOB. The table is
the kernel project's tree, which the loader's tree carries ([device-tree](device-tree.md)):

| MTD | Name | Offset | Size | Holds |
|---|---|---:|---:|---|
| 0 | boot | `0x00000000` | 3 MiB | the ROM's control blocks (erase blocks 0 to 7), loader copy 1 at 1 MiB, copy 2 at 2 MiB |
| 1 | bb1 | `0x00300000` | 1 MiB | as shipped, never written |
| 2 | env | `0x00400000` | 1 MiB | the unit's identity: read, never written |
| 3 | kernel_a | `0x00500000` | 10 MiB, 80 blocks | the release FIT |
| 4 | kernel_b | `0x00f00000` | 10 MiB, 80 blocks | the recovery FIT |
| 5 | ubi | `0x01900000` | 230 MiB, 1,840 blocks | system, config and data volumes |
| 6 | bbt | `0x0ff00000` | 1 MiB | as shipped, never written |

One block is bad: eraseblock 1486 at `0x0b9c0000`, inside `ubi` (its PEB 1286), marked at the
spare area's first byte of its first two pages.

A restore of the whole chip is not qualified. The way back is by region: the loader copies and the
kernel slots by their restore packages, `ubi` by `xs flashroot restore`. The bad block's cells were
never read, and a dump holds `0xff` in its place.

The cells have correctable errors: in the unit's first captures (November 2026) the same image in
both kernel slots differed by six bits in kernel_a's raw pages and seven in kernel_b's, at most one
in each 512 bytes, all corrected.

MTD reports every partition writable, and U-Boot's `nand` commands enforce nothing: what may be
written is the writers' declared blocks, not a protection of the chip.

## The loader's region

- **Control blocks.** Four FCBs at pages 0, 64, 128 and 192; four empty DBBT headers at pages
  256, 320, 384 and 448; firmware at pages 512 and 1024. An empty DBBT does not mean the chip
  has no bad block.
- **Length.** The ROM reads the page count its FCB names. It comes from the built image and is
  checked by `xzboot check`; the stock image's count is never copied (it says 113 pages where
  114 are occupied).
- **Span.** A copy has eight erase blocks. A write never spills into the other copy or `bb1`,
  and the writer refuses a bad block anywhere in `boot` or `env`: it does not relocate.
- **Padding.** The image starts at its first IVT and needs a 0x400-byte prefix in NAND, and zero
  padding, programmed with its parity, to the end of the page count. With the last page erased
  the ROM's copy returns `0x33`, a failure, although every executable byte was read; padded it
  returns `0xf0`.
- **Fallback.** An unreadable header selects the other copy. A failed read of the body does not:
  the ROM enters its USB downloader. So no valid FCB may name a copy that is being written
  ([architecture](architecture.md#the-loader-copies-and-how-they-are-written)).

Mainline's GPMI driver returns data and OOB apart with the bad-block marker swapped; stock's raw
reads are in the physical order. A dump is converted before its BCH is decoded, or a good page
reads as damaged.

## The kernel slots

A slot's reader checks the size, reads inside the slot only, skips its bad blocks and refuses a
FIT that the good blocks cannot hold ([architecture](architecture.md#kernel-slots)). The images are
small against a slot: the release FIT 20 blocks, the recovery FIT 30. The utility image (about
5.6 MB) is delivered by TFTP.

## The environment

The factory environment is one 128 KiB CRC record at the start of its region, with no second copy,
so a cut write of it would lose the unit's Ethernet address and serial number. Nothing here writes
it: no selector, retry counter or saved setting of ours goes there.
