"""Import the complete board description from the kernel project (xz-linux); keep boot policy in the companion DTSI."""
import json
import re
import subprocess
from pathlib import Path

from .contract import ROOT, require, sha256

TARGET = ROOT / "u-boot/arch/arm/dts/imx6q-xdj-xz.dts"
PIN = ROOT / "reference/device-tree.json"
# Partitions the loader reads or writes: they must stay where the unit's capture has them.
LOADER_REGIONS = ("boot", "env", "kernel_a", "kernel_b")
# The least time the backlight's PWM trim runs before its enable, in ms: measured on the unit (docs/display.md).
BACKLIGHT_TRIM_GAP_MS = 200
HEADER = '''// SPDX-License-Identifier: GPL-2.0
/* Complete board description from the kernel project (xz-linux); maintained by xzboot import-tree.
 * Provenance: reference/device-tree.json. U-Boot policy: companion -u-boot.dtsi.
 */
'''


def render(source):
    # Keep every definition/directive/pin. Drop prose about the Linux build and
    # stock loader; those instructions do not apply to this U-Boot control tree.
    text = re.sub(r'"(?:\\.|[^"\\])*"|/\*.*?\*/|//[^\n]*',
                  lambda m: m[0] if m[0].startswith('"') else "", source, flags=re.S)
    text = re.sub(r"\n\s*\n(?:\s*\n)+", "\n\n", text)
    return HEADER + text.strip() + "\n"


def inventory(source):
    return dict(overrides=sorted(set(re.findall(r"^&([\w]+)\s*\{", source, re.M))),
                pin_groups=sorted(set(re.findall(r"\b(pinctrl_\w+)\s*:", source))),
                partitions=len(re.findall(r"\bpartition@[0-9a-f]+\s*\{", source)),
                pin_assignments=len(re.findall(r"\bMX6QDL_PAD_\w+", source)))


def import_tree(source):
    source = Path(source).resolve()
    original = source.read_text(); output = render(original)
    require(inventory(original) == inventory(output), "board description changed during import")
    TARGET.write_text(output)
    pin = dict(source=str(Path(source).resolve().relative_to(ROOT.parent)), source_sha256=sha256(source),
               destination=str(TARGET.relative_to(ROOT)), destination_sha256=sha256(TARGET),
               transformation="remove comments only; all board definitions retained", inventory=inventory(output))
    PIN.write_text(json.dumps(pin, indent=2) + "\n")
    print(f"Imported complete board tree: {pin['inventory']}")


def check():
    pin = json.loads(PIN.read_text())
    require(sha256(TARGET) == pin["destination_sha256"], "board tree changed; use import-tree and companion DTSI")
    require(inventory(TARGET.read_text()) == pin["inventory"], "board tree coverage differs")
    source = ROOT.parent / pin["source"]
    require(source.is_file() and sha256(source) == pin["source_sha256"], "kernel project board tree changed; review and run xzboot import-tree")
    require(TARGET.read_text() == render(source.read_text()), "board tree is not the complete imported source")


def compiled_leaves(build):
    """The compiled board DTB, its dts text and its flat leaf nodes: dtc emits pin and
    partition nodes without labels; the source import check covers the hierarchy."""
    dtb = build / "u-boot.dtb"
    text = subprocess.check_output([str(build / "scripts/dtc/dtc"), "-q", "-I", "dtb", "-O", "dts", str(dtb)], text=True)
    return dtb, text, re.findall(r"([\w@,-]+)\s*\{([^{}]*)\};", text)


def compiled_partitions(leaves):
    """NAND partitions of the compiled board tree: the kernel project's table, imported whole."""
    partitions = []
    for name, body in leaves:
        if name.startswith("partition@"):
            label = re.search(r'label\s*=\s*"([^"]+)";', body)
            reg = re.search(r"reg\s*=\s*<([^>]+)>;", body)
            require(label and reg, f"incomplete compiled partition: {name}")
            cells = [int(v, 0) for v in reg[1].split()]
            require(len(cells) == 2 and int(name.split("@")[1], 16) == cells[0], f"invalid partition range: {name}")
            partitions.append(dict(name=label[1], offset=cells[0], bytes=cells[1]))
    return partitions


def check_compiled(build):
    """Check actual DTB pin cells and partitions, independently of source counts."""
    dtb, text, leaves = compiled_leaves(build)
    macros = dict(re.findall(r"^#define\s+(MX6QDL_PAD_\w+)\s+([^\n]+)",
                           (ROOT / "u-boot/dts/upstream/src/arm/nxp/imx/imx6q-pinfunc.h").read_text(), re.M))
    groups = re.findall(r"\b(pinctrl_\w+):\s*(\w+)\s*\{\s*fsl,pins\s*=\s*<([^>]+)>;", TARGET.read_text())
    pin_counts = {}
    for label, name, cells in groups:
        expected = []
        for macro, config in re.findall(r"(MX6QDL_PAD_\w+)\s+(0x[0-9a-fA-F]+)", cells):
            expected.extend(int(v, 0) for v in macros[macro].split())
            expected.append(int(config, 0))
        matches = [body for node, body in leaves if node == name]
        require(len(matches) == 1, f"missing or duplicate compiled pin group: {name}")
        actual = re.search(r"fsl,pins\s*=\s*<([^>]+)>;", matches[0])
        require(actual and [int(v, 0) for v in actual[1].split()] == expected,
                f"compiled pin cells differ: {label}")
        require(expected and len(expected) % 6 == 0, f"invalid six-cell pin binding: {label}")
        pin_counts[label] = len(expected) // 6
    coverage = inventory(TARGET.read_text())
    require(sorted(pin_counts) == coverage["pin_groups"] and sum(pin_counts.values()) == coverage["pin_assignments"],
            "compiled pin coverage is incomplete")
    partitions = compiled_partitions(leaves)
    hardware = json.loads((ROOT / "reference/hardware-audit.json").read_text())["nand"]["partitions"]
    expected = [dict(name=p["name"], offset=int(p["offset"], 0), bytes=p["bytes"]) for p in hardware]
    # The loader's own regions must be the captured unit's; the kernel project owns the rest
    # of the table (it may merge factory regions, e.g. into one UBI partition) but must tile
    # the same span with no gap or overlap.
    ordered = sorted(partitions, key=lambda p: p["offset"])
    for name in LOADER_REGIONS:
        require([p for p in ordered if p["name"] == name] == [p for p in expected if p["name"] == name],
                f"compiled {name} partition differs from captured hardware")
    span = lambda table: (table[0]["offset"], table[-1]["offset"] + table[-1]["bytes"])
    require(span(ordered) == span(expected) and
            all(a["offset"] + a["bytes"] == b["offset"] for a, b in zip(ordered, ordered[1:])),
            "compiled partitions do not tile the captured flash")
    # /chosen's own properties, before any child node (the kernel tree's disabled
    # simple-framebuffer node lives under it).
    chosen = re.findall(r"\n\tchosen\s*\{([^{}]*)", text)
    uart = [body for name, body in leaves if name == "serial@2020000"]
    require(len(chosen) == 1 and "bootargs" not in chosen[0] and "serial@2020000" in chosen[0], "compiled console/bootargs policy differs")
    require(len(uart) == 1 and "bootph-all;" in uart[0], "UART unavailable before relocation")
    # The LED driver's trim runs this long before its enable: measured on the unit (docs/display.md).
    # A cold start lights very bright with less, so a build without it is refused.
    backlight = [body for name, body in leaves if name == "backlight"]
    gap = re.search(r"post-pwm-on-delay-ms\s*=\s*<([^>]+)>;", backlight[0]) if len(backlight) == 1 else None
    require(gap and int(gap[1], 0) >= BACKLIGHT_TRIM_GAP_MS,
            f"compiled backlight node lacks post-pwm-on-delay-ms of at least {BACKLIGHT_TRIM_GAP_MS}")
    # The panel is lit by the board alone, after its picture is scanned: the IPUv3 probe lighting it
    # as scanout starts (the driver's default) put the light before the picture.
    require("# CONFIG_VIDEO_IPUV3_PANEL_BACKLIGHT is not set" in (build / ".config").read_text().splitlines(),
            "the IPUv3 probe would light the panel before the picture: CONFIG_VIDEO_IPUV3_PANEL_BACKLIGHT is on")
    print(f"PASS: compiled board DTB, {sum(pin_counts.values())} exact pad assignments; {len(partitions)} partitions tile the captured flash, loader regions as captured")
    return dict(dtb_sha256=sha256(dtb), pin_groups=pin_counts, partitions=partitions,
                hardware_audit_sha256=sha256(ROOT / "reference/hardware-audit.json"))


def partition(name, build):
    """A partition of a build's compiled tree, by name."""
    return next(p for p in compiled_partitions(compiled_leaves(build)[2]) if p["name"] == name)
