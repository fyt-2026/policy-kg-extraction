"""第 1 步：下载中国政府网「国务院政策文件库 · 国务院文件」。

数据源：https://www.gov.cn/zhengce/zhengceku/ （列表接口 sousuo.www.gov.cn/search-gov/data）
robots.txt 未禁止 /zhengce/；本脚本限速（4 线程，每请求间隔 >=0.3s），可断点续跑。

输出：
  data/raw/list.jsonl          列表接口返回的每条记录（含 url、发文字号、主题分类、发布时间）
  data/raw/html/<id>.html.gz   每篇文件的原始网页（gzip）
  data/raw/crawl_log.json      抓取统计
"""
import gzip
import json
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

from common import RAW, ensure_dirs

LIST_URL = (
    "https://sousuo.www.gov.cn/search-gov/data?t=zhengcelibrary_gw&q=&timetype=timeqb&mintime=&maxtime="
    "&sort=pubtime&sortType=1&searchfield=title&pcodeJiguan=&childtype=&subchildtype=&tsbq=&pubtimeyear="
    "&puborg=&pcodeYear=&pcodeNum=&filetype=&p={p}&n={n}&inpro=&bmfl=&dup=&orpro=&type=gwyzcwjk"
)
UA = "Mozilla/5.0 (research crawler for a personal knowledge-graph demo; low rate)"
PAGE = 50
WORKERS = 4
_lock = threading.Lock()
_last = [0.0]


def polite_get(sess, url, timeout=25, tries=4):
    for k in range(tries):
        with _lock:  # 全局限速：任意两次请求间隔 >= 0.3s
            wait = 0.3 - (time.time() - _last[0])
            if wait > 0:
                time.sleep(wait)
            _last[0] = time.time()
        try:
            r = sess.get(url, timeout=timeout, headers={"User-Agent": UA})
            if r.status_code == 200:
                return r
            if r.status_code == 404:
                return r
        except requests.RequestException:
            pass
        time.sleep(2 ** k + random.random())
    return None


def fetch_list(sess):
    out = RAW / "list.jsonl"
    if out.exists() and out.stat().st_size > 0:
        rows = [json.loads(l) for l in out.open(encoding="utf-8")]
        print(f"list cached: {len(rows)}")
        return rows
    r = polite_get(sess, LIST_URL.format(p=1, n=PAGE))
    total = r.json()["searchVO"]["totalCount"]
    pages = (total + PAGE - 1) // PAGE
    rows, seen = [], set()
    for p in range(1, pages + 1):
        r = polite_get(sess, LIST_URL.format(p=p, n=PAGE))
        if r is None:
            print("list page failed", p)
            continue
        for it in r.json()["searchVO"]["listVO"]:
            if it["id"] in seen:
                continue
            seen.add(it["id"])
            rows.append(it)
        if p % 10 == 0:
            print(f"list page {p}/{pages}  rows={len(rows)}", flush=True)
    with out.open("w", encoding="utf-8") as f:
        for it in rows:
            f.write(json.dumps(it, ensure_ascii=False) + "\n")
    print(f"list total reported={total} fetched={len(rows)}")
    return rows


def fetch_one(sess, it):
    path = RAW / "html" / f"{it['id']}.html.gz"
    if path.exists():
        return "cached"
    r = polite_get(sess, it["url"])
    if r is None:
        return "fail"
    if r.status_code != 200:
        return f"http{r.status_code}"
    r.encoding = "utf-8"
    with gzip.open(path, "wt", encoding="utf-8") as f:
        f.write(r.text)
    return "ok"


def main():
    ensure_dirs()
    (RAW / "html").mkdir(parents=True, exist_ok=True)
    sess = requests.Session()
    t0 = time.time()
    rows = fetch_list(sess)
    stats = {}
    with ThreadPoolExecutor(WORKERS) as ex:
        futs = [ex.submit(fetch_one, sess, it) for it in rows]
        for i, f in enumerate(as_completed(futs), 1):
            s = f.result()
            stats[s] = stats.get(s, 0) + 1
            if i % 200 == 0:
                print(f"detail {i}/{len(rows)} {stats} {time.time()-t0:.0f}s", flush=True)
    log = {"list_rows": len(rows), "detail_status": stats, "seconds": round(time.time() - t0, 1),
           "finished_at": time.strftime("%Y-%m-%d %H:%M:%S")}
    (RAW / "crawl_log.json").write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding="utf-8")
    print(log)


if __name__ == "__main__":
    main()
