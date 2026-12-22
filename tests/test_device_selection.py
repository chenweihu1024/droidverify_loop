from dvl.tools.adb_tool import DeviceInfo, parse_adb_devices, select_device


DEVICES_TEXT = """List of devices attached
emulator-5554          device product:sdk_gphone model:sdk device:generic
R58M123ABC             device product:star model:SM_G960F device:star
ZX1OFFLINE             offline
UNAUTHORIZED1          unauthorized
"""


def test_parse_filters_states():
    devices = parse_adb_devices(DEVICES_TEXT)
    serials = {d.serial: d.state for d in devices}
    assert serials["R58M123ABC"] == "device"
    assert serials["ZX1OFFLINE"] == "offline"
    assert serials["UNAUTHORIZED1"] == "unauthorized"


def test_physical_preferred_over_emulator():
    devices = parse_adb_devices(DEVICES_TEXT)
    chosen = select_device(devices, strategy="auto")
    assert chosen is not None
    assert chosen.serial == "R58M123ABC"


def test_preferred_serial_wins():
    devices = parse_adb_devices(DEVICES_TEXT)
    chosen = select_device(devices, strategy="auto", preferred_serial="emulator-5554")
    assert chosen is not None
    assert chosen.serial == "emulator-5554"


def test_emulator_only_strategy():
    devices = parse_adb_devices(DEVICES_TEXT)
    chosen = select_device(devices, strategy="emulator_only")
    assert chosen is not None
    assert chosen.serial == "emulator-5554"


def test_offline_and_unauthorized_are_not_selected():
    devices = [
        DeviceInfo("ZX1OFFLINE", "offline"),
        DeviceInfo("UNAUTHORIZED1", "unauthorized"),
    ]
    assert select_device(devices) is None
