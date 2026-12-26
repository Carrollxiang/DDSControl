"""Small fake-only controls shared by HTTP and the two RPyC endpoints."""
from __future__ import annotations

import copy
import logging
import math
import threading

import rpyc
from rpyc.utils.server import ThreadedServer

from .commands import CommandError

logger = logging.getLogger(__name__)


class Simulation:
    MODES = {
        "windfreak_reply": ("normal", "zero", "negative", "nan"),
        "dds_reply": ("normal", "false", "ok_false", "error"),
    }

    def __init__(self, ports=("COM8",)):
        self._lock = threading.RLock()
        self._ports = {p: {"setpoint_mhz": 139.81, "offset_mhz": 0.0} for p in ports}
        self._faults = {"windfreak_reply": "normal", "dds_reply": "normal",
                        "missing_amplitude": False}
        self.endpoint = None

    def snapshot(self):
        with self._lock:
            ports = copy.deepcopy(self._ports)
            for state in ports.values():
                state["freq_mhz"] = state["setpoint_mhz"] + state["offset_mhz"]
            return {"mode": "fake", "windfreak_endpoint": self.endpoint,
                    "ports": ports, "faults": dict(self._faults)}

    @staticmethod
    def number(value):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError("必须是有限数值")
        return float(value)

    def configure(self, data):
        """Validate the complete request before changing anything."""
        try:
            if not isinstance(data, dict) or set(data) - {"faults", "windfreak"}:
                raise ValueError("仅支持 faults 和 windfreak")
            faults = data.get("faults", {})
            if not isinstance(faults, dict) or set(faults) - set(self._faults):
                raise ValueError("未知故障选项")
            for key, value in faults.items():
                if key == "missing_amplitude":
                    if not isinstance(value, bool):
                        raise ValueError("missing_amplitude 必须是布尔值")
                elif value not in self.MODES[key]:
                    raise ValueError("未知故障模式")
            with self._lock:
                if "windfreak" in data:
                    update = data["windfreak"]
                    if not isinstance(update, dict) or set(update) - {"com", "setpoint_mhz", "offset_mhz"}:
                        raise ValueError("非法 WindFreak 参数")
                    com = update.get("com")
                    state = dict(self._ports[com])
                    for key in ("setpoint_mhz", "offset_mhz"):
                        if key in update:
                            state[key] = self.number(update[key])
                    self._check_output(state)
                    self._ports[com] = state
                self._faults.update(faults)
                logger.info("模拟配置更新 %s", data)
                return self.snapshot()
        except (ValueError, KeyError, TypeError, OverflowError) as exc:
            raise CommandError(str(exc), "invalid_parameter") from exc

    @staticmethod
    def _check_output(state):
        value = state["setpoint_mhz"] + state["offset_mhz"]
        if not math.isfinite(value) or value <= 0:
            raise ValueError("输出频率必须是正有限数值")
        return value

    def windfreak(self, method, com, value=None):
        with self._lock:
            if com not in self._ports:
                raise ValueError("未注册的 COM: %s" % com)
            state = dict(self._ports[com])
            if method == "set_freq":
                state["setpoint_mhz"] = self.number(value)
            elif method == "adjust_offset":
                state["offset_mhz"] += self.number(value)
            output = self._check_output(state)
            self._ports[com] = state
            result = {"get_setpoint": state["setpoint_mhz"],
                      "get_offset": state["offset_mhz"],
                      "adjust_offset": output}.get(method, output)
            if method in ("get_freq", "set_freq"):
                result = {"normal": output, "zero": 0.0, "negative": -1.0,
                          "nan": float("nan")}[self._faults["windfreak_reply"]]
            logger.info("WindFreak %s(%s, %s) -> %s", method, com, value, result)
            return result

    def dds_reply(self):
        with self._lock:
            return {"normal": None, "false": False, "ok_false": {"ok": False},
                    "error": {"ok": True, "error": "hw_fault"}}[self._faults["dds_reply"]]


class DDSWithoutAmplitude:
    """A deliberately smaller interface; no amplitude attribute to discover."""
    def __init__(self, service, simulation):
        self._service = service
        self._simulation = simulation

    def __getattr__(self, name):
        if name.startswith("_") or name == "set_amplitude":
            raise AttributeError(name)
        return getattr(self._service, name)

    def _write(self, method, device_id, profile, value):
        reply = self._simulation.dds_reply()
        if reply is None:
            reply = getattr(self._service, method)(device_id, profile, value)
        logger.info("DDS %s(%s, %s, %s) -> %s", method, device_id, profile, value, reply)
        return reply

    def set_frequency(self, device_id, profile, value):
        return self._write("set_frequency", device_id, profile, value)

    def set_phase(self, device_id, profile, value):
        return self._write("set_phase", device_id, profile, value)

    def close(self):
        return self._service.close()


class DDSWithAmplitude(DDSWithoutAmplitude):
    def set_amplitude(self, device_id, profile, value):
        return self._write("set_amplitude", device_id, profile, value)


def wrap_dds(service, simulation):
    cls = DDSWithoutAmplitude if simulation.snapshot()["faults"]["missing_amplitude"] else DDSWithAmplitude
    return cls(service, simulation)


def start_windfreak_server(simulation, host="127.0.0.1", port=18861):
    class WindFreakService(rpyc.Service):
        def exposed_get_setpoint(self, com):
            return simulation.windfreak("get_setpoint", com)

        def exposed_get_offset(self, com):
            return simulation.windfreak("get_offset", com)

        def exposed_get_freq(self, com):
            return simulation.windfreak("get_freq", com)

        def exposed_set_freq(self, com, value):
            return simulation.windfreak("set_freq", com, value)

        def exposed_adjust_offset(self, com, value):
            return simulation.windfreak("adjust_offset", com, value)

    server = ThreadedServer(WindFreakService, hostname=host, port=port,
                            protocol_config={"allow_pickle": False})
    simulation.endpoint = "%s:%s" % (host, server.port)
    threading.Thread(target=server.start, name="windfreak-rpyc", daemon=True).start()
    return server
