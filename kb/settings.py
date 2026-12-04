"""模型设置：默认值 + 本地覆盖文件 + API Key 读取与脱敏。

- 默认全部走阿里云百炼（DashScope）按量付费接口。
- 覆盖写到 config/settings.local.json（不在 web/ 下，永远不会被静态服务发出去，已在 .gitignore 里）。
- 默认 Key 从 fyt-job/secrets/dashscope.env 读，每次调用时重新读（用户填好 Key 后不用改代码、不用重启）。
  这个文件只读不写。
- 只有"按量付费 Key（sk- 开头，但不是 sk-sp-）+ dashscope.aliyuncs.com 接口"才算配置好。
  sk-sp- 是百炼 Token Plan 专用 Key：条款不允许用于自动化服务、批处理和多人共用，而且只能配 token-plan 接口，
  所以这里一律当作"没有可用的 Key"处理。
- Key 永远不回传给浏览器，只给脱敏形式（sk-****abcd）。
"""
import json
import os
import threading
from copy import deepcopy
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
CONFIG_DIR = ROOT / "config"
LOCAL_FILE = CONFIG_DIR / "settings.local.json"
SECRET_FILE = Path(os.environ.get("KGKB_SECRET_FILE",
                                  ROOT.parent / "secrets" / "dashscope.env"))

DASHSCOPE_OPENAI = "https://dashscope.aliyuncs.com/compatible-mode/v1"
DASHSCOPE_RERANK = "https://dashscope.aliyuncs.com/api/v1/services/rerank/text-rerank/text-rerank"

# 默认模型：这把 Key 设了模型白名单，只开放了下面三个（2026-12-03 实测，其余返回 403 Access denied by API-Key
# restrictions）。名称、接口、北京地域原价按百炼文档核对过。
DEFAULTS = {
    "llm": {"provider": "bailian", "base_url": DASHSCOPE_OPENAI, "model": "qwen4-max"},
    "rerank": {"provider": "bailian", "base_url": DASHSCOPE_RERANK, "model": "qwen3-rerank"},
    "embedding": {"provider": "bailian", "base_url": DASHSCOPE_OPENAI, "model": "text-embedding-v4",
                  "dimensions": 1024},
}
SECTIONS = tuple(DEFAULTS)
PROVIDERS = {
    "llm": ["bailian", "openai_compatible", "off"],
    "rerank": ["bailian", "off"],
    "embedding": ["bailian", "openai_compatible", "local"],
}
LOCAL_EMBED_MODEL = "BAAI/bge-small-zh-v1.5"

# 元 / 百万 token（北京地域原价，不含限时优惠）。来源：百炼各模型详情页，2026-12-03 查。
PRICES = {
    "qwen4-max": (10.0, 30.0),   # 非思考模式与思考模式同价；本应用固定关闭思考
    "qwen3-rerank": (0.5, 0.0),
    "qwen-flash": (0.15, 1.5),
    "qwen3.8-flash": (0.8, 2.7),
    "qwen3.7-text-embedding-flash": (0.125, 0.0),
    "qwen3.7-text-embedding": (0.5, 0.0),
    "text-embedding-v4": (0.5, 0.0),
    "text-embedding-v3": (0.5, 0.0),
    "qwen3.7-text-rerank": (0.5, 0.0),
}
UNKNOWN_PRICE = (10.0, 30.0)  # 价格表里没有的模型按旗舰价估，宁可高估

BLOCKED_HOST_PARTS = ("token-plan.", "coding.dashscope.")  # Token Plan / Coding Plan 只给编程工具用，不给后端服务
# 护栏。qwen4-max 是旗舰价（输入 10 元/百万 token），一次完整问答约 0.08 元，所以除了次数上限再加一道每日花费上限。
# budget_cny 是累计上限（按 logs/llm_usage.jsonl 估算），到了就停止一切外呼，要继续得手动调高。
LIMITS = {"max_question_chars": 200, "per_session_per_min": 20, "daily_calls": 500, "daily_cost_cny": 3.0,
          "budget_cny": 50.0}

_lock = threading.Lock()


def price_of(model):
    return PRICES.get(model, UNKNOWN_PRICE)


def read_secret_file(path=None):
    """读 KEY=VALUE 文件：跳过空行和 # 开头的行，去掉首尾空白和可选引号。只返回 DASHSCOPE_API_KEY 的值（可能是空串）。"""
    p = Path(path or SECRET_FILE)
    try:
        text = p.read_text(encoding="utf-8-sig")
    except (FileNotFoundError, PermissionError, OSError):
        return ""
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        if k.strip().removeprefix("export ").strip() == "DASHSCOPE_API_KEY":
            v = v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                v = v[1:-1].strip()
            return v
    return ""


def key_status(key, provider="bailian"):
    """返回 (可用?, 状态码, 给人看的说明)。"""
    k = (key or "").strip()
    if not k:
        return False, "missing", "未配置模型密钥"
    if k.startswith("sk-sp-"):
        return False, "token_plan", "这是 Token Plan 专用 key，不能用于本应用，请换成按量付费的 API key（sk- 开头）"
    if provider == "bailian" and not k.startswith("sk-"):
        return False, "invalid", "百炼按量付费的 API key 以 sk- 开头，这个看起来不是"
    if any(c.isspace() for c in k):
        return False, "invalid", "key 里有空格或换行，请检查是否粘贴完整"
    return True, "ok", "已配置"


def base_url_status(url, provider):
    try:
        u = urlparse(url or "")
    except ValueError:
        return False, "接口地址格式不对"
    host = (u.hostname or "").lower()
    if u.scheme != "https" or not host:
        return False, "接口地址必须以 https:// 开头"
    if any(p in host for p in BLOCKED_HOST_PARTS):
        return False, "这是 Token Plan / Coding Plan 的专用地址，只能给编程工具用，本应用不能用"
    if provider == "bailian" and host != "dashscope.aliyuncs.com":
        return False, "百炼按量付费请用 dashscope.aliyuncs.com 的地址"
    return True, ""


def mask(key):
    k = (key or "").strip()
    if not k:
        return ""
    head = "sk-sp-" if k.startswith("sk-sp-") else ("sk-" if k.startswith("sk-") else "")
    return f"{head}****{k[-4:]}" if len(k) > 8 else "****"


def _load_local():
    try:
        return json.loads(LOCAL_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}


def load():
    """合并后的完整设置（含 Key，只在服务端用）。每次调用都重新读文件。"""
    local = _load_local()
    out = deepcopy(DEFAULTS)
    file_key = read_secret_file()
    for sec in SECTIONS:
        o = local.get(sec, {}) if isinstance(local.get(sec), dict) else {}
        for f in ("provider", "base_url", "model", "dimensions"):
            if f in o and o[f] not in (None, ""):
                out[sec][f] = o[f]
        own = (o.get("api_key") or "").strip()
        out[sec]["api_key"] = own or file_key
        out[sec]["key_source"] = "settings" if own else ("file" if file_key else "none")
    out["embedding"]["index"] = local.get("embedding", {}).get("index") or "auto"
    out["embedding"]["ann"] = local.get("embedding", {}).get("ann") or "hnsw"  # hnsw = 近似检索；exact = 全量内积
    return out


def section_ready(cfg, sec):
    """这一节能不能真的发请求：(bool, 说明)。"""
    c = cfg[sec]
    if c["provider"] in ("off", "local"):
        return False, "已关闭" if c["provider"] == "off" else "用本机模型"
    ok, _, msg = key_status(c["api_key"], c["provider"])
    if not ok:
        return False, msg
    ok, msg = base_url_status(c["base_url"], c["provider"])
    if not ok:
        return False, msg
    return True, "已配置"


def public_view(cfg=None):
    """给浏览器看的设置：Key 只给脱敏形式和状态。"""
    cfg = cfg or load()
    out = {}
    for sec in SECTIONS:
        c = cfg[sec]
        ok, code, msg = key_status(c["api_key"], c["provider"])
        ready, why = section_ready(cfg, sec)
        out[sec] = {"provider": c["provider"], "base_url": c["base_url"], "model": c["model"],
                    "key_masked": mask(c["api_key"]), "key_source": c["key_source"], "key_state": code,
                    "key_message": msg, "ready": ready, "ready_message": why, "providers": PROVIDERS[sec],
                    "price_per_m": price_of(c["model"]), "price_known": c["model"] in PRICES}
        if sec == "embedding":
            out[sec]["dimensions"] = c.get("dimensions", 1024)
            out[sec]["index"] = cfg["embedding"]["index"]
            out[sec]["ann"] = cfg["embedding"]["ann"]
    out["limits"] = LIMITS
    return out


def update(patch):
    """patch: {section: {provider?, base_url?, model?, dimensions?, api_key?, clear_key?}, embedding.index?}
    校验后写 config/settings.local.json。返回错误列表（空 = 成功）。"""
    errors = []
    with _lock:
        local = _load_local()
        for sec, p in (patch or {}).items():
            if sec not in SECTIONS or not isinstance(p, dict):
                continue
            cur = local.setdefault(sec, {})
            prov = p.get("provider", cur.get("provider", DEFAULTS[sec]["provider"]))
            if prov not in PROVIDERS[sec]:
                errors.append(f"{sec}: 不支持的服务商 {prov}")
                continue
            cur["provider"] = prov
            if "base_url" in p:
                url = str(p["base_url"]).strip()[:300]
                if prov not in ("off", "local"):
                    ok, msg = base_url_status(url, prov)
                    if not ok:
                        errors.append(f"{sec}: {msg}")
                        continue
                cur["base_url"] = url
            if "model" in p:
                m = str(p["model"]).strip()[:80]
                if not m or any(ch.isspace() for ch in m):
                    errors.append(f"{sec}: 模型名不能为空或含空格")
                    continue
                cur["model"] = m
            if sec == "embedding" and "dimensions" in p:
                try:
                    d = int(p["dimensions"])
                except (TypeError, ValueError):
                    d = 0
                if d not in (256, 512, 768, 1024, 1536, 2048):
                    errors.append("embedding: 向量维度只能是 256/512/768/1024/1536/2048")
                    continue
                cur["dimensions"] = d
            if sec == "embedding" and "index" in p:
                if p["index"] not in ("auto", "local", "remote"):
                    errors.append("embedding: index 只能是 auto/local/remote")
                    continue
                cur["index"] = p["index"]
            if sec == "embedding" and "ann" in p:
                if p["ann"] not in ("hnsw", "exact"):
                    errors.append("embedding: ann 只能是 hnsw/exact")
                    continue
                cur["ann"] = p["ann"]
            if p.get("clear_key"):
                cur.pop("api_key", None)
            elif p.get("api_key"):
                k = str(p["api_key"]).strip()
                ok, code, msg = key_status(k, prov)
                if not ok:
                    errors.append(f"{sec}: {msg}")
                    continue
                cur["api_key"] = k
        if not errors:
            CONFIG_DIR.mkdir(parents=True, exist_ok=True)
            tmp = LOCAL_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(local, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(LOCAL_FILE)
    return errors
