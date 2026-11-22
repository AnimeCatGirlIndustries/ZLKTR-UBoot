# Kernel slots and loader copies: switch-over plan

Status (2026-11-21): B's slot reader and policy, the slot package and xs's writer
(services 9031c65) pass their targeted emulator cases, including `kernel-faults`.
The full three-suite campaign and every unit step are still to come.
**No NAND write is authorized by this document.** AGENTS.md
still requires preserving loader A and both kernel slots. Each write step below
names the authorization it needs. The constraints it builds on are in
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
  unit/research/20261119-loader-nand-before/mtd4.raw (sha256 `daf9f665…`), so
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

## Step 2: on the unit

Each step needs the owner's approval; NAND writes persist at once.
1. `xs bootloader capture` (boot, env, kernel_a, kernel_b); compare kernel_a/b with the 2026-11-19 baseline, then build both slot packages against it.
2. Install the new B (current authorization; restart approved separately).
3. `xs kernel install b recovery-…` (**new authorization: write kernel_b only**).
4. `xs select --clear xdj/boot.itb`, then arm and restart into B. Expect "started by
   nand-b" and the recovery FIT's image id. Then a utility TFTP boot to confirm
   TFTP still takes priority.
5. Power-cycle check: A boots stock exactly as before (slot A untouched).

Proposed AGENTS.md amendment, for the owner's wording/approval:
> The user authorizes writing kernel slot B (mtd4, 0xf00000, 10 MiB) through
> the emulator-qualified `xs kernel install`, with its captured stock contents
> kept for restore. Loader A, kernel slot A, the environment and all other
> regions remain preserved.

## Step 3: replacing loader A (later; outline only)

Prerequisites before any proposal:
- B boots standalone from slot B on hardware, through power-loss-safe states.
- **Recovery without A.** Today, a power cycle → stock A is the recovery
  route. Once A is modern, the route becomes copy-2 header fallback (tested),
  then body-copy fallback (open: the plugin enters the downloader on body
  failure) and USB serial download (unmodeled in the emulator, untested on the
  unit). Bring up an imx_usb/uuu route on the bench before A changes.
- **The volatile selector inverts.** A modern A must decide between stock
  behaviour and the network/slot policy without SRC_GPR10[30]. Two identical
  copies mean the copy-2 fallback no longer offers a different loader.
- **The writer reuses the B installer pattern** (copy 1 at 0x100000 plus the
  FCB primary count), with the same cut/fail matrix at 0x100000 and the FCB pages.
- The stock A bytes (sha256 `3ac541e6…`) stay in the capture for restore. The
  restore itself must be qualified before A is overwritten.
