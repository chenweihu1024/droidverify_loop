"""adb_tool：封装官方 adb / emulator。

决策：设备选择必须是确定性优先级，而不是“碰上哪台用哪台”。
真机优先于模拟器，指定序列号优先于自动选择；未授权设备先 reconnect，再明确告诉人去点 USB 调试。
都没有时优雅降级为 BLOCKED/ENV_DEVICE，保留第 3 步构建结果，绝不让修复器改业务代码。
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from pathlib import Path

from dvl.models import CommandResult
from dvl.runner import CommandRunner


@dataclass
class DeviceInfo:
    serial: str
    state: str
    extras: dict[str, str] = field(default_factory=dict)

    @property
    def is_emulator(self) -> bool:
        return self.serial.startswith("emulator-")

    @property
    def online(self) -> bool:
        return self.state == "device"


def parse_adb_devices(stdout: str) -> list[DeviceInfo]:
    devices: list[DeviceInfo] = []
    for line in stdout.splitlines():
        line = line.strip()
        if not line or line.startswith("List of devices"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        serial, state = parts[0], parts[1]
        extras = {}
        for token in parts[2:]:
            if ":" in token:
                k, v = token.split(":", 1)
                extras[k] = v
        devices.append(DeviceInfo(serial=serial, state=state, extras=extras))
    return devices


def select_device(
    devices: list[DeviceInfo],
    *,
    strategy: str = "auto",
    preferred_serial: str = "",
) -> DeviceInfo | None:
    """纯函数：方便单测覆盖优先级，而不依赖真机。"""
    online = [d for d in devices if d.online]
    if preferred_serial:
        for d in online:
            if d.serial == preferred_serial:
                return d
    physical = [d for d in online if not d.is_emulator]
    emulators = [d for d in online if d.is_emulator]
    if strategy == "physical_only":
        return physical[0] if physical else None
    if strategy == "emulator_only":
        return emulators[0] if emulators else None
    # auto: 在线真机 → 已启动模拟器
    if physical:
        return physical[0]
    if emulators:
        return emulators[0]
    return None


class AdbTool:
    def __init__(self, runner: CommandRunner, config: dict, sleeper=time.sleep):
        self.runner = runner
        self.config = config
        self.sleeper = sleeper

    def adb_bin(self) -> str:
        return self.runner.which("adb") or "adb"

    def emulator_bin(self) -> str:
        found = self.runner.which("emulator")
        if found:
            return found
        sdk = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT") or ""
        candidate = Path(sdk) / "emulator" / "emulator" if sdk else None
        if candidate and candidate.exists():
            return str(candidate)
        return "emulator"

    def _adb(self, args: list[str], timeout: float = 30, binary: bool = False, serial: str | None = None) -> CommandResult:
        argv = [self.adb_bin()]
        if serial:
            argv.extend(["-s", serial])
        argv.extend(args)
        return self.runner.run(argv, timeout=timeout, binary=binary)

    def list_devices(self) -> list[DeviceInfo]:
        result = self._adb(["devices", "-l"])
        if result.returncode != 0:
            return []
        return parse_adb_devices(result.stdout)

    def reconnect_unready(self) -> list[DeviceInfo]:
        devices = self.list_devices()
        unready = [d for d in devices if d.state in {"offline", "unauthorized", "no permissions"}]
        if unready:
            self._adb(["reconnect"])
            self.sleeper(5)
            devices = self.list_devices()
        return devices

    def list_avds(self) -> list[str]:
        result = self.runner.run([self.emulator_bin(), "-list-avds"], timeout=20)
        if result.returncode != 0:
            return []
        return [line.strip() for line in result.stdout.splitlines() if line.strip()]

    def boot_avd_if_needed(self, avd_name: str | None = None) -> dict:
        device_cfg = self.config.get("device") or {}
        if not device_cfg.get("auto_boot_avd", True):
            return {"booted": False, "reason": "auto_boot_avd=false"}
        avds = self.list_avds()
        if not avds:
            return {"booted": False, "reason": "本地没有可用 AVD", "avds": []}
        chosen = avd_name or device_cfg.get("default_avd_name") or avds[0]
        if chosen not in avds:
            chosen = avds[0]
        self.runner.spawn_background([self.emulator_bin(), "-avd", chosen, "-no-snapshot-load"])
        ready = self.wait_for_boot(timeout_sec=120)
        return {"booted": ready, "avd": chosen, "avds": avds}

    def wait_for_boot(self, timeout_sec: int = 120) -> bool:
        deadline = time.time() + timeout_sec
        self._adb(["wait-for-device"], timeout=timeout_sec)
        while time.time() < deadline:
            prop = self._adb(["shell", "getprop", "sys.boot_completed"], timeout=10)
            if prop.stdout.strip() == "1":
                self._adb(["shell", "input", "keyevent", "82"], timeout=10)
                return True
            self.sleeper(2)
        return False

    def prepare_device(self) -> dict:
        """第 4 步入口：按 PRD 第七节 A→D 尝试拿到一台可用设备。"""
        cfg = self.config.get("device") or {}
        notes: list[str] = []
        devices = self.reconnect_unready()
        selected = select_device(
            devices,
            strategy=cfg.get("strategy") or "auto",
            preferred_serial=cfg.get("preferred_serial") or "",
        )
        if selected is None:
            unready = [d for d in devices if d.state != "device"]
            if unready:
                notes.append("请解锁手机并点击允许 USB 调试")
            boot = {"booted": False}
            if cfg.get("strategy") != "physical_only":
                boot = self.boot_avd_if_needed(cfg.get("default_avd_name") or None)
                if boot.get("booted"):
                    devices = self.list_devices()
                    selected = select_device(
                        devices,
                        strategy=cfg.get("strategy") or "auto",
                        preferred_serial=cfg.get("preferred_serial") or "",
                    )
            if selected is None:
                return {
                    "ok": False,
                    "blocker_type": "ENV_DEVICE",
                    "devices": [d.__dict__ for d in devices],
                    "notes": notes
                    + [
                        "编译检查已保留，但无可用设备完成真机/模拟器运行验收",
                        boot.get("reason") or "设备启动失败或超时",
                    ],
                    "boot": boot,
                }
        baseline = self.collect_baseline(selected.serial)
        return {
            "ok": True,
            "serial": selected.serial,
            "kind": "emulator" if selected.is_emulator else "physical",
            "baseline": baseline,
            "notes": notes,
            "devices": [d.__dict__ | {"is_emulator": d.is_emulator} for d in devices],
        }

    def collect_baseline(self, serial: str) -> dict:
        def prop(name: str) -> str:
            return self._adb(["shell", "getprop", name], serial=serial).stdout.strip()

        wm = self._adb(["shell", "wm", "size"], serial=serial).stdout.strip()
        battery = self._adb(["shell", "dumpsys", "battery"], serial=serial).stdout
        return {
            "api": prop("ro.build.version.sdk"),
            "abi": prop("ro.product.cpu.abi"),
            "release": prop("ro.build.version.release"),
            "resolution": wm,
            "battery_dump_excerpt": "\n".join(battery.splitlines()[:8]),
        }

    def install(self, device_id: str, apk_path: str, reinstall: bool = True) -> CommandResult:
        args = ["install"]
        if reinstall:
            args.append("-r")
        args.append(apk_path)
        return self._adb(args, timeout=120, serial=device_id)

    def prepare_state(self, device_id: str, package: str, clear_data: bool, grant_permissions: bool = True) -> dict:
        cleared = False
        if clear_data:
            # 只清当前验收包，禁止 pm clear 其它应用。
            result = self._adb(["shell", "pm", "clear", package], serial=device_id)
            cleared = result.returncode == 0
        granted: list[str] = []
        if grant_permissions:
            dump = self._adb(["shell", "dumpsys", "package", package], serial=device_id).stdout
            for line in dump.splitlines():
                line = line.strip()
                if line.startswith("android.permission.") and "granted=false" in line:
                    perm = line.split(":")[0].strip()
                    self._adb(["shell", "pm", "grant", package, perm], serial=device_id)
                    granted.append(perm)
        return {"cleared": cleared, "granted": granted}

    def pidof(self, device_id: str, package: str) -> str:
        result = self._adb(["shell", "pidof", "-s", package], serial=device_id)
        return result.stdout.strip()

    def launch_and_capture_log(
        self,
        device_id: str,
        pkg: str,
        component: str,
        timeout_sec: int = 20,
    ) -> dict:
        self._adb(["logcat", "-c"], serial=device_id)
        start_ts = time.time()
        launch = self._adb(
            ["shell", "am", "start", "-W", "-n", component],
            timeout=timeout_sec,
            serial=device_id,
        )
        self.sleeper(1.5)
        pid = self.pidof(device_id, pkg)
        if pid:
            log = self._adb(["logcat", "-d", "--pid", pid], timeout=20, serial=device_id)
        else:
            log = self._adb(["logcat", "-d", "-t", "200"], timeout=20, serial=device_id)
        text = log.stdout
        crash = "FATAL EXCEPTION" in text or "AndroidRuntime" in text and "FATAL" in text
        anr = "ANR in" in text or "Application Not Responding" in text
        strict = "StrictMode" in text
        return {
            "run_window_start": start_ts,
            "run_window_end": time.time(),
            "pid": pid,
            "launch_stdout": launch.stdout,
            "launch_stderr": launch.stderr,
            "launch_code": launch.returncode,
            "logcat": text,
            "crash": crash,
            "anr": anr,
            "strictmode": strict,
            "component": component,
        }

    def find_apk(self, project_root: Path, module: str, variant: str) -> Path | None:
        module_dir = module.lstrip(":").replace(":", "/")
        candidates = [
            project_root / module_dir / "build" / "outputs" / "apk" / variant / f"{module_dir}-{variant}.apk",
            project_root / module_dir / "build" / "outputs" / "apk" / variant / "app-debug.apk",
        ]
        apk_dir = project_root / module_dir / "build" / "outputs" / "apk" / variant
        if apk_dir.exists():
            candidates.extend(sorted(apk_dir.glob("*.apk")))
        for path in candidates:
            if path.exists():
                return path
        return None
