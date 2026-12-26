"""Real RPyC + HTTP checks for the minimal AtomPilot simulator."""
import json
import math
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from contextlib import closing

import pytest
import rpyc
from tornado.testing import AsyncHTTPTestCase

from control_service.config_store import ConfigStore
from control_service.device_manager import FakeDeviceManager
from control_service.hub import ControlHub
from control_service.rpyc_service import start_rpyc_server
from control_service.simulation import Simulation, start_windfreak_server
from control_service.web import build_app


@pytest.fixture
def simulator():
    sim = Simulation(("COM8", "COM9"))
    hub = ControlHub(FakeDeviceManager(("0443", "0422")))
    hub.start()
    dds = start_rpyc_server(hub, "127.0.0.1", 0, simulation=sim)
    wind = start_windfreak_server(sim, port=0)
    try:
        yield sim, hub, ("127.0.0.1", dds.port), ("127.0.0.1", wind.port)
    finally:
        wind.close()
        dds.close()
        hub.stop()


def connect(endpoint):
    return rpyc.connect(*endpoint, config={"allow_pickle": False})


def test_cli_startup(tmp_path):
    sockets = [socket.socket() for _ in range(3)]
    try:
        for sock in sockets:
            sock.bind(("127.0.0.1", 0))
        web, dds, wind = [sock.getsockname()[1] for sock in sockets]
    finally:
        for sock in sockets:
            sock.close()
    log_path = tmp_path / "service.log"
    with log_path.open("w", encoding="utf-8") as output:
        process = subprocess.Popen([
            sys.executable, "-m", "control_service.app", "--device-manager", "fake",
            "--config-dir", str(tmp_path), "--web-host", "127.0.0.1", "--web-port", str(web),
            "--rpyc-host", "127.0.0.1", "--rpyc-port", str(dds), "--windfreak-port", str(wind),
        ], cwd=Path(__file__).resolve().parents[2], stdout=output,
           stderr=subprocess.STDOUT,
           creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        deadline = time.monotonic() + 10
        while True:
            assert process.poll() is None, "simulator exited during startup"
            try:
                with opener.open(f"http://127.0.0.1:{web}/api/simulation", timeout=0.5) as response:
                    assert json.load(response)["mode"] == "fake"
                break
            except (urllib.error.URLError, TimeoutError):
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)
        with closing(connect(("127.0.0.1", wind))) as conn:
            assert conn.root.get_freq("COM8") == 139.81
        with closing(connect(("127.0.0.1", dds))) as conn, closing(conn.root.get_ad9910_service()) as service:
            assert service.set_frequency(0x443, 0, 123) is True
    except Exception as exc:
        raise AssertionError(log_path.read_text(encoding="utf-8", errors="replace")) from exc
    finally:
        process.terminate()
        process.wait(timeout=5)


def test_windfreak_reconnect_faults_and_unknown_port(simulator):
    sim, _, _, endpoint = simulator
    with closing(connect(endpoint)) as conn:
        assert conn.root.adjust_offset("COM8", 0.25) == pytest.approx(140.06)
        assert conn.root.set_freq("COM8", 100) == 100.25
        assert conn.root.get_freq("COM9") == 139.81
    with closing(connect(endpoint)) as conn:
        assert conn.root.get_setpoint("COM8") == 100
        assert conn.root.get_offset("COM8") == 0.25
        with pytest.raises(Exception, match="COM404"):
            conn.root.get_freq("COM404")
        for mode, expected in (("zero", 0), ("negative", -1), ("nan", None)):
            sim.configure({"faults": {"windfreak_reply": mode}})
            result = conn.root.set_freq("COM8", 110)
            assert math.isnan(result) if expected is None else result == expected
            assert conn.root.get_setpoint("COM8") == 110
    before = sim.snapshot()
    with pytest.raises(Exception):
        sim.configure({"faults": {"dds_reply": "false"},
                       "windfreak": {"com": "COM8", "offset_mhz": -1000}})
    assert sim.snapshot() == before


def test_dds_faults_and_missing_method(simulator):
    sim, hub, endpoint, _ = simulator
    with closing(connect(endpoint)) as conn, closing(conn.root.get_ad9910_service()) as service:
        assert service.set_frequency(0x443, 1, 125.5) is True
        assert service.set_amplitude(0x443, 1, 0.1) is True
        assert service.set_phase(0x443, 1, 0) is True
        before = hub.get_state_snapshot()
        for mode in ("false", "ok_false", "error"):
            sim.configure({"faults": {"dds_reply": mode}})
            reply = service.set_frequency(0x443, 1, 200)
            if mode == "false":
                assert reply is False
            else:
                assert reply["ok"] is (mode == "error")
                if mode == "error":
                    assert reply["error"] == "hw_fault"
            assert hub.get_state_snapshot() == before
        sim.configure({"faults": {"dds_reply": "normal", "missing_amplitude": True}})
        # Existing object keeps its interface; newly obtained one lacks amplitude.
        assert callable(service.set_amplitude)
        with closing(conn.root.get_ad9910_service()) as missing:
            assert getattr(missing, "set_amplitude", None) is None
            assert missing.get_state_snapshot()["devices"]["0443"]["profiles"][1]["freq"] == 125.5


def test_atompilot_adapters(simulator):
    source = os.environ.get("ATOMPILOT_SRC")
    if source is None:
        source = str(Path(__file__).resolve().parents[4] / "orchestrator" / "src")
    monkey = pytest.MonkeyPatch()
    monkey.syspath_prepend(source)
    try:
        rpc = pytest.importorskip("atompilot.adapters.rpc")
        from atompilot.adapters.plan import ControlPlan, DdsTone, WindfreakPort, WindfreakTarget
        sim, hub, dds_endpoint, wind_endpoint = simulator
        adapter = rpc.ControlAdapters(rpyc.connect, sleep=lambda _: None)
        port = WindfreakPort("wind", wind_endpoint, "COM8")
        adapter.apply_windfreak(ControlPlan(windfreak=(WindfreakTarget(port, 100, 0),)))
        assert adapter.adjust_offset(port, 0.5) == 100.5
        assert adapter.read_windfreak(port) == {
            "setpoint_mhz": 100, "offset_mhz": 0.5, "cached_freq_mhz": 100.5}
        plan = ControlPlan(dds=(DdsTone("dds", dds_endpoint, 0x443, 1, 125.5, 0.1, 0),
                               DdsTone("dds2", dds_endpoint, 0x422, 2, 80, 0, 0.5)))
        assert len(adapter.apply_rf(plan)) == 6
        state = hub.get_state_snapshot()
        assert state["devices"]["0422"]["profiles"][2] == {"freq": 80, "amp": 0, "phase": 0.5}
        for mode in ("false", "ok_false", "error"):
            sim.configure({"faults": {"dds_reply": mode}})
            with pytest.raises(rpc.ControlError):
                adapter.apply_rf(plan)
            assert hub.get_state_snapshot() == state
        sim.configure({"faults": {"dds_reply": "normal", "missing_amplitude": True}})
        with pytest.raises(rpc.ControlError) as error:
            adapter.apply_rf(plan)
        assert isinstance(error.value.__cause__, TypeError)
        assert hub.get_state_snapshot() == state
        for mode in ("zero", "negative", "nan"):
            sim.configure({"faults": {"windfreak_reply": mode}})
            with pytest.raises((ValueError, RuntimeError)):
                adapter.read_windfreak(port)
            with pytest.raises(rpc.ControlError):
                adapter.apply_windfreak(ControlPlan(windfreak=(WindfreakTarget(port, 101, 0),)))
        with pytest.raises(Exception, match="COM404"):
            adapter.read_windfreak(WindfreakPort("bad", wind_endpoint, "COM404"))
    finally:
        monkey.undo()


class TestSimulationHTTP(AsyncHTTPTestCase):
    def get_app(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sim = Simulation()
        self.hub = ControlHub(FakeDeviceManager())
        self.hub.start()
        return build_app(self.hub, ConfigStore(self.tmp.name),
                         str(Path(__file__).resolve().parents[1] / "static"), simulation=self.sim)

    def tearDown(self):
        super().tearDown()
        self.hub.stop()
        self.tmp.cleanup()

    def test_controls_and_validation(self):
        response = self.fetch("/api/simulation", method="POST", body=json.dumps({
            "faults": {"dds_reply": "false"},
            "windfreak": {"com": "COM8", "offset_mhz": 1}}))
        assert response.code == 200
        assert json.loads(response.body)["ports"]["COM8"]["freq_mhz"] == 140.81
        response = self.fetch("/api/simulation", method="POST", body='{"faults":{"dds_reply":"bad"}}')
        assert response.code == 400
        assert json.loads(self.fetch("/api/simulation").body)["faults"]["dds_reply"] == "false"
        assert self.fetch("/static/simulation.js").code == 200
