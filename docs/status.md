# Current status and remaining work

Modern loader B boots the recovery FIT on the physical controller. SSH verifies
Linux 7.3.4, image `4a53a99f715f`, the recovery profile, supervisor PID 1,
`u-boot,bootconf = conf-xz` and `xzii.source=tftp`. A read-only check after that
boot confirms the whole boot partition and environment match the installed
LAN-hub build's expected bytes, including protected loader A and DBBT. The
secondary selector is clear. The server currently selects legacy recovery for
stock A's next boot; this does not change the running recovery FIT.

The successful third secondary trial adds stock LAN-hub initialization and
longer network limits. The first two trials returned to stock UI, while stock
legacy recovery booted the same recovery kernel and initramfs. Boot/environment
captures before the update show those trials left both regions unchanged. The
combined LAN-hub and timeout change resolves the observed recovery FIT failure;
without a console trace, the contribution of each change is not isolated.

Emulator-qualified (2026-11-22, not installed on the unit): this build of B
boots TFTP, then kernel slot B, then slot A. It stops at its console after
failing when entered as primary, or when the ROM fell back from an unusable copy
1. Both kernel slots and both loader copies can be written by declared bytes:
`xzboot slot-package` and `boot-package`, through xs's one writer. That includes
a power cut or write failure at every step, resume, and byte-exact restore of
the stock copies. Loader A is written while every FCB points at copy 2. The plan
and the remaining unit steps (reinstall B, then each slot or copy write, each on
the owner's word and a new AGENTS.md authorization) are in
[kernel-slot-b.md](kernel-slot-b.md).

On the unit since 2026-11-22 (the owner's word, AGENTS.md): both loader copies hold
this build (boot region b7ccefe2), and kernel slot B holds the recovery FIT
recovery-7.3.4-fit-4a53a99f715f (kernel_b ed33a047). Kernel slot A still holds
the stock uImage. Power-on enters modern A: TFTP, then slot B. A cold start with
the network cable out booted slot-B recovery. Stock A and the stock kernel_b
are kept in ../xz-vault/unit/xz-1/flash/20261122-switchover-capture-1 and -3 for restore.

Network boot on the unit fell back to slot B intermittently from 2026-11-25: no
read request reached the server. Its ARP timing, measured from the unit (Linux, ten
tries), was at most 5.6 ms, so the loader's single 1 s ARP try was missing transients
(link-up, or a stale mapping after an image with a random MAC). The next build gives
ARP five tries; it is not on the unit yet (installing it needs the owner's word). That
build also publishes `contract.json` (the loader's facts for xs), is proven to boot a
kernel+DTB FIT with no ramdisk that mounts its root from flash (release suite), and has
an A-first variant (`--slot-order ab`, suite recovery-ab) for when a release kernel is
in slot A. The boot count with fallback to recovery is deferred (the owner, 2026-11-30).

The [secondary delivery](secondary-trial.md) describes the bounded installer,
named restart and unattended FIT policy. Current physical state, readback and
authorization have one machine-readable home in
[arming-readiness.json](../reference/arming-readiness.json). The authoritative
full-suite record is [validation.json](../reference/validation.json); its
source/build hashes must match before reusing a result. The separate
[hardware audit](../reference/hardware-audit.json) is a dated read-only capture.

The modern loader runs through captured ROM and NAND, and boots a FIT through
NAND or TFTP. The full xzii board description is imported. Packaging is reproducible
and driven by explicit specs. The display implementation prepares an 800×480
magenta frame and hands it to Linux as a simple-framebuffer with IPU, LDB and
backlight still running ([display](display.md)). On the unit the frame and
backlight hold from B through imx-drm's takeover into the deck view. On xz-emu
every B prompt must come up lit with an all-magenta picture of channel 23.
The mixed-loader case selects modern B through the real ROM register, boots
TFTP Linux, and returns to stock A through Linux reboot and a separate cold start.
It proves the stock loader prompt, not the stock application. Preparing the
mixed layout is persistent; [delivery](delivery.md) records that boundary.
The utility suite proves the loader fetches, verifies and starts the utility image and
that its kernel reaches init. The image's own behaviour (deck, display takeover,
microcontroller links) is tested by its own projects ([testing](testing.md)).

2026-12-05, on the unit (reported by the kernel project): loader 386283b6 hands the
panel over lit with a framebuffer; the kernel kept it until its first mode set and took
it over at 1.77 s. The UBI partition is laid out and the utility image uses its volumes.
Next for the loader, on the owner's word and after the display and power-controller
work: the cut-over in [cutover](cutover.md): the A-first build on the kernel's current
board tree (d97de2ab-ab, with the board's pad pulls and the backlight's single enable
edge, [device-tree](device-tree.md)) in both copies, recovery in kernel_b and the release
FIT in kernel_a, all on kernel key 06ff7cae. That whole path, and the way back, is
rehearsed in the emulator from the unit's own flash (`rollout`). The loader does not drive the microcontroller links, the
mute line, the DSP's reset or any audio clock: it has no SPI, I2C or audio code.

| Work | Evidence needed |
|---|---|
| Physical FIT startup | Recovery and utility FITs boot through B by its own name, `xdj/boot.itb`. Which hub/timeout change was decisive needs console or equivalent evidence |
| Loader recovery | Header fallback works; body-copy failure enters ROM downloader. Automatic secondary body-copy recovery, broader DBBT/media faults and physical USB transport remain open |
| Physical secondary entry | B recovery FIT identity, consumed selector and post-boot boot/environment equality verified; a physical cold return remains separate |
| NAND kernel persistence | Production slot-end enforcement, bad-block reserve, restore-qualified raw/OOB capture, durable A/B success/retry state and kernel-slot interruption tests. The stock 10 MiB kernel_a/kernel_b slots no longer hold the utility FIT with a bad-block reserve (10.40 MB); a larger slot means repartitioning (owner's decision). TFTP has no such limit: initrd window 32 MiB, FIT up to ramoops |
| Physical network | B-attributable recovery FIT startup verified after hub initialization and timeout changes. Hub transaction results, link-wait duration and electrical margins remain unmeasured; the emulator has no MDIO hub peer |
| Physical entry/DDR | B runs Pioneer's MMDC calibration in its plugin every boot, but does not report the result. Plan: (1) B prints the calibrated registers (write leveling, DQS gating, read/write delay) and adds them to /bootstage; (2) compare across cold and warm starts and against stock A's printed values; (3) a sustained Linux memory test; (4) delay sweeps through USB recovery only if 1-3 show drift. Also resolve U-Boot's rev1.3 banner against the captured rev1.5 identity |
| Display | Handover verified on the unit across six kernels (frame held, takeover reset 8.3-9.9 ms, backlight 159). Emulator: lit path, magenta picture and the takeover required. PWM1: B and Linux both write 846 of 1320 counts at level 159 (20 us period, 66 MHz); the earlier "845" was an estimate, not a reading. Remaining: optical timing |
| Startup time | Independent stage markers and matched cold-boot/optical baseline; emulator wall time is not hardware boot latency |

No image-size saving or startup improvement is inferred from feature switches.
Capture power, DDR/U-Boot entry, first visible frame, load completion, kernel
entry and xzii readiness separately. Use matched artifacts and keep SSH/readiness
probes until after the timing capture window.

## Kernel integration candidates

Prioritize normal startup with explicit DT/bootargs. The display handoff is
in place: B fills the kernel tree's disabled `/chosen/framebuffer` node and
reserves the frame; the kernel keeps PLL5, IPU and LDB running and simpledrm
serves until imx-drm binds. The kernel project's recovery and recovery-stock kernels enable
pstore/ramoops at 0x4d000000 (1 MiB); B reserves the same range in its control
tree and its emulator check keeps U-Boot below it. Whether RAM survives the
watchdog/warm reset and DDR re-initialization on the unit is still unmeasured; the
first pstore read after a reset is that measurement. Signed FIT configurations require a key policy and
U-Boot enforcement; current hashes only detect corruption. A/B success reporting
belongs to the boot policy and xzii supervisor. These, except pstore, are proposed
integrations, not enabled features. Four CPUs, native i.MX display and Etnaviv are already
enabled in xzii's kernel configuration.

Compression comparisons are independent of replacing U-Boot. Measure storage
plus decompression and preserve NAND reserve. Any modern-only kernel profile
that drops ATAG/appended-DTB compatibility must keep the stock recovery contract
explicit; do not change the diagnostic input identity silently.

