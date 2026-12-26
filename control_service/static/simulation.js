"use strict";

// Fake-only panel. Poll readings without replacing unsubmitted operator input.
(async function () {
  const el = id => document.getElementById(id);
  let snapshot;
  async function request(data) {
    const response = await fetch("/api/simulation", data === undefined ? {} : {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
    });
    if (response.status === 404 && snapshot === undefined) return false;
    const body = await response.json();
    if (!response.ok) throw new Error(body.error || "模拟服务请求失败");
    snapshot = body;
    const state = body.ports[el("windCom").value] || Object.values(body.ports)[0];
    el("windEndpoint").textContent = body.windfreak_endpoint;
    el("windState").textContent = `设定 ${state.setpoint_mhz}，偏置 ${state.offset_mhz}，输出 ${state.freq_mhz} MHz`;
    el("faultState").textContent = `WindFreak=${body.faults.windfreak_reply}，DDS=${body.faults.dds_reply}，缺少幅度方法=${body.faults.missing_amplitude}`;
    return true;
  }
  function fillWind() {
    const state = snapshot.ports[el("windCom").value];
    el("windSetpoint").value = state.setpoint_mhz;
    el("windOffset").value = state.offset_mhz;
  }
  async function apply(data) {
    try {
      await request(data);
      el("simulationMessage").textContent = "已应用";
    } catch (error) {
      el("simulationMessage").textContent = error.message;
    }
  }
  try {
    if (!await request()) return;
    el("simulationPanel").hidden = false;
    for (const com of Object.keys(snapshot.ports)) el("windCom").add(new Option(com, com));
    fillWind();
    el("windReply").value = snapshot.faults.windfreak_reply;
    el("ddsReply").value = snapshot.faults.dds_reply;
    el("missingAmplitude").checked = snapshot.faults.missing_amplitude;
    el("windCom").addEventListener("change", () => { fillWind(); request().catch(() => {}); });
    el("windForm").addEventListener("submit", event => {
      event.preventDefault();
      apply({ windfreak: { com: el("windCom").value,
        setpoint_mhz: Number(el("windSetpoint").value), offset_mhz: Number(el("windOffset").value) } });
    });
    el("faultForm").addEventListener("submit", event => {
      event.preventDefault();
      apply({ faults: { windfreak_reply: el("windReply").value,
        dds_reply: el("ddsReply").value, missing_amplitude: el("missingAmplitude").checked } });
    });
    setInterval(() => request().catch(() => {
      el("simulationMessage").textContent = "模拟服务连接中断";
    }), 1000);
  } catch (error) {
    el("simulationMessage").textContent = error.message;
  }
})();
