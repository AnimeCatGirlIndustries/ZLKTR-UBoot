# Working in xz-uboot

Read README.md, docs/toolchain.md, docs/delivery.md and docs/status.md first.

- One interface: `uv run xzboot`. New reusable Python functionality belongs in
  `xzboot/`, with a command in `cli.py` only when it needs a public entrypoint.
  Do not add parallel packaging scripts or a second project build frontend.
- One boot package: a FIT containing the kernel, Linux DTB and initramfs, or just
  the kernel and DTB for a release that mounts its root from flash. Input
  paths and hashes belong in a TOML spec, and the command line in the kernel
  project's tree (/chosen/bootargs); do not infer a profile from
  filenames or silently substitute old test artifacts for a utility build.
- New U-Boot is FIT-only, and so is the shared packager: both loader copies on the
  unit are modern, so nothing needs a legacy image. Emulator cases reach recovery
  through a modern loader's own DHCP/TFTP of xdj/boot.itb (from stock A's prompt, by
  the ROM's secondary selection).
- Emulator tests start at captured ROM reset. Firmware is in NAND. Kernel data
  must arrive through the delivery mechanism being tested. No entry trampolines,
  debugger function replacements or guest-code patches to make a test pass.
  Explicit fault injection tests are named and preserve their original input.
- Keep the full board tree synchronized through `xzboot import-tree`; U-Boot
  differences live in the companion `imx6q-xdj-xz-u-boot.dtsi`. Check the pin and
  compiled tree, not just the file's existence. Presence is not driver support.
- Maintain one authoritative home for each fact. Current evidence is
  `reference/validation.json`, with source/build hashes; old ignored build output
  is not the current design. Remove replaced local code, tests and instructions
  in the same change. Vendor/upstream source history is immutable provenance.
- The user authorizes loading recovery, then writing loader B and selecting it
  for the next warm boot after emulator qualification of the writer and handoff.
  Preserve loader A, environment, kernel slots and all other regions. The USB
  disk is disconnected and its unsaved contents may be discarded for this load.
  This does not authorize unrelated flash writes or power cycles. Local tests
  must qualify the actual delivery path before physical use. NAND writes persist
  immediately; arming must be distinguished from executing a restart.
- 2026-11-22, the owner ("yes to all 3"): in order, each verified before the next,
  through the emulator-qualified declared-bytes writer (xs main 65a3c8e) with
  packages bound to a fresh capture: (1) reinstall loader B (copy 2) with the
  current build; (2) write kernel slot B (kernel_b) with the recovery FIT
  recovery-7.3.4-fit-4a53a99f715f; (3) write modern U-Boot into loader copy 1
  (loader A), FCBs redirected to copy 2 during the write. Stock A's bytes and the
  stock kernel_b stay captured for restore. Kernel slot A, the environment and
  all other regions remain preserved. Each restart still needs the owner's word.
- Start machines only through the emulator project's command (`xz-emu boot`, in
  ../xz-emu), which takes the shared emulator lease; honor lease refusals. Do not
  edit sibling checkouts or duplicate their device models. The board tree's source
  is the kernel project (../xz-linux).
- Use uv for Python and call the sibling `xs` executable directly for leases.
- Run `xzboot check`; run the ROM suite for boot/image/runner changes. A targeted
  case is useful while debugging; current full-suite evidence needs all cases.
- Keep captured device contents under ignored `unit/`, large temporary files
  under this volume's `.tmp/`, and outputs under `build/`. Remove disposable
  investigation scripts after their useful behavior is integrated.
- What is kept but never checked in (vendor manuals and firmware, the unit's identity and flash backups, captures and logs from sittings) is in `../xz-vault`, organized and indexed by its own `README.md`. A document here points to a file there by path and says what it shows; it never quotes an identity value. Evidence for a finding goes there, the finding itself is written here.

