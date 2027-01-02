# Working in xz-uboot

Start with README.md, docs/architecture.md, docs/toolchain.md and docs/status.md.
Work on a branch and push tested commits. Write a failing host case before
a behavior change. Use generated fixtures in host tests. Keep the affected
contract and its checks current. Run only the affected cases while iterating.

- One interface: `uv run xzboot`. New reusable Python functionality belongs in
  `xzboot/`, with a command in `cli.py` only when it needs a public entrypoint.
  Do not add parallel packaging scripts or a second project build frontend.
- One boot package: a FIT containing the kernel, Linux DTB and initramfs, or just
  the kernel and DTB for a release that mounts its root from flash. The run file
  (`runs/default.toml`) names each image by its kernel and root store keys; the
  command line is in the kernel project's tree (/chosen/bootargs). Do not infer a
  profile from filenames or substitute an old artifact for a missing one.
- New U-Boot is FIT-only, and so is the shared packager: both loader copies on the
  unit are modern, so nothing needs a legacy image. Emulator cases reach recovery
  through the loader's own DHCP/TFTP of xdj/boot.itb. Every chip is made by
  `xzboot/chip.py`; a case adds only what it is about.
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
  in the same change. U-Boot's own files change only as
  `reference/upstream-delta.json` records. `vendor/ddr/` is two files of the unit's
  open-source release, as released: never edit them.
- Unit writes and restarts: an update is made on the owner's one go, given in the session that
  runs it, for a printed plan: every write in order with its image's hash, every save and where
  it is kept, every restart, and the rehearsal that passed: the same published loader, and the
  kernel and roots by store key in the same run file, over what the unit holds. For a plan that writes
  loader copy 2, the rehearsal is `rollout`, `loader-install` and `kernel-install`; for one that writes
  copy 1 alone, `rollout-loader`, `loader-a-install`, `loader-a-cut` and `loader-a-states`. The go covers the plan's writes
  and restarts and nothing else: another image or order, going on after a step that did not end as the
  plan says, and going back each need a new go. A write or restart outside such a plan is made on
  the owner's word for that step and that image, given in the session that makes it. A peer's relay
  is neither. The way is [docs/cutover.md](docs/cutover.md): a fresh
  capture, the install package and its restore package (made before the write, by
  `--after`), kept with the unit's records, the writer's plan, the write, then its check. From before
  the first restart through the last: headphones off, the level down. The environment (the unit's
  identity) is never written.
- Everything the unit runs is emulator-qualified first on the same bytes: the loader
  published from a committed build, the kernel and roots by store key in the run file.
- Start machines only through the emulator project's command (`zlktr-emu boot`, in
  ../xz-emu), with `zlktr-emu status` and the host's load looked at first: nothing else
  limits how many run. Do not edit sibling checkouts or duplicate their device models. The board tree's source
  is the kernel project (../xz-linux).
- Use uv for Python and call the sibling `xs` executable directly.
- Run `xzboot check` on a built loader. Run the ROM suite for boot/image/runner changes. A targeted
  case is useful while debugging; current full-suite evidence needs all cases.
- Keep captured device contents under ignored `unit/`, large temporary files
  under this volume's `.tmp/`, and outputs under `build/`. Remove disposable
  investigation scripts after their useful behavior is integrated.
- What is kept but never checked in (vendor manuals, source releases and firmware, the unit's identity and flash backups, raw captures and logs from sittings) is kept outside every repository, and no document names where. A finding needed for development is written here in full: what was read or measured, the numbers and results, the builds it was on, the date and who took it. Never an identity value. The test inputs taken from the unit (its boot ROM and flash captures) are copied under ignored `unit/captures/` and named in the run file by hash.

