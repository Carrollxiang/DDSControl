"""Exercise the real driver against a recording USB backend, without Windows DLLs."""
import ast
from pathlib import Path
import types

import numpy as np
import pytest


@pytest.fixture
def driver(tmp_path):
    class USB:
        @classmethod
        def gets(cls):
            return []

        def __new__(cls):
            return object.__new__(cls)

        def download_firmware(self, path):
            self.events.append(('firmware', path))

        def set_port_value(self, port, value):
            self.events.append(('port', port, value))
            self.ports[port] = value

        def get_port_value(self, port):
            return self.ports[port]

        def set_port_config(self, port, value):
            self.events.append(('direction', port, value))

        def set_auto_csb(self, value):
            self.events.append(('auto_csb', value))

        def get_ctl_value(self):
            return self.ctl

        def set_ctl_value(self, value):
            self.ctl = value

        def spi_write(self, data):
            self.events.append(('write', data))

        def spi_read(self, data, length, four_wire):
            self.events.append(('read', data, length, four_wire))
            if self.read_error:
                raise RuntimeError('read failed')
            return self.raw

    # Strip only unavailable parent-project imports; execute the actual driver.
    tree = ast.parse((Path(__file__).parents[1] / 'ad9910.py').read_text('utf-8'))
    tree.body = [node for node in tree.body if not isinstance(node, ast.ImportFrom)]
    mod = types.ModuleType('driver_under_test')
    mod.__file__ = str(Path(__file__).parents[1] / 'ad9910.py')
    mod.__dict__.update(ADIClockEval=USB, GeneratorChannel=object,
                        Signal=object, LoopedSignal=object)
    exec(compile(tree, mod.__file__, 'exec'), mod.__dict__)
    mod.AD9910.config_dir = str(tmp_path)
    device = object.__new__(mod.AD9910)
    device.model, device.serial_number = 'AD9910', '0443'
    device.events, device.ports, device.ctl = [], {0: 2, 4: 0xC5}, 2
    device.read_error, device.raw = False, b''
    return mod, device, tmp_path / 'AD9910_0443.npy'


@pytest.mark.parametrize('initial', [0x85, 0x95, 0xEF, 0xFF])
def test_update_preserves_every_other_gpio(driver, initial):
    _, dev, _ = driver
    dev.ports[4] = initial
    dev.update()
    low = initial & ~0x10
    assert dev.events == [('port', 4, low), ('port', 4, low | 0x10),
                          ('port', 4, low)]


@pytest.mark.parametrize('dtype', [np.int64, np.uint64])
def test_existing_mirror_does_not_skip_hardware_initialization(driver, dtype):
    mod, dev, path = driver
    cached = np.zeros(23, dtype=dtype)
    cached[0] = (1 << 16) | (1 << 9) | 0xF0  # OSK/powerdown must not survive
    cached[1] = (1 << 24) | (1 << 19) | (1 << 4)
    profiles = [mod.AD9910Profile.encode_single_tone(20 + i, 0.1, 0.5, 500)
                for i in range(8)]
    cached[14:22] = profiles
    np.save(path, cached)
    mod.AD9910.__init__(dev)
    regs = np.load(path)
    assert dev.events[0][0] == 'firmware'
    assert int(regs[0]) == 1 << 16
    assert int(regs[1]) == 0x01400820
    assert int(regs[2]) == mod.CFR3_DIV2_ENABLED
    assert list(regs[14:22]) == profiles
    assert len([e for e in dev.events if e[0] == 'write']) == 12
    assert dev.ports == {0: 2, 1: 0, 2: 3, 3: 0, 4: 0x80}
    reset_edges = [e[2] for e in dev.events if e[:2] == ('port', 0)]
    assert reset_edges[-3:] == [2, 10, 2]


def test_first_start_writes_all_profiles_even_without_cache(driver):
    mod, dev, path = driver
    mod.AD9910.__init__(dev)
    assert np.load(path)[14:22].tolist() == [0] * 8
    assert len([e for e in dev.events if e[0] == 'write']) == 12


def test_invalid_cache_fails_before_touching_hardware(driver):
    mod, dev, path = driver
    np.save(path, np.zeros(23))  # float arrays are not valid register mirrors
    with pytest.raises(ValueError):
        mod.AD9910.__init__(dev)
    assert dev.events == []


@pytest.mark.parametrize('reg,fail', [(2, False), (14, False), (14, True)])
def test_diagnostic_leaves_mirror_and_gpio_unchanged(driver, monkeypatch, reg, fail):
    mod, dev, path = driver
    mod.AD9910.__init__(dev)
    mirror = path.read_bytes()
    dev.ports, dev.ctl = {0: 0x22, 4: 0xC5}, 3
    value = dev.spi_read(reg)
    # The candidate decoder interprets each byte's odd bits as one nibble.
    dev.raw = bytes(sum(((value >> (4 * n + bit)) & 1) << (2 * bit + 1)
                        for bit in range(4))
                    for n in range(dev._AD9910__reg_size[reg] * 2))
    dev.read_error = fail
    delays = []
    monkeypatch.setattr(mod.time, 'sleep', delays.append)
    result = dev.diagnose_register(reg)
    assert result['ok'] is not fail
    assert result['verified'] is False
    if not fail:
        assert result['decoded_candidate'] == value
        assert result['matches_mirror'] is True
    assert delays == ([0.55] if reg == 14 else [])
    assert path.read_bytes() == mirror
    assert dev.ports == {0: 0x22, 4: 0xC5} and dev.ctl == 3


@pytest.mark.parametrize('reg', [True, -1, 5, 6, 22, 31])
def test_diagnostic_rejects_reserved_ram_and_id_addresses(driver, reg):
    _, dev, _ = driver
    with pytest.raises(ValueError):
        dev.diagnose_register(reg)
    assert dev.events == []


def test_profile_cache_read_and_write_never_select_another_output(driver):
    mod, dev, _ = driver
    mod.AD9910.__init__(dev)
    dev.ports[4] = 0xCD  # profile5; OSK and other control bits set
    profile = mod.AD9910Profile()
    profile.device, profile.channel = dev, 2
    dev.events.clear()
    assert profile.value == 0
    assert dev.events == []
    profile.value = 123
    assert dev.ports[4] == 0xCD
    assert all(event[2] & 7 == 5 for event in dev.events
               if event[:2] == ('port', 4))
    assert profile.value == 123


def test_diagnostic_short_response_reports_failure_without_modifying_cache(driver):
    mod, dev, path = driver
    mod.AD9910.__init__(dev)
    before = path.read_bytes()
    dev.raw = b'\x00'
    result = dev.diagnose_register(2)
    assert result['ok'] is False
    assert result['raw_hex'] == '00'
    assert path.read_bytes() == before


def test_cleanup_failure_attempts_remaining_ports_then_raises(driver, monkeypatch):
    mod, dev, _ = driver
    mod.AD9910.__init__(dev)
    saved = dev.set_port_value

    def fail_a(port, value):
        if port == 0:
            raise RuntimeError('cannot restore A')
        saved(port, value)

    monkeypatch.setattr(dev, 'set_port_value', fail_a)
    dev.ports[4], dev.ctl = 0xC5, 3
    monkeypatch.setattr(mod.time, 'sleep', lambda delay: None)
    with pytest.raises(RuntimeError, match='cannot restore A'):
        dev.diagnose_register(14)
    assert dev.ports[4] == 0xC5 and dev.ctl == 3
