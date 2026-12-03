"""真实浏览器 + fake DDS 的编辑回归；没有 Playwright 时跳过。"""
import asyncio
import threading
from pathlib import Path

import pytest

playwright = pytest.importorskip("playwright.sync_api")

from devices.generators.adiclockevals.control_service.config_store import ConfigStore
from devices.generators.adiclockevals.control_service.device_manager import FakeDeviceManager
from devices.generators.adiclockevals.control_service.hub import ControlHub
from devices.generators.adiclockevals.control_service.rpyc_service import AD9910RPyCService
from devices.generators.adiclockevals.control_service.web import build_app


def test_cross_device_typing_conflict_retry_and_reconnect(tmp_path):
    hub = ControlHub(FakeDeviceManager(device_ids=("0443", "0422")))
    hub.start()
    ready = threading.Event()
    server = {}

    def serve():
        import tornado.ioloop
        asyncio.set_event_loop(asyncio.new_event_loop())
        loop = tornado.ioloop.IOLoop.current()
        app = build_app(hub, ConfigStore(str(tmp_path)), str(Path(__file__).parents[1] / "static"))
        http = app.listen(0, address="127.0.0.1")
        server.update(loop=loop, http=http, port=next(iter(http._sockets.values())).getsockname()[1])
        ready.set()
        loop.start()
        http.stop()
        loop.close(all_fds=True)

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    assert ready.wait(5)
    try:
        with playwright.sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.add_init_script("window.NativeWS = WebSocket; window.WebSocket = class extends NativeWS { constructor(...args) { super(...args); window.testWS = this; } };")
            page.goto(f"http://127.0.0.1:{server['port']}/")
            field = page.locator('tr[data-profile="0"] input[data-key="freq"]')
            page.wait_for_function("document.querySelector('#status').textContent === 'ready'")
            page.select_option("#deviceSelect", "0422")
            field.fill("123.")
            field.evaluate("el => el.setSelectionRange(2, 3)")
            svc = AD9910RPyCService(hub)
            for i in range(10):
                assert svc.set_frequency(0x0443, 0, 100 + i)
            page.wait_for_function("state.device_revisions['0443'] === 10")
            assert field.input_value() == "123."
            assert field.evaluate("el => [el.selectionStart, el.selectionEnd]") == [2, 3]
            assert field.evaluate("el => el === document.activeElement")
            field.press("Enter")
            page.wait_for_function("state.device_revisions['0422'] === 1 && editor.drafts.size === 0")
            assert hub.get_state_snapshot()["devices"]["0422"]["profiles"][0]["freq"] == 123
            # 同一设备被外部修改：409 保留输入，重试前不写入。
            field.fill("124.5")
            assert svc.set_amplitude(0x0422, 0, 0.2)
            page.wait_for_function("state.device_revisions['0422'] === 2")
            field.press("Enter")
            page.locator("#retryDrafts").wait_for(state="visible")
            assert field.input_value() == "124.5"
            assert hub.get_state_snapshot()["devices"]["0422"]["profiles"][0]["freq"] == 123
            page.click("#retryDrafts")
            page.wait_for_function("state.device_revisions['0422'] === 3 && editor.drafts.size === 0")
            assert field.input_value() == "124.5"
            # 同一事件循环内连续提交两个字段，不应互相产生版本冲突。
            page.evaluate("""() => {
                for (const [key, value] of [['freq', '124.6'], ['phase', '0.3']]) {
                    const el = document.querySelector(`tr[data-profile="0"] input[data-key="${key}"]`);
                    el.value = value;
                    el.dispatchEvent(new Event('input', {bubbles:true}));
                    el.dispatchEvent(new KeyboardEvent('keydown', {key:'Enter',bubbles:true}));
                }
            }""")
            page.wait_for_function("state.device_revisions['0422'] === 5 && editor.drafts.size === 0")
            assert hub.get_state_snapshot()["devices"]["0422"]["profiles"][0]["phase"] == 0.3
            # 切换设备仍保存未提交的输入；放弃恢复已应用值。
            field.fill("125.")
            page.select_option("#deviceSelect", "0443")
            page.select_option("#deviceSelect", "0422")
            assert field.input_value() == "125."
            page.click("#discardDrafts")
            assert field.input_value() == "124.6"
            # 重启后版本归零：新 WebSocket 首帧替换状态，草稿仍保留。
            field.fill("126.")
            hub.stop()
            hub.start()
            page.evaluate("testWS.close()")
            page.wait_for_function("connected && state.device_revisions['0422'] === 0")
            assert field.input_value() == "126."
            assert not errors, errors
            browser.close()
    finally:
        server["loop"].add_callback(server["loop"].stop)
        thread.join(5)
        hub.stop()
