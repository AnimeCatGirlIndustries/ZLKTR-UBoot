"""contract.json: this loader's facts, published in its build for xs to read instead of restating.

Every value comes from xzboot's own source (contract.py, nand.py) and is checked against
the compiled loader before it is written: the strings in u-boot.bin, the compiled board
tree's partitions, the board source's constants and .config. A mismatch refuses the build.
Bump SCHEMA when a field's meaning changes.
"""
import json
import os
import re
from pathlib import Path

from .contract import FDT, FIT, INITRD, KERNEL, RAM_END, RAM_START, ROOT, SCRATCH, PAGE, build_store, check_ranges, require, sha256
from .nand import (BCH, BOOT_SIZE, COPY_SIZE, COPY_STARTS, DBBT_PAGES, ERASE, FCB_COUNT_WORDS, FCB_FIELDS,
                   FCB_PAGES, FCB_START_WORD, OOB, RAW_PAGE, SLOTS)

SCHEMA = "xz-uboot.contract/1"
FILE = "contract.json"
BOOT_FILE = "xdj/boot.itb"
FIT_CONFIG = "conf-xz"
BOOTM = f"bootm {FIT:x}#{FIT_CONFIG}"  # how every boot route starts the FIT
# Proven by the release suite (release-tftp: a kernel+fdt FIT mounting its root from flash).
RAMDISK = "optional"
ENV = dict(label="env", offset=0x400000, size=0x100000)
SLOT_LABELS = {"a": "kernel_a", "b": "kernel_b"}
# Load regions as {addr, size}. The zImage decompresses to 0x10008000 below KERNEL;
# bootm_size bounds what bootm may place, the FIT included.
MEMORY = dict(unpack=(0x10008000, KERNEL - 0x10008000), kernel=(KERNEL, FDT - KERNEL), fdt=(FDT, 0x100000),
              ramdisk=(INITRD, SCRATCH - INITRD), scratch=(SCRATCH, 0x40000), fit=(FIT, 0x20000000 - FIT))
BOOTM_SIZE = 0x10000000
# The boot server is not the lease's: it is the station that answers the loader's vendor class
# with a reply giving no address (proxyDHCP), waited for boot_server_wait_ms past the first offer.
NETWORK = dict(link_wait_ms=5000, skip_without_link=True, boot_server="proxydhcp", vendor_class="zlktr.loader",
               boot_server_wait_ms=100, dhcp_window_ms=10000, dhcp_resend_max_ms=4000, arp_timeout_ms=1000, arp_tries=5, tftp_timeout_ms=2000, tftp_timeouts=10, tftp_block_size=1468, tftp_window=16)
BOARD = ROOT / "u-boot/board/pioneerdj/xdj_xz/boot.c"


def defines(text):
    return {name: value.strip() for name, value in re.findall(r"^#define\s+(XZ_\w+)\s+(.+?)\s*$", text, re.M)}


def compose(build, partitions):
    """The contract for the loader in `build`, after checking it against what was compiled."""
    binary = (build / "u-boot.bin").read_bytes()
    config = set((build / ".config").read_text().splitlines())
    source = defines(BOARD.read_text())

    for name, (addr, size) in MEMORY.items():
        require(addr % PAGE == 0 and size > 0, f"bad memory region {name}")
    check_ranges([(name, addr, size) for name, (addr, size) in MEMORY.items()])
    require(MEMORY["fit"][0] + MEMORY["fit"][1] <= RAM_START + BOOTM_SIZE, "FIT region exceeds bootm_size")
    for word, value in (("kernel_addr_r", KERNEL), ("fdt_addr_r", FDT), ("ramdisk_addr_r", INITRD),
                        ("bootm_size", BOOTM_SIZE)):
        require(f"{word}=0x{value:x}\0".encode() in binary, f"compiled environment lacks {word}=0x{value:x}")
    script = f"elif dhcp && xzmark dhcp && tftpboot {FIT:x} {BOOT_FILE} && xzmark tftp; then bootm {FIT:x}#{FIT_CONFIG}".encode()
    require(script in binary, "compiled boot command does not fetch the contract's file into the FIT region")
    # No link on any port of the switch: no network step (the contract's skip_without_link), after
    # the link wait the contract names.
    skip = b'if test "$xz_link" = down; then echo XZ_NETWORK_SKIPPED'
    require((skip in binary) == NETWORK["skip_without_link"], "compiled boot command's no-link skip differs from the contract")
    link_wait = defines((BOARD.parent / "ethernet.c").read_text()).get("XZ_HUB_LINK_MS", "").split()[0]
    require(link_wait == str(NETWORK["link_wait_ms"]), f"board link wait {link_wait} ms differs from the contract's")
    require(source.get("XZ_BOOT_FILE") == f'"{BOOT_FILE}"', "board source boot file differs")

    # The order the compiled boot command tries its sources.
    # After the network the slots come in one of two compiled orders, chosen by how the copy was
    # entered: A then B on a plain start, B then A when a restart named the second copy (recovery).
    def slots(first, second):
        text = "".join(f"setenv xz_source nand-{s}; if xzslot {s} {FIT:x}; then bootm {FIT:x}#{FIT_CONFIG}; fi; " for s in (first, second))
        require(binary.count(text.encode() + b"\0") == 1, f"compiled loader lacks the slot order {first}, {second}")
        return [{"source": "tftp", "file": BOOT_FILE}] + [{"source": f"nand-{s}", "partition": SLOT_LABELS[s]} for s in (first, second)]
    require(b"run xz_slots; echo XZ_SLOT_BOOT_FAILED" in binary, "compiled boot command does not run the entry's slot order")
    order, recovery_order = slots("a", "b"), slots("b", "a")

    for setting in (f"CONFIG_NET_RETRY_COUNT={NETWORK['arp_tries']}", f"CONFIG_ARP_TIMEOUT={NETWORK['arp_timeout_ms']}",
                    f"CONFIG_TFTP_BLOCKSIZE={NETWORK['tftp_block_size']}"):
        require(setting in config, f"compiled configuration lacks {setting}")
    for setting in ("CONFIG_SERVERIP_FROM_PROXYDHCP=y", f"CONFIG_SERVERIP_FROM_PROXYDHCP_DELAY_MS={NETWORK['boot_server_wait_ms']}"):
        require(setting in config, f"compiled configuration lacks {setting}: the boot server would be the lease's")
    require("# CONFIG_BOOTP_SERVERIP is not set" in config and "# CONFIG_BOOTP_PREFER_SERVERIP is not set" in config,
            "compiled configuration keeps a server address over the boot server's answer")
    require(source.get("XZ_BOOT_CLASS") == f'"{NETWORK["vendor_class"]}"', "board source vendor class differs")
    require(f"setenv bootp_vci {NETWORK['vendor_class']};".encode() in binary,
            "compiled boot command does not name the contract's vendor class")
    for word, value in (("bootpretryperiod", NETWORK["dhcp_window_ms"]), ("bootpretransmitperiodmax", NETWORK["dhcp_resend_max_ms"]),
                        ("tftptimeout", NETWORK["tftp_timeout_ms"]),
                        ("tftptimeoutcountmax", NETWORK["tftp_timeouts"]), ("tftpwindowsize", NETWORK["tftp_window"])):
        require(f"setenv {word} {value};".encode() in binary, f"compiled boot command lacks {word} {value}")

    tree = {p["name"]: p for p in partitions}
    require(tree.get("boot", {}).get("offset") == 0 and tree["boot"]["bytes"] == BOOT_SIZE, "tree's boot partition differs")
    require(tree.get(ENV["label"], {}).get("offset") == ENV["offset"] and tree[ENV["label"]]["bytes"] == ENV["size"],
            "tree's env partition differs from the loader's")
    require(int(source["XZ_ENV_START"], 0) == ENV["offset"] and int(source["XZ_ENV_SIZE"], 0) == ENV["size"],
            "board source env range differs")
    slots = {}
    for s, label in SLOT_LABELS.items():
        offset, size = SLOTS[s]
        require(int(source[f"XZ_SLOT_{s.upper()}_START"], 0) == offset and int(source["XZ_SLOT_SIZE"], 0) == size,
                f"board source slot {s} differs")
        require(tree.get(label, {}).get("offset") == offset and tree[label]["bytes"] == size, f"tree's {label} differs")
        slots[s] = dict(label=label, offset=offset, size=size)
    require(int(source["XZ_COPY1_START"], 0) == COPY_STARTS[0], "board source copy 1 start differs")

    return {
        "schema": SCHEMA,
        "boot": dict(file=BOOT_FILE, fit_config=FIT_CONFIG, ramdisk=RAMDISK, order=order, recovery_order=recovery_order,
                     source_word="zlktr.source", build_property="/chosen/zlktr,u-boot-build", network=NETWORK),
        "memory": dict(ram=dict(addr=RAM_START, size=RAM_END - RAM_START), bootm_size=BOOTM_SIZE,
                       **{name: dict(addr=addr, size=size) for name, (addr, size) in MEMORY.items()}),
        "nand": dict(page=PAGE, raw_page=RAW_PAGE, oob=OOB, erase=ERASE, bch=BCH,
                     boot=dict(label="boot", offset=0, size=BOOT_SIZE), env=ENV,
                     fcb_pages=list(FCB_PAGES), dbbt_pages=list(DBBT_PAGES),
                     copies=[dict(start=start, size=COPY_SIZE, first_page=start // PAGE) for start in COPY_STARTS],
                     fcb=dict(fields=[dict(word=w, value=v) for w, v in sorted(FCB_FIELDS.items())],
                              start_word=FCB_START_WORD, count_words=list(FCB_COUNT_WORDS))),
        "slots": slots,
    }


def write(build, build_id):
    """Write build/contract.json; return its manifest entry."""
    from .tree import compiled_leaves, compiled_partitions
    contract = dict(compose(build, compiled_partitions(compiled_leaves(build)[2])), build_id=build_id)
    (build / FILE).write_text(json.dumps(contract, indent=2) + "\n")
    return dict(path=FILE, sha256=sha256(build / FILE))


def binding(build):
    """{build_id, sha256} of a verified build's contract, which every NAND package records."""
    contract = read(build)
    manifest = json.loads((build / "manifest.json").read_text())
    return dict(build_id=contract["build_id"], sha256=manifest["contract"]["sha256"])


def read(build):
    """The published contract of a verified build, recomposed and compared."""
    from .tree import compiled_leaves, compiled_partitions
    manifest = json.loads((build / "manifest.json").read_text())
    entry = manifest.get("contract")
    require(entry and sha256(build / entry["path"]) == entry["sha256"], "build lacks its contract or it changed; rebuild")
    contract = json.loads((build / entry["path"]).read_text())
    expected = dict(compose(build, compiled_partitions(compiled_leaves(build)[2])), build_id=manifest["build_id"])
    require(contract == expected, "contract.json differs from the loader's sources; rebuild")
    return contract


# What xs reads from a published loader, at the same relative paths as in a build directory.
PUBLISHED = ("manifest.json", FILE, "u-boot-dtb.imx", "tools/mkimage", "scripts/dtc/dtc")


def publish(build):
    """Copy a verified, committed build to loader/<build_id>/ in the build store, write-once and read-only."""
    import shutil
    import subprocess
    from .build import content_tree
    from .contract import verify_build
    info = verify_build(ROOT, build)
    manifest = info["manifest"]
    head = subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD:u-boot"], text=True).strip()[:8]
    require(manifest["build_id"].split("-")[0] == head == content_tree(),
            f"build {manifest['build_id']} is not the committed u-boot/ ({head}); commit and rebuild first")
    store = build_store() / "loader"
    destination = store / manifest["build_id"]
    require(not destination.exists(), f"{destination} already published")
    hashes = dict({name: entry["sha256"] for name, entry in manifest["artifacts"].items()}, **{FILE: manifest["contract"]["sha256"]})
    staging = store / f".{manifest['build_id']}.partial"
    if staging.exists():
        shutil.rmtree(staging)
    for name in PUBLISHED:
        (staging / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(build / name, staging / name)
        require(name == "manifest.json" or sha256(staging / name) == hashes[name], f"copied {name} differs from the manifest")
    require(sha256(staging / "manifest.json") == sha256(build / "manifest.json"), "copied manifest differs")
    for path in sorted(staging.rglob("*"), reverse=True):
        path.chmod(0o555 if path.is_dir() or os.access(path, os.X_OK) else 0o444)
    staging.rename(destination)
    destination.chmod(0o555)
    return destination
