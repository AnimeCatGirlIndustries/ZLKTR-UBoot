"""The suites: each image's cases, and a run of them with what it depended on."""
import json
import time

from . import codec, services
from .contract import ROOT, require, sha256, verify_build
from .diagnostic import ROM_CASES, audio_pads, prompt, rom, start_words
from .emulator import emulator_build, launcher_sources
from .fit import load_spec, verify_package
from .lost_connection import install_lost
from .release import release
from .rollout import rollout
from .tools import flash_state, slot_load
from .unattended import NETWORK_CASES, SLOT_CASES, falls_back, fetched, second_copy, stops
from .writes import STATE_CASES, WRITE_CASES, copy_states, kernel_ecc, write_case

BULK = (".raw", ".pcap", ".bin", ".img", ".itb")

# By the image's profile: its cases in the order a full run takes them, each (args, out, name) -> result.
SUITES = {
    "diagnostic": dict.fromkeys(("slot-a", "slot-ecc-correctable", "slot-ecc-uncorrectable", "fit-components"), prompt) | {"audio-pads": audio_pads} | dict.fromkeys(ROM_CASES, rom),
    # The utility image through the loader: fetched, verified, started, its init run. What the
    # image then does (the deck, the display takeover, loading recovery) is its own projects' test.
    "utility": {"utility-tftp": fetched},
    "recovery": dict.fromkeys(("recovery-tftp", "auto-no-identity", "auto-other-jack"), fetched) | dict.fromkeys(("primary-stop", "hub-no-link"), stops) | {"primary-slot-b": falls_back, "start-words": start_words} |
                dict.fromkeys((*NETWORK_CASES, *SLOT_CASES), second_copy) | dict.fromkeys(STATE_CASES, copy_states) |
                dict.fromkeys(WRITE_CASES, write_case) | {"loader-kernel-ecc": kernel_ecc, "flash-state": flash_state, "slot-load": slot_load, "loader-install-lost": install_lost, "rollout": rollout, "rollout-loader": rollout},
    "release": dict.fromkeys(("release-tftp", "release-slot-a"), release),
}
CASES = tuple(name for cases in SUITES.values() for name in cases)


def depends_on(args):
    """Every input a suite's result depends on, by hash: checked unchanged at its end."""
    emulator = emulator_build()
    ours = sorted((ROOT / "xzboot").glob("*.py")) + sorted((ROOT / "xzboot/codec").glob("*.c"))
    return dict(build_manifest_sha256=sha256(args.build / "manifest.json"),
                emulator=dict(commit=emulator["commit"], build_record_sha256=emulator["record_sha256"], qemu_sha256=emulator["qemu_sha256"],
                              launcher_sha256=launcher_sources()),
                sources_sha256={str(p.relative_to(ROOT)): sha256(p) for p in ours},
                services_sha256={str(p.relative_to(services.PROJECT)): sha256(p) for p in services.sources()})


def prune(out, cases):
    """A passed case keeps its logs and records, not its bulk: flash captures, package images
    and network captures are reproducible from the inputs the report names. A failed case
    keeps everything."""
    for case in cases:
        if case["status"] == "passed":
            for path in (out / case["case"]).rglob("*"):
                if path.is_file() and path.suffix in BULK and path.stat().st_size > 1 << 20:
                    path.unlink()


def record(args, out, report):
    """A passed run's entry in reference/validation.json. A full pass is the suite's entry; a run of selected
    cases stands beside it, never in its place, and the next full pass removes it."""
    evidence = out / "result.json"
    summary = dict(status="passed", evidence=str(evidence.relative_to(ROOT) if evidence.is_relative_to(ROOT) else evidence), evidence_sha256=sha256(evidence),
                   build_manifest_sha256=report["build_manifest_sha256"],
                   emulator={key: report["emulator"][key] for key in ("commit", "build_record_sha256")},
                   run_file=dict(name=args.run.path.name, sha256=report["run"]["sha256"]),
                   image={name: each["sha256"] for name, each in report["inputs"]["artifacts"].items() if name in ("kernel", "dtb", "initrd")},
                   cases=[dict(case=c["case"], status=c["status"]) for c in report["cases"]], sources_sha256=report["sources_sha256"])
    path = ROOT / "reference/validation.json"
    index = json.loads(path.read_text())
    if args.only:
        index.setdefault("selected", {}).setdefault(report["suite"], []).append(summary)
    else:
        index["suites"][report["suite"]] = summary
        index.get("selected", {}).pop(report["suite"], None)
    path.write_text(json.dumps(index, indent=2) + "\n")


def run(args):
    """One image's suite, or its selected cases, up to the first that fails. Returns the exit status."""
    require(5 <= args.seconds <= 300, "--seconds is 5 to 300")
    out = args.out or ROOT / "build/test" / time.strftime("%Y%m%d-%H%M%S")
    out.mkdir(parents=True)
    report = dict(status="failed", run=args.run.report(), cases=[])
    try:
        args.run.check()
        inputs = load_spec(args.spec, args.build)[1]
        report["suite"] = inputs["profile"]
        cases = SUITES[inputs["profile"]]
        require(inputs["target"] == "emulator", "a suite's image is for the emulator")
        require(set(args.only or ()) <= set(cases), f"not cases of the {inputs['profile']} suite: {sorted(set(args.only or ()) - set(cases))}")
        args.info = verify_build(ROOT, args.build)
        args.package = verify_package(args.package_dir, args.build, inputs)
        codec.build()
        used = depends_on(args)
        report.update(inputs=inputs, package_manifest_sha256=sha256(args.package_dir / "manifest.json"), **used)
        for name in args.only or cases:
            report["cases"].append(cases[name](args, out, name))
            if report["cases"][-1]["status"] != "passed":
                break
        else:
            require(depends_on(args) == used, "the build, the emulator, or this project's or the services' sources changed during the suite")
            report["status"] = "passed"
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
        print(f"ERROR: {report['error']}", flush=True)
    (out / "result.json").write_text(json.dumps(report, indent=2) + "\n")
    prune(out, report["cases"])
    if report["status"] == "passed":
        record(args, out, report)
    print(f"evidence: {out}", flush=True)
    return 0 if report["status"] == "passed" else 1
