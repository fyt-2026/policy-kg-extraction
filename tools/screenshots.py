"""给每个页面截图（调用本机已装的 Edge，不另装浏览器）。先启动服务。
用法：.venv\\Scripts\\python tools\\screenshots.py [前缀 v2] [地址 http://127.0.0.1:8780]
会真实提一次问题、生成一份摘要（约 0.1 元）。
"""
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "screenshots"
SKIP_ASK = "--skip-ask" in sys.argv  # 只截不花钱的页面（不提问；文件摘要已缓存时也不花钱）
ARGS = [a for a in sys.argv[1:] if a != "--skip-ask"]
PREFIX = ARGS[0] if len(ARGS) > 0 else "v2"
BASE = ARGS[1] if len(ARGS) > 1 else "http://127.0.0.1:8780"
Q = ARGS[2] if len(ARGS) > 2 else "网约车平台要承担哪些责任？"
import os  # noqa: E402
W, HH = int(os.environ.get("SHOT_W", 1440)), int(os.environ.get("SHOT_H", 900))
DOC = "18064115"  # 婚姻登记条例（2003）


def shot(page, name, h=None):
    if h:
        page.set_viewport_size({"width": W, "height": max(h, HH)})
    page.wait_for_timeout(500)
    p = OUT / f"{PREFIX}_{name}.png"
    page.screenshot(path=str(p))
    print(p.name)
    page.set_viewport_size({"width": W, "height": HH})


def main():
    OUT.mkdir(exist_ok=True)
    with sync_playwright() as pw:
        b = pw.chromium.launch(channel="msedge", headless=True, args=["--use-angle=swiftshader", "--enable-unsafe-swiftshader"])
        page = b.new_page(viewport={"width": W, "height": HH}, device_scale_factor=1)
        page.goto(BASE + "/", wait_until="networkidle")
        shot(page, "01_login")
        page.fill("#u", "fyt2026")
        page.fill("#p", "fyt2026")
        page.click("#submit")
        page.wait_for_selector("#examples .row", timeout=60000)
        page.wait_for_timeout(800)
        shot(page, "02_ask_home")
        if SKIP_ASK:
            return rest(page)
        page.fill("#ask-input", Q)
        page.click("#ask-form button[type=submit]")
        page.wait_for_function("document.querySelector('#answer-text') && document.querySelector('#answer-text').innerText.length > 40", timeout=90000)
        shot(page, "03_ask_streaming")
        page.wait_for_selector("#step-verify.done, #step-verify.warn", timeout=120000)
        page.wait_for_timeout(800)
        shot(page, "04_ask_done", 1500)
        page.click("#trace summary")
        page.evaluate("document.querySelector('#view').scrollTo(0, 99999)")
        shot(page, "05_ask_trace", 1100)
        page.evaluate("document.querySelector('#view').scrollTo(0, 0)")
        page.click(".cite[data-n='1']")
        page.wait_for_selector(".passage", timeout=20000)
        shot(page, "06_ask_source_sheet")
        page.keyboard.press("Escape")
        rest(page)
        b.close()


def rest(page):
    if True:
        page.goto(BASE + "/#/docs?q=" + "营商环境")
        page.wait_for_selector(".doc-row", timeout=30000)
        shot(page, "07_docs", 1100)
        page.goto(BASE + f"/#/doc/{DOC}")
        page.wait_for_selector("#summary", timeout=30000)
        if page.query_selector("#gen-sum"):
            page.click("#gen-sum")
            page.wait_for_selector("#summary ol", timeout=60000)
        page.wait_for_timeout(1500)
        shot(page, "08_doc", 1200)

        page.goto(BASE + "/#/graph")
        page.wait_for_selector(".graph-canvas.ready", timeout=60000)
        page.wait_for_timeout(2500)
        shot(page, "09_graph")
        page.goto(BASE + "/#/graph?node=" + "doc%3A" + DOC)
        page.wait_for_selector(".sheet.open .sheet-actions", timeout=30000)
        page.wait_for_timeout(1500)
        shot(page, "10_graph_focus")
        page.goto(BASE + "/#/graph?node=" + "doc%3A" + DOC + "&ego=1")
        page.wait_for_timeout(3000)
        shot(page, "11_graph_ego")

        page.goto(BASE + "/#/eval")
        page.wait_for_selector(".eval-sec", timeout=30000)
        page.wait_for_timeout(1200)
        shot(page, "12_eval", 2600)
        page.goto(BASE + "/#/settings")
        page.wait_for_selector(".set-sec", timeout=30000)
        shot(page, "13_settings", 2300)
        page.goto(BASE + "/#/monitor")
        page.wait_for_selector(".metric", timeout=30000)
        shot(page, "14_monitor", 1600)


if __name__ == "__main__":
    t = time.time()
    main()
    print(f"{time.time() - t:.0f}s")
