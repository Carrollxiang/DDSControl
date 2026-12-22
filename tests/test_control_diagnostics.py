"""Diagnostics use the same worker as writes and never commit applied state."""
import threading
from types import SimpleNamespace

import pytest
import rpyc

from control_service.commands import CommandError
from control_service.device_manager import AD9910DeviceManager, FakeDeviceManager
from control_service.hub import ControlHub
from control_service.rpyc_service import start_rpyc_server


class DiagnosticDM(FakeDeviceManager):
    def diagnose_register(self, device_id, reg, four_wire=False):
        self.thread = threading.get_ident()
        return {'ok': False, 'register': reg, 'verified': False,
                'error': 'read failed', 'device_id': device_id}


def test_real_manager_rejects_empty_enumeration():
    dm = AD9910DeviceManager(wrapper=SimpleNamespace(inits=lambda: []),
                             ad9910_cls=object)
    with pytest.raises(CommandError) as error:
        dm.start()
    assert error.value.code == 'unavailable'
    assert dm.get_applied_state() == {}


def test_manager_diagnostic_delegates_without_state_change():
    calls = []

    def read(*args):
        calls.append(args)
        return {'ok': True, 'verified': False}

    dm = AD9910DeviceManager(wrapper=SimpleNamespace(diagnose_register=read),
                             ad9910_cls=object)
    dm._devices = {'0443': {'name': 'unchanged'}}
    assert dm.diagnose_register('0443', 2, False)['device_id'] == '0443'
    assert calls == [(0x443, 2, False)]
    assert dm.get_applied_state() == {'0443': {'name': 'unchanged'}}
    for bad in [True, -1, 5, 6, 22, 31]:
        with pytest.raises(CommandError):
            dm.diagnose_register('0443', bad)
    assert len(calls) == 1


def test_rpyc_diagnostic_runs_on_worker_without_committing_state():
    dm = DiagnosticDM(device_ids=('0443',))
    hub = ControlHub(dm)
    hub.start()
    server = start_rpyc_server(hub, host='127.0.0.1', port=0)
    conn = None
    try:
        before = hub.get_state_snapshot()
        conn = rpyc.connect('127.0.0.1', server.port,
                            config={'allow_public_attrs': True, 'allow_pickle': True,
                                    'allow_all_attrs': True})
        service = conn.root.get_ad9910_service()
        result = service.diagnose_register('0443', 2)
        assert result['ok'] is False
        assert result['error'] == 'read failed'
        assert dm.thread == hub._worker.ident
        assert hub.get_state_snapshot() == before
        # A failed read does not block the normal write path.
        service.update_parameters('0443', {'name': 'still writable'})
        assert hub.get_state_snapshot()['devices']['0443']['name'] == 'still writable'
    finally:
        if conn:
            conn.close()
        server.close()
        hub.stop()
