"""Normal xzii startup acceptance after ROM, NAND U-Boot and a real TFTP transfer."""
import contextlib
import io
import re
import shutil
import socket
import time

from .contract import require, sha256


def verify(framework, run, directory, port, package, seconds, console, qmp):
    machine = framework["monitor"].Machine(str(run), port)
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        rc, _ = machine.ssh("true")
        if rc == 0:
            break
        time.sleep(1)
    else:
        raise TimeoutError("utility SSH did not become ready")
    rc, state = machine.ssh("set -e; uname -r; readlink /proc/1/exe; cat /proc/cmdline; cat /sys/devices/system/cpu/online; pidof deck; pidof dropbear")
    (directory / "utility-state.log").write_text(state)
    version = package[1]["inputs"]["kernel_release"]
    require(rc == 0 and state.splitlines()[0] == version, "wrong utility kernel or missing processes")
    require("/sbin/supervisor" in state and "0-3" in state.splitlines(), "normal supervisor/four CPUs missing")
    wanted = package[1]["bootargs"].split()
    require(all(word in state.split() for word in wanted), "utility command line or image identity differs")
    require("dev" in wanted and "rdinit=/init" in wanted and any(w.startswith("xzii.image=") for w in wanted),
            "utility spec lacks development startup or identity")
    check_log = io.StringIO()
    try:
        # The ROM runner already owns QEMU's single monitor connection. Borrow
        # it while using the shared MCU protocol and acceptance cases.
        machine.qmp = qmp
        for label in framework["monitor"].LABELS:
            sock = socket.socket(socket.AF_UNIX)
            machine.socks[label] = sock
            sock.settimeout(2)
            sock.connect(machine.path(label))
        machine.rest()
        with contextlib.redirect_stdout(check_log):
            for name in ("devices", "frames", "display"):
                machine.drain()
                framework[name].run(machine)
        shutil.copyfile(run / "panel.ppm", directory / "panel.ppm")
        require(machine.ok, "xzii utility device/frame/display acceptance failed")
        # Drain UART through a marker emitted by the running guest, so readiness
        # counts and fault checks include the whole acceptance window.
        marker = b"XZ_UTILITY_ACCEPTANCE_COMPLETE"
        start = len(console.data)
        rc, _ = machine.ssh("echo " + marker.decode() + " > /dev/console")
        require(rc == 0, "utility acceptance marker failed")
        console.until(marker, 15, start)
        require(machine.console().count("deck: ready") == 1, "utility program restarted during acceptance")
        require(not re.search(r"Kernel panic|Oops:|BUG:|nobody cared|Disabling IRQ|recover hung GPU|deck: stopping",
                              machine.console()), "utility kernel or device fault")
    finally:
        (directory / "utility-checks.log").write_text(check_log.getvalue())
        for sock in machine.socks.values():
            sock.close()
    return dict(normal_init=True, kernel=version, supervisor_pid1=True, ssh=True,
                xzii_checks=["devices", "frames", "display"], program_starts=1,
                panel_sha256=sha256(directory / "panel.ppm"))
