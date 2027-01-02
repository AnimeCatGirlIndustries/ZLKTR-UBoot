"""The run file: everything a test run uses, named in one TOML and checked before it starts.

No code holds a default path to a capture, a sibling checkout or a package. A run file
names them; `--run FILE` selects it (default runs/default.toml). Paths are relative to
the repository root unless absolute. Every file entry carries its sha256, and a missing
or changed file is an error before anything starts. The result records the file and what
it resolved to.

    [tools]            emulator, services: project checkouts or pinned copies
    [loader]           build: the loader build directory under test
    [captures.NAME]    path, sha256: rom, boot_template, release_chip
    [stores]           kernel, root: the kernel and root stores (directories keyed by id)
    [images.NAME]      profile, target, kernel (store key), variant, tree (device tree file),
                       root (store key; none for an image that mounts its root from flash).
                       The spec xs packages from is generated from these and the stores'
                       manifests, in build/specs.
"""
import json
import tomllib
from pathlib import Path

from . import emulator, services
from .contract import ROOT, build_store, require, sha256

DEFAULT = ROOT / "runs/default.toml"
TOOLS = ("emulator", "services")
CAPTURES = ("rom", "boot_template", "release_chip")
# Named only by a private run file: a whole-chip snapshot of the unit, which holds its identity.
OPTIONAL = ("unit_chip",)


def resolve(text):
    """A run-file path: $ZLKTR_BUILD_DIR/... in the build store, else absolute or from the repository root."""
    path = build_store() / text.removeprefix("$ZLKTR_BUILD_DIR/") if text.startswith("$ZLKTR_BUILD_DIR/") else Path(text)
    return (path if path.is_absolute() else ROOT / path).resolve()


class Run:
    def __init__(self, path):
        self.path = Path(path).resolve()
        if not self.path.is_file():
            raise ValueError(f"no run file at {self.path}; copy runs/default.toml and name your inputs")
        data = tomllib.loads(self.path.read_text())
        unknown = set(data) - {"tools", "loader", "captures", "images", "stores", "rollout"}
        require(not unknown, f"unknown run file sections: {sorted(unknown)}")
        self.tools = {name: resolve(data["tools"][name]) for name in TOOLS}
        self.build = resolve(data["loader"]["build"])
        # Erase blocks the unit has marked bad. A snapshot pads them with blank cells, which
        # would read as good, empty blocks; a case marks them bad in its copy.
        self.captures, self.record, self.bad_blocks = {}, {}, []
        for name in CAPTURES + tuple(n for n in OPTIONAL if n in data["captures"]):
            entry = data["captures"][name]
            self.captures[name] = resolve(entry["path"])
            self.record[name] = entry["sha256"]
            self.bad_blocks += entry.get("bad_blocks", [])
        self.stores = {name: resolve(data["stores"][name]) for name in ("kernel", "root")}
        self.images = data.get("images", {})
        rollout = data["rollout"]
        # What the unit holds now, which every write starts from: its published loader, and its system volume.
        # `present_second` is copy 2's loader where it is another than copy 1's.
        self.present_build = resolve(rollout["present"])
        self.present_second = resolve(rollout.get("present_second", rollout["present"]))
        self.installed_system_volume = self.stores["root"] / rollout["installed_system_volume"]
        # The system volume the rollout writes and the release boots.
        self.system_volume = self.stores["root"] / rollout["system_volume"]

    def check(self):
        """Every tool directory present, every capture present with its recorded hash."""
        for name, path in self.tools.items():
            if not path.is_dir():
                raise ValueError(f"run file {self.path.name}: {name} not found at {path}")
        for build in (self.present_build, self.present_second):
            if not (build / "u-boot-dtb.imx").is_file():
                raise ValueError(f"run file {self.path.name}: the present loader is not published at {build}")
        for name, path in self.captures.items():
            if not path.is_file():
                raise ValueError(f"run file {self.path.name}: capture {name} not found at {path}")
            require(sha256(path) == self.record[name], f"run file {self.path.name}: capture {name} differs from its sha256")
        require(self.captures["rom"].stat().st_size == 0x18000, "expected 96 KiB ROM capture")
        for name, path in self.stores.items():
            if not path.is_dir():
                raise ValueError(f"run file {self.path.name}: {name} store not found at {path}")
        for volume in (self.system_volume, self.installed_system_volume):
            if not (volume / "manifest.json").is_file():
                raise ValueError(f"run file {self.path.name}: system volume {volume.name[:12]} is not in the root store")
        for name in self.images:
            self.image(name)
        return self

    def image(self, name):
        """The spec file of a named image: generated from its store keys."""
        require(name in self.images, f"run file {self.path.name} names no '{name}' image")
        entry = self.images[name]
        unknown = set(entry) - {"profile", "target", "kernel", "variant", "tree", "root"}
        require(not unknown, f"image {name}: unknown keys {sorted(unknown)}")
        kernel = self.stores["kernel"] / entry["kernel"]
        if not (kernel / "manifest.json").is_file():
            raise ValueError(f"image {name}: kernel {entry['kernel'][:12]} is not in the kernel store")
        variant = entry["variant"]
        hashes = {a["path"]: a["sha256"] for a in json.loads((kernel / "manifest.json").read_text())["variants"][variant]["artifacts"]}
        files = dict(kernel=f"{variant}/zImage", dtb=f"{variant}/{entry['tree']}", system_map=f"{variant}/System.map")
        for role, file in files.items():
            require(file in hashes, f"image {name}: kernel {entry['kernel'][:12]} has no {file}")
        inputs = {role: (kernel / file, hashes[file]) for role, file in files.items()}
        source = f"kernel store key {entry['kernel'][:12]}, {variant} variant, {entry['tree']}"
        if entry.get("root"):
            root = self.stores["root"] / entry["root"]
            if not (root / "manifest.json").is_file():
                raise ValueError(f"image {name}: root {entry['root'][:12]} is not in the root store")
            manifest = json.loads((root / "manifest.json").read_text())
            require(manifest["sha256"] == entry["root"], f"image {name}: root store entry differs from its key")
            inputs["initrd"] = (root / manifest["image"], manifest["sha256"])
            source += f"; root store key {entry['root'][:12]} ({manifest['kind']})"
        else:
            source += "; no ramdisk (the kernel mounts its root from flash)"
        release = (kernel / variant / "version.txt").read_text().strip()
        text = (f'schema = 2\nprofile = "{entry["profile"]}"\ntarget = "{entry["target"]}"\nkernel_release = "{release}"\n'
                f'provenance = "Generated from run-file store keys: {source}."\n')
        for role in ("kernel", "dtb", "initrd", "system_map"):
            if role in inputs:
                text += f'\n[inputs.{role}]\npath = "{inputs[role][0]}"\nsha256 = "{inputs[role][1]}"\n'
        out = ROOT / "build/specs" / f"{name}.toml"
        out.parent.mkdir(parents=True, exist_ok=True)
        if not out.is_file() or out.read_text() != text:
            out.write_text(text)
        return out

    def select(self):
        """The emulator and services projects this process uses."""
        emulator.PROJECT, services.PROJECT = self.tools["emulator"], self.tools["services"]

    def report(self):
        return dict(file=str(self.path), sha256=sha256(self.path), build=str(self.build), present_build=str(self.present_build), present_second=str(self.present_second),
                    system_volume=str(self.system_volume), installed_system_volume=str(self.installed_system_volume),
                    tools={name: str(path) for name, path in self.tools.items()},
                    captures={name: dict(path=str(path), sha256=self.record[name]) for name, path in self.captures.items()},
                    stores={name: str(path) for name, path in self.stores.items()}, images=self.images)
