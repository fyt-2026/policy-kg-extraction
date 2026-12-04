"""向量索引管理：本机 bge-small-zh（data/index/emb.npy）和云端向量模型（data/index/emb_<模型>_<维度>.npy）。

- 云端索引用 kb.llm.Client.embed 一批 10 段地算，同时最多 2 个请求；每算完 200 批存一次断点，中断后可以接着算。
- 算之前先估 token 和花费：token ≈ 字数 × 系数。系数用 30 段真实调用的 usage 校准（reports/embed_calibration.json），
  没校准时按 0.8 估（中文字和 token 大致 1:0.6~0.8，取偏高的值）。
"""
import asyncio
import json
import re
import threading
import time
from pathlib import Path

import numpy as np

from . import settings as S
from .llm import Client

ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "data" / "index"
CALIB = ROOT / "reports" / "embed_calibration.json"
DEFAULT_RATIO = 0.8
SAVE_EVERY = 200  # 批


def slug(model, dim):
    return re.sub(r"[^A-Za-z0-9.]+", "-", model) + f"_{int(dim)}"


def remote_path(model, dim):
    return INDEX / f"emb_{slug(model, dim)}.npy"


def meta_path(model, dim):
    return INDEX / f"emb_{slug(model, dim)}.meta.json"


def index_text(doc, chunk):
    return (doc["title"] + "\n" + chunk["text"])[:2000]


def read_meta(model, dim):
    p = meta_path(model, dim)
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return None


def ratio():
    try:
        return float(json.loads(CALIB.read_text(encoding="utf-8"))["tokens_per_char"])
    except (FileNotFoundError, KeyError, json.JSONDecodeError, ValueError):
        return None


def estimate(kb, model):
    chars = getattr(kb, "_index_chars", None)
    if chars is None:
        chars = sum(len(index_text(kb.docs[c["doc_id"]], c)) for c in kb.chunks)
        kb._index_chars = chars
    r = ratio()
    tokens = int(chars * (r or DEFAULT_RATIO))
    pin, _ = S.price_of(model)
    return {"chunks": len(kb.chunks), "chars": chars, "tokens": tokens, "ratio": r or DEFAULT_RATIO,
            "calibrated": r is not None, "cost_cny": round(tokens * pin / 1e6, 2), "price_per_m": pin,
            "minutes": round(len(kb.chunks) / 10 / 2 * 0.6 / 60, 1)}


class Job:
    """后台重建索引任务（单例）。"""

    def __init__(self):
        self.lock = threading.Lock()
        self.state = {"running": False}

    def status(self):
        with self.lock:
            return dict(self.state)

    def start(self, kb, cfg, on_done=None):
        with self.lock:
            if self.state.get("running"):
                return False
            self.state = {"running": True, "done": 0, "total": len(kb.chunks), "started": time.time(),
                          "model": cfg["embedding"]["model"], "dim": cfg["embedding"].get("dimensions", 1024),
                          "error": None}
        threading.Thread(target=self._run, args=(kb, cfg, on_done), daemon=True).start()
        return True

    def _run(self, kb, cfg, on_done):
        try:
            asyncio.run(build_remote(kb, cfg, progress=self._progress))
            with self.lock:
                self.state.update(running=False, finished=time.time())
            if on_done:
                on_done()
        except Exception as e:  # 记录给设置页看，不抛到线程外
            with self.lock:
                self.state.update(running=False, error=str(e)[:300])

    def _progress(self, done):
        with self.lock:
            self.state["done"] = done


JOB = Job()


async def build_remote(kb, cfg, progress=None, limit=None):
    """算全库（或前 limit 段）的云端向量，L2 归一化后存 float32。返回 meta。"""
    model, dim = cfg["embedding"]["model"], int(cfg["embedding"].get("dimensions", 1024))
    cli = Client(cfg)
    texts = [index_text(kb.docs[c["doc_id"]], c) for c in kb.chunks[:limit]]
    n = len(texts)
    part = remote_path(model, dim).with_suffix(".partial.npy")
    ckpt = remote_path(model, dim).with_suffix(".partial.json")
    done = 0
    if part.exists() and ckpt.exists():
        arr = np.load(part, mmap_mode="r+")
        done = json.loads(ckpt.read_text(encoding="utf-8"))["done"]
        if arr.shape != (n, dim):
            arr, done = None, 0
    else:
        arr = None
    if arr is None:
        arr = np.lib.format.open_memmap(part, mode="w+", dtype=np.float32, shape=(n, dim))
    import httpx
    from .llm import TIMEOUT
    t0 = time.time()
    tokens = 0
    bs = 10
    async with httpx.AsyncClient(timeout=TIMEOUT) as h:
        batches = list(range(done, n, bs))
        for k in range(0, len(batches), 2):  # 两批并发
            starts = batches[k:k + 2]
            res = await asyncio.gather(*[cli.embed(texts[s:s + bs], purpose="reindex", client=h) for s in starts])
            for s, vecs in zip(starts, res):
                arr[s:s + len(vecs)] = np.asarray(vecs, dtype=np.float32)
            done = min(n, starts[-1] + bs)
            if progress:
                progress(done)
            if (k // 2) % SAVE_EVERY == 0:
                arr.flush()
                ckpt.write_text(json.dumps({"done": done}), encoding="utf-8")
    arr.flush()
    full = np.array(arr, dtype=np.float32, copy=True)
    mm = getattr(arr, "_mmap", None)
    del arr
    if mm is not None:
        mm.close()  # Windows 上不关掉映射就删不了文件
    full /= np.maximum(np.linalg.norm(full, axis=1, keepdims=True), 1e-8)
    np.save(remote_path(model, dim), full)
    part.unlink(missing_ok=True)
    ckpt.unlink(missing_ok=True)
    from .llm import usage_summary  # 本次花费按日志里 purpose=reindex 的行汇总
    meta = {"model": model, "dim": dim, "n_chunks": n, "seconds": round(time.time() - t0, 1),
            "built_at": time.strftime("%Y-%m-%d %H:%M:%S"), "tokens": _reindex_tokens(t0),
            "usage_day": usage_summary()["day"]}
    pin, _ = S.price_of(model)
    meta["cost_cny"] = round(meta["tokens"] * pin / 1e6, 3)
    meta_path(model, dim).write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return meta


def _reindex_tokens(since):
    """本次运行（since 之后）的重建索引 token 数，按用量日志汇总。断点续跑时只算最后这一段。"""
    from .llm import USAGE_LOG
    since_s = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(since - 1))
    t = 0
    if USAGE_LOG.exists():
        for line in USAGE_LOG.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            if r.get("purpose") == "reindex" and r.get("ok") and r.get("ts", "") >= since_s:
                t += int(r.get("prompt_tokens", 0))
    return t
