"""Boot the unmodified ISO under software emulation, without a writable disk."""
import shutil
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time


def check(iso, efi):
    with tempfile.TemporaryDirectory() as tmp:
        sock = Path(tmp)/"monitor.sock"
        name = "uefi" if efi else "bios"
        shots = Path("screens")
        shots.mkdir(exist_ok=True)
        args = ["qemu-system-x86_64", "-m", "2304", "-smp", "2", "-accel", "tcg",
                "-cpu", "max", "-display", "none", "-vga", "virtio", "-nic", "none",
                "-no-reboot", "-boot", "d", "-cdrom", str(iso),
                "-serial", f"file:{shots}/{name}.log",
                "-monitor", f"unix:{sock},server=on,wait=off"]
        if efi:
            nvram = Path(tmp)/"vars.fd"
            shutil.copyfile("/usr/share/OVMF/OVMF_VARS_4M.fd", nvram)
            args += ["-drive", "if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE_4M.fd",
                     "-drive", f"if=pflash,format=raw,file={nvram}"]
        with subprocess.Popen(args) as vm:
            try:
                for _ in range(50):
                    if sock.exists():
                        break
                    time.sleep(.2)
                with socket.socket(socket.AF_UNIX) as control:
                    control.settimeout(8)
                    control.connect(str(sock))

                    def command(text=None):
                        if text:
                            control.sendall((text+"\n").encode())
                        reply = b""
                        while not reply.endswith(b"(qemu) "):
                            part = control.recv(65536)
                            if not part:
                                raise RuntimeError("Monitor disconnected")
                            reply += part
                        return reply

                    command()
                    for phase, marker in (("settings", "151e22"), ("launcher", "0f181c"),
                                          ("files", "141e22")):
                        end = time.monotonic() + (240 if phase == "settings" else 45)
                        shot = shots / f"{name}-{phase}.ppm"
                        while time.monotonic() < end and vm.poll() is None:
                            time.sleep(4)
                            command(f"screendump {shot}")
                            if not shot.exists():
                                continue
                            data = shot.read_bytes()
                            primary = data.count(bytes.fromhex(marker))
                            accent = data.count(bytes.fromhex("9ad9bc"))
                            print(name, phase, primary, accent, flush=True)
                            if primary > 5000 and accent > 10:
                                break
                        else:
                            raise RuntimeError(f"No {phase} in {name}")
                        if phase == "settings":
                            command("sendkey alt-spc")
                        elif phase == "launcher":
                            command("sendkey esc")
                            time.sleep(.8)
                            command("sendkey alt-f")

                    for phase, keys, visible in (("minimize", "alt-f9", False),
                                                 ("restore", "alt-shift-f9", True),
                                                 ("close", "alt-f4", False)):
                        command("sendkey " + keys)
                        shot = shots / f"{name}-{phase}.ppm"
                        end = time.monotonic() + 30
                        while time.monotonic() < end and vm.poll() is None:
                            time.sleep(2)
                            command(f"screendump {shot}")
                            data = shot.read_bytes()
                            files = data.count(bytes.fromhex("141e22"))
                            settings = data.count(bytes.fromhex("151e22"))
                            print(name, phase, files, settings, flush=True)
                            if (visible and files > 5000) or (not visible and files < 500 and settings > 5000):
                                break
                        else:
                            raise RuntimeError(f"Files did not {phase} in {name}")

                    # Open the workspace picker, enter an empty desk, and go back.
                    for phase, keys, marker, visible in (("windows", "alt-tab", "0f181c", True),
                                                          ("empty", "ctrl-2", "151e22", False),
                                                          ("back", "alt-1", "151e22", True)):
                        command("sendkey " + keys)
                        shot = shots / f"{name}-{phase}.ppm"
                        end = time.monotonic() + 30
                        while time.monotonic() < end and vm.poll() is None:
                            time.sleep(2)
                            command(f"screendump {shot}")
                            pixels = shot.read_bytes().count(bytes.fromhex(marker))
                            print(name, phase, pixels, flush=True)
                            if (visible and pixels > 5000) or (not visible and pixels < 500):
                                break
                        else:
                            raise RuntimeError(f"Workspace step failed: {phase} in {name}")

                    # Exercise desktop tools via the menu without changing devices or packages.
                    for term, color in (("controls", "162125"), ("apps", "111c21"), ("profiles", "1b282e")):
                        command("sendkey alt-spc")
                        for phase, marker in ((term + "-search", "0f181c"), (term, color)):
                            shot = shots / f"{name}-{phase}.ppm"
                            end = time.monotonic() + 40
                            while time.monotonic() < end and vm.poll() is None:
                                time.sleep(2)
                                command(f"screendump {shot}")
                                pixels = shot.read_bytes().count(bytes.fromhex(marker))
                                print(name, phase, pixels, flush=True)
                                if pixels > 5000:
                                    break
                            else:
                                raise RuntimeError(f"No {phase} in {name}")
                            if phase != term:
                                for letter in term:
                                    command("sendkey " + letter)
                                    time.sleep(.25)
                                command("sendkey ret")
                        command("sendkey esc")
                        time.sleep(1)

                    # Exercise the unprivileged Live user's normal shutdown path.
                    # Only the VM receives these keys. Cancel has initial focus.
                    command("sendkey alt-shift-esc")
                    time.sleep(6)
                    command(f"screendump {shots}/{name}-logout.ppm")
                    command("sendkey tab")
                    time.sleep(.5)
                    command("sendkey spc")
                    try:
                        result = vm.wait(timeout=70)
                    except subprocess.TimeoutExpired:
                        command(f"screendump {shots}/{name}-timeout.ppm")
                        raise
                    if result:
                        raise RuntimeError(f"QEMU exit status {result}")
                    print(name, "Live shutdown complete", flush=True)
            finally:
                vm.terminate()
                try:
                    vm.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    vm.kill()
                print((shots/f"{name}.log").read_text(errors="replace")[-2000:])


if __name__ == "__main__":
    check(Path(sys.argv[1]), "--efi" in sys.argv)
