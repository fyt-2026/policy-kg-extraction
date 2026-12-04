"""调用大模型 / 向量 / 重排接口的薄封装（httpx，OpenAI 兼容协议 + DashScope 重排接口）。

- 每次调用前重新读设置和 Key（kb.settings.load），Key 不合格就抛 NotConfigured，调用方走降级。
- 每次调用写一行 logs/llm_usage.jsonl：时间、类型、模型、token 数、耗时、成功与否、用途。不记内容、不记 Key。
- 运行时护栏：每个会话每分钟约 20 次、全站每天 500 次和 3 元、累计花费上限 50 元；每个外呼都有超时；
  同时最多 2 个外呼；429 / 5xx 退避重试。
- transport 参数用于单元测试注入 httpx.MockTransport，生产环境为 None。
"""
import asyncio
import json
import threading
import time
import weakref
from collections import defaultdict, deque
from datetime import datetime
from pathlib import Path

import httpx

from . import settings as S

ROOT = Path(__file__).resolve().parents[1]
USAGE_LOG = ROOT / "logs" / "llm_usage.jsonl"
TIMEOUT = httpx.Timeout(connect=6.0, read=60.0, write=10.0, pool=10.0)
EMBED_BATCH = {"text-embedding-v4": 10, "text-embedding-v3": 10}  # 每批最多 10 行（文档上限）


class NotConfigured(Exception):
    """没有可用的 Key / 接口地址，或者这一节被关掉了。message 是给人看的中文。"""


class LimitReached(Exception):
    """触发了频率、每日次数 / 花费或累计花费上限。"""


class ProviderError(Exception):
    """接口返回错误或超时。kind: access_denied / rate_limited / auth / timeout / network / other"""

    def __init__(self, msg, kind="other", status=None):
        super().__init__(msg)
        self.kind = kind
        self.status = status


_lock = threading.Lock()
_session_calls = defaultdict(deque)
MAX_PARALLEL = 2  # 同时最多 2 个外呼，避免触发限流
RETRIES = 3       # 429 / 5xx 退避重试次数（1s、2s、4s，或按 Retry-After，最多等 10 秒）
_sems = weakref.WeakKeyDictionary()  # 每个事件循环一个信号量（离线脚本每次 asyncio.run 都是新循环）


def _sem():
    loop = asyncio.get_running_loop()
    s = _sems.get(loop)
    if s is None:
        s = _sems[loop] = asyncio.Semaphore(MAX_PARALLEL)
    return s


def _backoff(r, attempt):
    try:
        return min(10.0, float(r.headers.get("retry-after", "")))
    except ValueError:
        return float(2 ** attempt)


async def _post_retry(h, url, **kw):
    """POST，遇到 429 或 5xx 时退避重试。返回最后一次的响应。"""
    r = None
    for attempt in range(RETRIES + 1):
        async with _sem():
            r = await h.post(url, **kw)
        if (r.status_code != 429 and r.status_code < 500) or attempt == RETRIES:
            return r
        await asyncio.sleep(_backoff(r, attempt))
    return r


def _today():
    return datetime.now().strftime("%Y-%m-%d")


_usage_cache = {}
BATCH_PURPOSES = ("reindex", "calibrate", "eval_")


def usage_summary(day=None, path=None):
    """读用量日志：今天的调用次数、token、估算花费，以及累计花费。按文件大小缓存，日志没变就不重读。"""
    p = Path(path or USAGE_LOG)
    day = day or _today()
    try:
        sig = (str(p), p.stat().st_size, day)
    except FileNotFoundError:
        sig = None
    if sig and _usage_cache.get("sig") == sig:
        return dict(_usage_cache["val"])
    out = {"day": day, "calls": 0, "failed": 0, "prompt_tokens": 0, "completion_tokens": 0, "cost_cny": 0.0,
           "total_cost_cny": 0.0, "total_calls": 0, "by_kind": {}, "online_calls": 0, "online_cost_cny": 0.0,
           "batch_cost_cny": 0.0}
    if sig is None:
        return out
    for line in p.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            continue
        c = float(r.get("cost_cny", 0))
        out["total_cost_cny"] += c
        out["total_calls"] += 1
        batch = str(r.get("purpose", "")).startswith(BATCH_PURPOSES)
        if batch:
            out["batch_cost_cny"] += c
        if r.get("ts", "").startswith(day):
            if not batch:
                out["online_calls"] += 1
                out["online_cost_cny"] += c
            out["calls"] += 1
            out["failed"] += 0 if r.get("ok") else 1
            out["prompt_tokens"] += int(r.get("prompt_tokens", 0))
            out["completion_tokens"] += int(r.get("completion_tokens", 0))
            out["cost_cny"] += c
            k = out["by_kind"].setdefault(r.get("kind", "?"), {"calls": 0, "tokens": 0, "cost_cny": 0.0})
            k["calls"] += 1
            k["tokens"] += int(r.get("prompt_tokens", 0)) + int(r.get("completion_tokens", 0))
            k["cost_cny"] = round(k["cost_cny"] + c, 5)
    for k in ("cost_cny", "total_cost_cny", "online_cost_cny", "batch_cost_cny"):
        out[k] = round(out[k], 4)
    _usage_cache.update(sig=sig, val=dict(out))
    return out


def log_usage(kind, model, prompt_tokens, completion_tokens, ms, ok, purpose="", path=None):
    pin, pout = S.price_of(model)
    cost = (prompt_tokens * pin + completion_tokens * pout) / 1e6
    row = {"ts": datetime.now().isoformat(timespec="seconds"), "kind": kind, "model": model,
           "prompt_tokens": int(prompt_tokens or 0), "completion_tokens": int(completion_tokens or 0),
           "ms": round(ms, 1), "ok": bool(ok), "purpose": purpose[:40], "cost_cny": round(cost, 6)}
    p = Path(path or USAGE_LOG)
    p.parent.mkdir(parents=True, exist_ok=True)
    with _lock, open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return row


def check_limits(session=None, path=None, n=1):
    """调用前检查护栏；超限抛 LimitReached（中文说明）。session=None 表示离线脚本，只查累计花费。"""
    u = usage_summary(path=path)
    L = S.LIMITS
    if u["total_cost_cny"] >= L["budget_cny"]:
        raise LimitReached(f"模型调用累计花费已到上限 {L['budget_cny']:.0f} 元，已暂停调用")
    if session is None:
        return
    # 每日上限只算网页上的在线调用；重建索引、评测这类离线批处理另算（它们受累计上限约束，跑之前先估算花费）
    if u["online_calls"] + n > L["daily_calls"]:
        raise LimitReached(f"今天的模型调用已达 {L['daily_calls']} 次上限，明天再试")
    if u["online_cost_cny"] >= L["daily_cost_cny"]:
        raise LimitReached(f"今天的模型花费已达 {L['daily_cost_cny']:.0f} 元上限，明天再试")
    now = time.time()
    with _lock:
        q = _session_calls[session]
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) + n > L["per_session_per_min"]:
            raise LimitReached("提问太频繁了，请过一分钟再试")
        for _ in range(n):
            q.append(now)


def error_from_response(r, model=""):
    """把接口错误翻成中文，并区分：Key 白名单不允许（403）/ 限流（429）/ Key 无效（401）/ 其他。"""
    try:
        j = r.json()
        e = j.get("error") or {}
        msg = (e.get("message") if isinstance(e, dict) else str(e)) or j.get("message") or ""
        code = (e.get("code") if isinstance(e, dict) else "") or j.get("code") or ""
    except Exception:
        msg, code = r.text[:200], ""
    low = f"{code} {msg}".lower()
    if r.status_code == 403 or "access denied" in low or "access_denied" in low:
        return ProviderError(f"这把 Key 没有开通模型 {model} 的权限（Key 设了模型白名单，返回 403）。"
                             f"请换成白名单里的模型，或在百炼控制台放开这个模型", "access_denied", r.status_code)
    if r.status_code == 429:
        return ProviderError("调用太频繁，被百炼限流了（429），已自动重试仍未成功，请稍后再试", "rate_limited", 429)
    if r.status_code == 401:
        return ProviderError("Key 无效或已失效（401），请检查设置里的 Key", "auth", 401)
    return ProviderError(f"接口返回 {r.status_code}：{msg[:160]}", "other", r.status_code)


class Client:
    def __init__(self, cfg=None, transport=None, session=None, usage_path=None, tag=""):
        self.tag = tag  # 用量日志里 purpose 的前缀；离线评测传 eval_，不占网页的每日额度
        self.last = {"in": 0, "out": 0}
        self.cfg = cfg or S.load()
        self.transport = transport
        self.session = session
        self.usage_path = usage_path

    def _need(self, sec):
        ok, why = S.section_ready(self.cfg, sec)
        if not ok:
            raise NotConfigured(why)
        return self.cfg[sec]

    def ready(self, sec):
        return S.section_ready(self.cfg, sec)[0]

    def model(self, sec):
        return self.cfg[sec]["model"]

    def _client(self):
        return httpx.AsyncClient(timeout=TIMEOUT, transport=self.transport, follow_redirects=False)

    @staticmethod
    def _headers(c):
        return {"Authorization": f"Bearer {c['api_key']}", "Content-Type": "application/json"}

    @staticmethod
    def _net_error(e, what):
        if isinstance(e, httpx.TimeoutException):
            return ProviderError(f"{what}接口超时", "timeout")
        return ProviderError(f"连不上{what}接口：{type(e).__name__}", "network")

    # ---------- chat ----------
    def _chat_body(self, c, messages, max_tokens, json_mode, stream, temperature):
        body = {"model": c["model"], "messages": messages, "max_tokens": max_tokens, "temperature": temperature,
                "stream": stream}
        if c["provider"] == "bailian":
            body["enable_thinking"] = False  # qwen4-max 默认开思考，思考 token 按输出价计费，这里关掉
        if json_mode and c["provider"] != "bailian":
            # 百炼的 qwen4-max 开 json_object 模式时，实测会输出和提示词无关的 JSON 结构（问题理解 3 次里 3 次），
            # 关掉后同样的提示词能稳定按格式输出。所以百炼只靠提示词约束格式，再由 kb.rag 的解析函数校验。
            body["response_format"] = {"type": "json_object"}
        if stream:
            body["stream_options"] = {"include_usage": True}
        return body

    async def chat(self, messages, max_tokens=600, json_mode=False, temperature=0.2, purpose="chat"):
        c = self._need("llm")
        check_limits(self.session, self.usage_path)
        t = time.perf_counter()
        ok, pt, ct = False, 0, 0
        try:
            async with self._client() as h:
                r = await _post_retry(h, c["base_url"].rstrip("/") + "/chat/completions", headers=self._headers(c),
                                      json=self._chat_body(c, messages, max_tokens, json_mode, False, temperature))
            if r.status_code != 200:
                raise error_from_response(r, c["model"])
            j = r.json()
            u = j.get("usage") or {}
            pt, ct = u.get("prompt_tokens", 0), u.get("completion_tokens", 0)
            ok = True
            return j["choices"][0]["message"].get("content") or ""
        except httpx.HTTPError as e:
            raise self._net_error(e, "大模型") from e
        finally:
            self.last = {"in": int(pt or 0), "out": int(ct or 0)}  # 最近一次调用的 token 数，给界面显示
            log_usage("chat", c["model"], pt, ct, (time.perf_counter() - t) * 1000, ok, self.tag + purpose, self.usage_path)

    async def chat_stream(self, messages, max_tokens=700, temperature=0.2, purpose="answer"):
        """异步生成器：逐段 yield 文本。开始输出之前遇到 429/5xx 会退避重试。结束时写用量。"""
        c = self._need("llm")
        check_limits(self.session, self.usage_path)
        t = time.perf_counter()
        ok, pt, ct = False, 0, 0
        url = c["base_url"].rstrip("/") + "/chat/completions"
        body = self._chat_body(c, messages, max_tokens, False, True, temperature)
        try:
            async with self._client() as h:
                for attempt in range(RETRIES + 1):
                    async with _sem():
                        async with h.stream("POST", url, headers=self._headers(c), json=body) as r:
                            if r.status_code != 200:
                                await r.aread()
                                if (r.status_code == 429 or r.status_code >= 500) and attempt < RETRIES:
                                    wait = _backoff(r, attempt)
                                else:
                                    raise error_from_response(r, c["model"])
                            else:
                                wait = None
                                async for line in r.aiter_lines():
                                    if not line.startswith("data:"):
                                        continue
                                    data = line[5:].strip()
                                    if data == "[DONE]":
                                        break
                                    try:
                                        j = json.loads(data)
                                    except json.JSONDecodeError:
                                        continue
                                    if j.get("usage"):
                                        pt = j["usage"].get("prompt_tokens", pt)
                                        ct = j["usage"].get("completion_tokens", ct)
                                    for ch in j.get("choices") or []:
                                        piece = (ch.get("delta") or {}).get("content")
                                        if piece:
                                            yield piece
                    if wait is None:
                        break
                    await asyncio.sleep(wait)
            ok = True
        except httpx.HTTPError as e:
            raise self._net_error(e, "大模型") from e
        finally:
            self.last = {"in": int(pt or 0), "out": int(ct or 0)}  # 最近一次调用的 token 数，给界面显示
            log_usage("chat", c["model"], pt, ct, (time.perf_counter() - t) * 1000, ok, self.tag + purpose, self.usage_path)

    # ---------- embedding ----------
    async def embed(self, texts, purpose="query", batch=None, client=None):
        """返回向量列表（未归一化）。client: 复用的 httpx.AsyncClient（批量重建索引时用）。"""
        c = self._need("embedding")
        out = []
        bs = batch or EMBED_BATCH.get(c["model"], 10)
        own = client is None
        h = client or self._client()
        try:
            for i in range(0, len(texts), bs):
                part = texts[i:i + bs]
                check_limits(self.session, self.usage_path)
                t = time.perf_counter()
                ok, pt = False, 0
                try:
                    body = {"model": c["model"], "input": part, "encoding_format": "float"}
                    if c.get("dimensions"):
                        body["dimensions"] = int(c["dimensions"])
                    r = await _post_retry(h, c["base_url"].rstrip("/") + "/embeddings", headers=self._headers(c),
                                          json=body)
                    if r.status_code != 200:
                        raise error_from_response(r, c["model"])
                    j = r.json()
                    pt = (j.get("usage") or {}).get("total_tokens", 0)
                    data = sorted(j["data"], key=lambda d: d["index"])
                    out += [d["embedding"] for d in data]
                    ok = True
                except httpx.HTTPError as e:
                    raise self._net_error(e, "向量") from e
                finally:
                    log_usage("embed", c["model"], pt, 0, (time.perf_counter() - t) * 1000, ok, self.tag + purpose,
                              self.usage_path)
        finally:
            if own:
                await h.aclose()
        return out

    # ---------- rerank ----------
    async def rerank(self, query, documents, top_n=None, purpose="rerank"):
        """返回 [(原序号, 分数)]，按分数从高到低。"""
        c = self._need("rerank")
        check_limits(self.session, self.usage_path)
        t = time.perf_counter()
        ok, pt = False, 0
        try:
            body = {"model": c["model"], "input": {"query": query, "documents": documents},
                    "parameters": {"top_n": top_n or len(documents),
                                   "instruct": "Given a question about Chinese government policy documents, "
                                               "retrieve passages that answer the question."}}
            async with self._client() as h:
                r = await _post_retry(h, c["base_url"], headers=self._headers(c), json=body)
            if r.status_code != 200:
                raise error_from_response(r, c["model"])
            j = r.json()
            pt = (j.get("usage") or {}).get("total_tokens", 0)
            res = (j.get("output") or {}).get("results") or j.get("results") or []
            ok = True
            return [(int(x["index"]), float(x["relevance_score"])) for x in res]
        except httpx.HTTPError as e:
            raise self._net_error(e, "重排") from e
        finally:
            self.last = {"in": int(pt or 0), "out": 0}
            log_usage("rerank", c["model"], pt, 0, (time.perf_counter() - t) * 1000, ok, self.tag + purpose, self.usage_path)

    # ---------- 测试连接 ----------
    async def test(self, sec):
        t = time.perf_counter()
        if sec == "llm":
            txt = await self.chat([{"role": "user", "content": "只回复一个字：好"}], max_tokens=4,
                                  purpose="settings_test")
            detail = f"回复 “{txt[:10]}”"
        elif sec == "embedding":
            v = await self.embed(["测试"], purpose="settings_test")
            detail = f"{len(v[0])}d"
        elif sec == "rerank":
            r = await self.rerank("婚姻登记", ["婚姻登记条例", "盐业管理条例"], purpose="settings_test")
            detail = f"top1 #{r[0][0] + 1} · {r[0][1]:.2f}"
        else:
            raise ValueError(sec)
        return {"ok": True, "ms": round((time.perf_counter() - t) * 1000), "detail": detail}
