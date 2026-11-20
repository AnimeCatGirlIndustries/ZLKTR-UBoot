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
backlight hold from B through imx-drm's takeover into the deck view. On xz-emu's
IPU model (7ce377d and later) every B prompt must come up lit and scanning
channel 23; the picture itself and PWM1 are not modelled yet.
The mixed-loader case selects modern B through the real ROM register, boots
TFTP Linux, and returns to stock A through Linux reboot and a separate cold start.
It proves the stock loader prompt, not the stock application. Preparing the
mixed layout is persistent; [delivery](delivery.md) records that boundary.
The utility suite also proves normal Linux 7.3.4 supervisor/deck startup through
native FEC/TFTP, with SSH, MCU checks and an advancing 800×480 emulated display.
Both its running guest and a fresh cold start preserve the prepared NAND exactly.

| Work | Evidence needed |
|---|---|
| Physical FIT startup | Recovery and utility FITs boot through B by its own name, `xdj/boot.itb`. Which hub/timeout change was decisive needs console or equivalent evidence |
| Loader recovery | Header fallback works; body-copy failure enters ROM downloader. Automatic secondary body-copy recovery, broader DBBT/media faults and physical USB transport remain open |
| Physical secondary entry | B recovery FIT identity, consumed selector and post-boot boot/environment equality verified; a physical cold return remains separate |
| NAND kernel persistence | Production slot-end enforcement, bad-block reserve, restore-qualified raw/OOB capture, durable A/B success/retry state and kernel-slot interruption tests |
| Physical network | B-attributable recovery FIT startup verified after hub initialization and timeout changes. Hub transaction results, link-wait duration and electrical margins remain unmeasured; the emulator has no MDIO hub peer |
| Physical entry/DDR | Accessible recovery, exact entry state, cold-start calibration, temperature and sustained memory tests; resolve U-Boot's rev1.3 banner against the captured rev1.5 identity |
| Display | Handover verified on the unit (frame held, takeover reset 9.1 ms, backlight steady at 159 once the supervisor stopped writing it). Emulator: lit path and IPU state required on xz-emu's IPU model. Remaining: emulated picture and PWM1, optical timing |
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

