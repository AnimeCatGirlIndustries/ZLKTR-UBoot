# Kernel slots and loader copies: switch-over plan

Status: **done on the unit 2026-11-22** (the owner: "yes to all 3"; recorded in
AGENTS.md). Each step was verified before the next; see "Done on the unit" below.
Emulator qualification: all three suites, services 84fa921 (merged as 65a3c8e).
Any further write (a restore, another slot or copy) still needs the owner's word. The
constraints it builds on are in
[nand-strategy.md](nand-strategy.md#kernel-and-root-payload).

Scope (the owner, 2026-11-21): both kernel slots and both loader copies can be
written by declared bytes, in any permutation, so the NAND can be imaged
freely. Order of use is unchanged and not scheduled. B tries TFTP, then slot B,
then slot A. Modern U-Boot entered as primary stops at its console after
failing, rather than resetting into itself.
- `xzboot slot-package --slot a|b`: install a FIT into, or restore a capture to, kernel_a or kernel_b.
- `xzboot boot-package --copy 1|2`: install this build into, or restore a capture's copy to, loader copy 1 (A) or 2 (B).
  One package changes one copy plus the FCB counts. For copy 1, all four FCBs
  are first redirected to copy 2 (firmware 1 start page 1024), then copy 1 is
  written, then the FCBs are made final. Every valid FCB always names a complete
  copy. An earlier header-first order failed `loader-a-faults`: the writer
  programs a block's pages in order, so a cut could leave a valid IVT over an
  incomplete body, and the ROM went to its downloader.
- xs (xzii-services) writes both kinds with one writer. kernel_a and nand-boot
  support is requested; kernel_b is in 9031c65.

Sequence: (1) write a FIT into kernel_b, (2) boot it through installed loader B,
(3) only then plan the replacement of loader A.

## Facts this plan rests on

- **Stock A never reads slot B.** Its environment has `kernel_bank=A`, and
  `bootcmd_nand` reads `bootargs_nand_${kernel_bank}`, i.e.
  `nand read ${loadaddr} 0x500000 0x700000`. A power cycle followed by A's
  NAND fallback is unaffected by kernel_b contents
  (unit/research/20261118-arming-prep/analysis.json).
- **Slot B now holds a second copy of the stock kernel** (uImage, Linux 3.0.101,
  4,359,916 bytes), identical after ECC to slot A. Slot A stays as the stock
  copy. A paired raw capture of mtd4 (0 bad blocks) is at
  ../xz-vault/unit/xz-1/flash/20261119-loader-install-before/mtd4.raw (sha256 `daf9f665…`), so
  slot B can be restored.
- **Installed B (6466dfd8) is TFTP-only.** `xz_boot_policy_init` sets a bootcmd
  of DHCP + `xdj/boot.itb` + `bootm #conf-xz`, otherwise `reset` (back to A).
  B has no NAND boot path today; the emulator slot cases type `nand read` at
  B's console with a host-known size. Booting slot B on the unit needs a new B.
- **A bounded writer exists.** xs's loader installer stages exact erase blocks,
  writes with recovery's `mtd-block-write v1` (stops at the first error, never
  relocates), and verifies raw and ECC readback after each block. Kernel_b is
  a simpler case of the same writer: no FCB, no shared metadata.

Decided by the owner, 2026-11-21: recovery FIT first; boot order TFTP, then slot B,
then reset to A.

## Payload

| FIT | Bytes | Erase blocks of 80 | Bad-block reserve |
|---|---:|---:|---|
| recovery (af718bc9) | 4,168,744 | 32 | 48 blocks |
| diagnostic (recovery root) | 6,268,764 | 48 | 32 blocks |
| utility (a6b8afad line) | ≈10,400,000 | 80 | **none**: under one block left |

Recommendation: **recovery first.** It proves the writer, the slot reader and
the boot policy with a large reserve. A NAND-resident recovery is also what the
loader-A step needs: a way back that does not need the network. The utility
image needs about 1.5 MB trimmed (to the proposed 9 MiB / 72-block cap) before
it belongs in a slot.

## Step 1 work: loader B gains a slot reader (this repo)

1. **Slot reader** (`xzslot <addr>` in `board/pioneerdj/xdj_xz/boot.c`). It
   reads kernel_b's good blocks only inside 0xf00000–0x1900000, never crossing
   into rootfs. It requires an FDT magic and a `totalsize` within the slot's good
   capacity in the first good page, then reads exactly that many bytes to
   0x18000000. Errors: -ENOENT (no FIT), -EFBIG (too big), -EIO (uncorrectable).
2. **Boot policy:** TFTP first, then slot B, then `reset` to A. With
   xdj/boot.itb withdrawn (`xs select --clear xdj/boot.itb`: the fetch fails at
   once) or no network (60 s DHCP bound), B boots the slot with
   `bootm 18000000#conf-xz` under `verify yes`. `xz_source=nand-b`, so
   `ft_board_setup` appends `xzii.source=nand-b`. The watchdog and the
   reset-to-A path are unchanged.
3. **Emulator cases** (recovery suite; ROM reset, no typed commands): these are
   `auto-slot-b`, `auto-slot-b-bad-block`, `auto-slot-b-corrupt`,
   `auto-slot-b-oversize` and `auto-tftp-first`, and the existing `auto-*`
   cases now cover the empty slot. [testing.md](testing.md) describes them.
   The diagnostic slot-a/slot-b console cases stay as low-level reader checks.
   Then one full three-suite campaign.
4. **Install the new B** through the existing qualified loader route
   (`xs bootloader install`). This is covered by the current authorization.

## Step 1 work: the slot package and the one writer

Agreed with xzii-services: there is one declared-bytes writer, not two.
- **xzboot owns the NAND format:** `xzboot slot-package` (xzboot/slot.py) binds
  an `xs bootloader capture` (boot, env, kernel_a, kernel_b; each read twice). It
  writes kernel_b-before.raw and kernel_b-after.raw (the whole slot, mainline raw
  layout), slot-ecc.bin (the ECC view the slot must read back as) and a
  schema-3 "nand-slot" manifest with ascending block actions. An install puts
  the FIT and then erased pages to the slot's end, so no stock remnant is left,
  and needs at least one spare erase block. `--restore` makes a package whose
  after is a whole-slot capture (the 2026-11-19 stock copy) and checks the
  uImage CRCs.
- **xs owns the writer:** `xs kernel install b PACKAGE` / `xs kernel restore b
  PACKAGE` from recovery, using the same writer as the loader package. It checks
  the package against itself and the partition by its sysfs name, size, erase
  size, 0 bad blocks and writable flag; kernel_a, env and rootfs are refused by
  construction. It stages and hashes every block, then mtd-block-write block by
  block with a raw read-back, then an ECC read-back against slot-ecc.bin with
  ecc_failures unchanged. It saves before/after, resumes on the same rules, and
  checks mtd0, mtd2 and mtd3 byte-identical before and after.

**Qualification in the emulator (recovery suite):** run the real
`xs kernel install` against recovery in QEMU, then a secondary restart into B
with the TFTP name cleared, then confirm Linux from slot B. Cut and fail cases:
cut at the erase, program and last-program steps of the first, middle and last
blocks; an injected erase/program failure; then a resume and a restore. Cases
hold loader A, the boot region, the environment and kernel_a byte-identical
throughout.

## Done on the unit (2026-11-22)

Through xs main 65a3c8e's declared-bytes writer, each package bound to a fresh
`xs bootloader capture` (../xz-vault/unit/xz-1/flash/20261122-switchover-capture-{1,2,3}):

1. **Loader B (copy 2)** = build 386283b6 (`unit/loader-copy2-386283b6`, 8 steps;
   boot region 9476b7d7 → 2da3a2c4). Warm secondary restart: B booted
   recovery-7.3.4-fit-4a53a99f715f by TFTP.
2. **Kernel slot B** = recovery-7.3.4-fit-4a53a99f715f (`unit/slot-b-4a53a99f715f`,
   34 blocks; kernel_b daf9f665 → ed33a047). One attempt refused first: raw reads of
   the stock copy's marginal cells varied between the plan's read and the
   write's, so the "unchanged since preflight" check failed with nothing written.
   The retry completed. With xdj/boot.itb cleared, B booted it from NAND
   (`xzii.source=nand-b`).
3. **Loader A (copy 1)** = the same build 386283b6 (`unit/loader-copy1-386283b6`,
   12 steps: FCBs redirected to copy 2, firmware, final FCBs; boot region
   2da3a2c4 → b7ccefe2). A primary (normal) restart booted slot B with no TFTP
   file; stock A would have fetched its legacy image. A cold power-on with the
   network cable out booted slot-B recovery (the owner).

The environment (5e3f27a5) and kernel slot A (stock uImage, 17747c80) were
unchanged after every write. The unit then returned to the utility image by TFTP.

**What the loader hands a kernel now:** both copies are the same modern U-Boot,
FIT-only (no legacy images, no ATAGs). bootm `#conf-xz` passes the FIT's tree
in r2: /chosen/bootargs from the tree plus `xzii.source=tftp|nand-b|nand-a`,
linux,initrd-start/end, /memory, local-mac-address on the ethernet0 alias's node,
/bootstage, and the simple-framebuffer node completed when the panel is lit.
WDOG1 runs for 60 s from the jump. Primary and secondary entry differ only in
failure handling (primary stops at the console).

**Restoring stock:** stock A's bytes are in capture-1 and capture-3 (boot.raw)
and in the 2026-11-19 baseline. The stock kernel_b is in capture-1
(kernel_b.raw, daf9f665) and in the 2026-11-19 mtd4.raw. Put back with `xzboot
boot-package --copy 1 --restore <capture>/boot.raw` and `xzboot slot-package
--slot b --restore <capture>/kernel_b.raw`, bound to a fresh capture and written
by `xs bootloader|kernel restore`, each on the owner's word. With stock A restored,
power-on reaches stock again; its recovery route needs a legacy image that xzii
no longer builds (the store's recovery-stock key af718bc9 remains).

## Open (not blocking)

- USB serial download (imx_usb/uuu) as a last-resort route is unmodeled and
  untested; with both copies modern, recovery is TFTP, then slot B.
- Kernel slot A still holds the stock uImage, which nothing boots. It could hold
  a second FIT.
