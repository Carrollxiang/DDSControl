// DDS 草稿与按设备串行提交。依赖由页面注入，Node 下可独立测试。
"use strict";

class DeviceEditor {
  constructor({ getVersion, send, onChange = () => {}, onError = () => {} }) {
    Object.assign(this, { getVersion, send, onChange, onError });
    this.drafts = new Map();
    this.queues = new Map();
  }

  fieldId(deviceId, idx, key) { return JSON.stringify([deviceId, idx, key]); }

  queue(deviceId) {
    if (!this.queues.has(deviceId)) {
      this.queues.set(deviceId, { pending: new Map(), running: false, blocked: false, timer: null });
    }
    return this.queues.get(deviceId);
  }

  get(deviceId, idx, key) { return this.drafts.get(this.fieldId(deviceId, idx, key)); }

  edit(deviceId, idx, key, raw) {
    const id = this.fieldId(deviceId, idx, key);
    const previous = this.drafts.get(id);
    const draft = { deviceId, idx, key, raw,
      base: previous ? previous.base : this.getVersion(deviceId),
      generation: (previous?.generation || 0) + 1,
      status: previous?.status === "conflict" ? "conflict" : "editing" };
    this.drafts.set(id, draft);
    return draft;
  }

  submit(deviceId, idx, key, delay = 0) {
    const id = this.fieldId(deviceId, idx, key);
    const draft = this.drafts.get(id);
    if (!draft) return;
    const q = this.queue(deviceId);
    // 排队的是用户本次确认的值，后续仅键入的草稿不能被定时器自动写出。
    q.pending.set(id, { ...draft });
    draft.status = q.blocked ? "conflict" : "pending";
    if (!delay && q.timer) { clearTimeout(q.timer); q.timer = null; }
    if (!q.blocked && !q.running && !q.timer) {
      if (delay) q.timer = setTimeout(() => { q.timer = null; this.flush(deviceId); }, delay);
      else this.flush(deviceId);
    }
    this.onChange();
  }

  async flush(deviceId) {
    const q = this.queue(deviceId);
    if (q.running || q.blocked) return;
    q.running = true;
    try {
      while (q.pending.size && !q.blocked) {
        const [id, sent] = q.pending.entries().next().value;
        q.pending.delete(id);
        const draft = this.drafts.get(id);
        if (!draft) continue;
        if (draft.generation === sent.generation) draft.status = "sending";
        this.onChange();
        try {
          const result = await this.send(sent);
          // 只衔接本页面成功写入的版本；不能跳到其他客户端的新版本。
          for (const other of this.drafts.values()) {
            if (other.deviceId === deviceId && other.base === sent.base) {
              other.base = result.device_revision;
            }
          }
          for (const pending of q.pending.values()) {
            if (pending.base === sent.base) pending.base = result.device_revision;
          }
          if (q.pending.get(id)?.generation === sent.generation) q.pending.delete(id);
          const latest = this.drafts.get(id);
          if (latest?.generation === sent.generation) this.drafts.delete(id);
          else if (latest) latest.status = q.pending.has(id) ? "pending" : "editing";
        } catch (error) {
          q.blocked = true;
          if (!q.pending.has(id)) q.pending.set(id, sent);
          const latest = this.drafts.get(id);
          if (latest) latest.status = error.conflict ? "conflict" : "error";
          this.onError(error, deviceId);
        }
        this.onChange();
      }
    } finally {
      q.running = false;
      this.onChange();
    }
  }

  retry(deviceId) {
    const q = this.queue(deviceId);
    if (q.running) return;
    // 用户明确点击重试后，才采用最新设备版本。
    for (const d of this.drafts.values()) {
      if (d.deviceId === deviceId) d.base = this.getVersion(deviceId);
    }
    for (const pending of q.pending.values()) pending.base = this.getVersion(deviceId);
    q.blocked = false;
    return this.flush(deviceId);
  }

  discard(deviceId) {
    const q = this.queue(deviceId);
    if (q.running) return;
    if (q.timer) clearTimeout(q.timer);
    this.queues.delete(deviceId);
    for (const [id, d] of this.drafts) if (d.deviceId === deviceId) this.drafts.delete(id);
    this.onChange();
  }

  disconnect() {
    // 网络中断后请求结果可能未知；保留草稿，停止尚未发出的命令。
    for (const q of this.queues.values()) {
      if (q.timer) clearTimeout(q.timer);
      q.timer = null;
      q.blocked = true;
    }
    for (const d of this.drafts.values()) d.status = "conflict";
    this.onChange();
  }
}

if (typeof module !== "undefined" && module.exports) module.exports = { DeviceEditor };
