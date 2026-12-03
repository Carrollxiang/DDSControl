"use strict";
const assert = require("node:assert/strict");
const { DeviceEditor } = require("../static/editor.js");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const tick = () => new Promise(resolve => setImmediate(resolve));

async function run() {
  let versions = { A: 0, B: 0 };
  const calls = [];
  const replies = [];
  const editor = new DeviceEditor({
    getVersion: id => versions[id],
    send: draft => { calls.push(draft); return new Promise((resolve, reject) => replies.push({ resolve, reject })); },
  });
  // 同一设备两个字段排队，其他设备独立执行。
  editor.edit("A", 0, "freq", "100.");
  editor.submit("A", 0, "freq");
  editor.edit("A", 0, "phase", "0.5");
  editor.submit("A", 0, "phase");
  editor.edit("B", 0, "amp", "0.2");
  editor.submit("B", 0, "amp");
  assert.deepEqual(calls.map(d => d.deviceId), ["A", "B"]);
  // 在途请求不能清除后续手动输入。
  editor.edit("A", 0, "freq", "101.");
  replies[0].resolve({ device_revision: 1 });
  await tick();
  assert.equal(editor.get("A", 0, "freq").raw, "101.");
  assert.equal(editor.get("A", 0, "freq").base, 1);
  assert.equal(calls[2].key, "phase");
  assert.equal(calls[2].base, 1);
  replies[1].resolve({ device_revision: 1 });
  // 真实冲突保留草稿、停止队列；其他客户端版本不能被自动采用。
  versions.A = 8;
  replies[2].reject(Object.assign(new Error("conflict"), { conflict: true }));
  await tick();
  assert.equal(editor.get("A", 0, "phase").status, "conflict");
  assert.equal(editor.get("A", 0, "freq").base, 1);
  assert.equal(calls.length, 3);
  const retry = editor.retry("A");
  assert.equal(calls[3].base, 8);
  replies[3].resolve({ device_revision: 9 });
  await retry;
  assert.equal(editor.get("A", 0, "phase"), undefined);
  assert.equal(editor.get("A", 0, "freq").raw, "101.");
  // 方向键窗口合并最新值；断线取消尚未发送的命令。
  editor.edit("B", 1, "freq", "1");
  editor.submit("B", 1, "freq", 20);
  editor.edit("B", 1, "freq", "2");
  editor.submit("B", 1, "freq", 20);
  await new Promise(resolve => setTimeout(resolve, 30));
  assert.equal(calls[4].raw, "2");
  replies[4].resolve({ device_revision: 2 });
  await tick();
  editor.edit("B", 1, "freq", "3");
  editor.submit("B", 1, "freq", 20);
  editor.disconnect();
  await new Promise(resolve => setTimeout(resolve, 30));
  assert.equal(calls.length, 5);
  assert.equal(editor.get("B", 1, "freq").raw, "3");
  editor.discard("B");
  assert.equal(editor.get("B", 1, "freq"), undefined);
  editor.edit("B", 2, "freq", "10");
  editor.submit("B", 2, "freq", 20);
  // 排队后仅键入的新值应保留为草稿，不能未经 Enter 自动下发。
  editor.edit("B", 2, "freq", "11.");
  await new Promise(resolve => setTimeout(resolve, 30));
  assert.equal(calls[5].raw, "10");
  replies[5].resolve({ device_revision: 3 });
  await tick();
  assert.equal(editor.get("B", 2, "freq").raw, "11.");
  assert.equal(editor.get("B", 2, "freq").base, 3);
  // 旧全量快照不能让一个 DDS 回退，也不能阻止另一个 DDS 接受新状态。
  const context = vm.createContext({ Intl, setTimeout, clearTimeout });
  for (const name of ["editor.js", "app.js"]) {
    vm.runInContext(fs.readFileSync(path.join(__dirname, "../static", name), "utf8"), context);
  }
  vm.runInContext(`
    acceptSnapshot({status:"ready", devices:{A:{name:"a10"}, B:{name:"b1"}}, device_revisions:{A:10,B:1}});
    acceptSnapshot({status:"fault", devices:{A:{name:"a9"}, B:{name:"b2"}}, device_revisions:{A:9,B:2}});
  `, context);
  assert.equal(vm.runInContext("state.devices.A.name", context), "a10");
  assert.equal(vm.runInContext("state.devices.B.name", context), "b2");
  vm.runInContext(`acceptSnapshot({status:"ready", devices:{A:{name:"a11"}}, device_revisions:{A:11}}, false, false)`, context);
  assert.equal(vm.runInContext("state.status", context), "fault");
  vm.runInContext(`acceptSnapshot({status:"ready", devices:{A:{name:"restart"}}, device_revisions:{A:0}}, true)`, context);
  assert.equal(vm.runInContext("state.device_revisions.A", context), 0);
  console.log("DDS 编辑队列：串行、草稿、冲突、显式重试、合并与断线测试通过");
}
run().catch(error => { console.error(error); process.exitCode = 1; });
