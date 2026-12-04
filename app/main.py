"""非结构化政策文本抽取与知识图谱构建 —— FastAPI 后端（入口 app.main:app，只绑定 127.0.0.1，公网由 Caddy 反代）。"""
import asyncio
import json
import re
import time
from collections import Counter, defaultdict
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from app import auth, monitor
from app.qa import LLM_ERRORS, Vectors, run as run_qa
from kb import settings as S
from kb.graph import NODE_TYPES, neighborhood, node_view
from kb.llm import Client, ProviderError, usage_summary
from kb.retrieval import KB, MODE_LABEL
from kb.vindex import JOB, estimate, read_meta

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
CACHE = ROOT / "data" / "cache"
STATE = {}
DOC_REL = ("引用", "依据", "修订", "废止", "批准", "答复")


def read_json(p, default=None):
    p = ROOT / p
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default


@asynccontextmanager
async def lifespan(_app):
    t = time.time()
    kb = KB(ROOT)
    tuned = read_json("reports/tuned_weights.json")
    if tuned and "gate" in tuned:
        KB.GATE = tuned["gate"]  # 在评测集 dev 一半上调出来的门控权重
    STATE["kb"] = kb
    STATE["vec"] = Vectors(kb)
    STATE["vec"].status(S.load())  # 云端索引已建好就预先载入
    STATE["load_s"] = round(time.time() - t, 1)
    STATE["facets"] = build_facets(kb)
    STATE["map"] = read_json("data/graph/map.json")
    STATE["summaries"] = read_json("data/cache/summaries.json", {}) or {}
    monitor.load()
    kb.extractive("国务院关于印发通知的施行日期", ["预热：第一次调用要初始化分词词典和模型线程。"])
    kb.search("国务院", mode="hybrid_graph", k=3)
    yield


app = FastAPI(title="非结构化政策文本抽取与知识图谱构建", docs_url=None, redoc_url=None, openapi_url=None,
              lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=1000)  # SSE（text/event-stream）在 Starlette 里默认不压缩

# ---------------- 登录拦截 ----------------
PUBLIC_EXACT = {"/login", "/api/login", "/css/tokens.css", "/css/base.css", "/css/login.css", "/js/login.js",
                "/vendor/fonts.css", "/img/mark.svg", "/favicon.ico"}
PUBLIC_PREFIX = ("/vendor/fonts/",)


@app.middleware("http")
async def gate(request: Request, call_next):
    path = request.url.path
    p = auth.read_token(request.cookies.get(auth.COOKIE))
    request.state.user = p
    if path in PUBLIC_EXACT or path.startswith(PUBLIC_PREFIX):
        resp = await call_next(request)
    elif p is None:
        if path.startswith("/api/"):
            return JSONResponse({"detail": "请先登录"}, status_code=401)
        return RedirectResponse("/login", status_code=302)
    else:
        resp = await call_next(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    if path.startswith("/api/"):
        resp.headers.setdefault("Cache-Control", "no-store")
    return resp


@app.get("/login")
def login_page(request: Request):
    if request.state.user:
        return RedirectResponse("/", status_code=302)
    return FileResponse(WEB / "login.html")


@app.post("/api/login")
async def login(request: Request, body: dict = Body(...)):
    ip = auth.client_ip(request)
    wait = auth.locked_for(ip)
    if wait:
        return JSONResponse({"detail": f"尝试次数太多，请 {max(1, wait // 60)} 分钟后再试"}, status_code=429)
    user = str(body.get("username", ""))[:64]
    pw = str(body.get("password", ""))[:128]
    ok = await run_in_threadpool(auth.verify_password, user, pw)
    if not ok:
        auth.record_failure(ip)
        left = auth.FAIL_LIMIT - len(auth._fails[ip])
        msg = "用户名或密码不对" + (f"，还可以再试 {left} 次" if 0 < left < 3 else "")
        return JSONResponse({"detail": msg}, status_code=401)
    auth.clear_failures(ip)
    resp = JSONResponse({"ok": True, "user": user})
    resp.set_cookie(auth.COOKIE, auth.make_token(user), max_age=auth.TTL, httponly=True, samesite="lax",
                    secure=auth.is_https(request), path="/")
    return resp


@app.post("/api/logout")
def logout(request: Request):
    if request.state.user:
        auth.revoke(request.state.user)
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(auth.COOKIE, path="/")
    return resp


@app.get("/api/me")
def me(request: Request):
    return {"user": request.state.user["u"]}


# ---------------- 首页 / 概况 ----------------
# 效力级别：只在文号能支撑时给出。国务院令公布的是行政法规；国发 / 国办发按惯例归国务院规范性文件；其余不标。
LEVEL_BY_CLASS = {"国令": "行政法规", "国发": "国务院规范性文件", "国办发": "国务院规范性文件"}
# 时效性：由库内废止边、修订边和同名新版本推出，只有这三档
TIMELINESS = {"valid": "现行有效", "amended": "已修改", "superseded": "已修改", "repealed": "已废止"}


def level_of(d):
    if str(d.get("wenhao", "")).startswith("国令"):
        return "行政法规"
    return LEVEL_BY_CLASS.get(d.get("wenhao_class", ""), "")


def timeliness(doc_id):
    st = validity().status(doc_id)
    return {"state": st["state"], "label": TIMELINESS[st["state"]], "text": st["text"]}


def card(d):
    return {"doc_id": d["doc_id"], "title": d["title"], "wenhao": d["wenhao"], "issuer": d["issuer"],
            "date": d["written_date"], "pub_date": d["pub_date"], "topic": d["topic_l1"], "doc_type": d["doc_type"],
            "url": d["url"], "year": d["year"], "level": level_of(d), "timeliness": timeliness(d["doc_id"])}


def build_facets(kb):
    docs = list(kb.docs.values())
    return {
        "years": sorted(Counter(d["year"] for d in docs).items(), reverse=True),
        "issuers": Counter(d["issuer"] for d in docs).most_common(12),
        "topics": Counter(d["topic_l1"] for d in docs).most_common(),
        "doc_types": Counter(d["doc_type"] for d in docs).most_common(14),
        "timeliness": Counter(TIMELINESS[validity().status(d["doc_id"])["state"]] for d in docs).most_common(),
        "n_docs": len(docs), "n_chunks": len(kb.chunks),
        "year_min": min(d["year"] for d in docs), "year_max": max(d["year"] for d in docs),
    }


EXAMPLES = [
    {"q": "国发〔2015〕71号讲的是什么？", "why": "文号"},
    {"q": "哪份文件废止了《盐业管理条例》？", "why": "废止关系"},
    {"q": "网约车平台要承担哪些责任？", "why": "条文内容"},
    {"q": "《婚姻登记条例》是哪一年开始施行的？", "why": "施行日期"},
    {"q": "哪些文件是依据《中华人民共和国安全生产法》制定的？", "why": "依据关系"},
]


@app.get("/api/home")
def home():
    kb = STATE["kb"]
    cfg = S.load()
    return {"examples": EXAMPLES, "facets": {k: STATE["facets"][k] for k in ("n_docs", "n_chunks", "year_min", "year_max")},
            "graph": {"nodes": kb.g.number_of_nodes(), "edges": kb.g.number_of_edges()},
            "llm_ready": S.section_ready(cfg, "llm")[0], "llm_message": S.section_ready(cfg, "llm")[1]}


# ---------------- 问答 ----------------
def sse(event, data):
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@app.post("/api/ask/stream")
async def ask_stream(request: Request, body: dict = Body(...)):
    q = re.sub(r"\s+", " ", str(body.get("q", ""))).strip()
    if len(q) < 2:
        raise HTTPException(400, "问题太短了，至少写两个字")
    if len(q) > S.LIMITS["max_question_chars"]:
        raise HTTPException(400, f"问题最长 {S.LIMITS['max_question_chars']} 字")
    session = request.state.user["sid"]

    async def gen():
        mode, ftm = None, None
        try:
            async for ev, data in run_qa(STATE["kb"], STATE["vec"], q, session=session):
                if await request.is_disconnected():
                    break
                if ev == "answer":
                    mode, ftm = data["mode"], data.get("first_token_ms")
                elif ev == "done":
                    monitor.record(data["ms"], mode, ftm)
                yield sse(ev, data)
        except Exception as e:  # 兜底：把错误告诉前端，而不是让连接无声断开
            yield sse("error", {"message": f"处理时出错：{type(e).__name__}"})

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@app.get("/api/chunk/{i}")
def chunk(i: int):
    kb = STATE["kb"]
    if not 0 <= i < len(kb.chunks):
        raise HTTPException(404, "没有这段原文")
    c = kb.chunks[i]
    d = kb.docs[c["doc_id"]]
    sibs = kb.doc_chunks[c["doc_id"]]
    pos = sibs.index(i)
    return {**card(d), "chunk": i, "text": c["text"], "position": pos + 1, "of": len(sibs),
            "prev": kb.chunks[sibs[pos - 1]]["text"][-160:] if pos > 0 else "",
            "next": kb.chunks[sibs[pos + 1]]["text"][:160] if pos + 1 < len(sibs) else ""}


# ---------------- 文件库 ----------------
@app.get("/api/docs")
def docs(q: str = Query("", max_length=80), year: str = "", issuer: str = "", topic: str = "", doc_type: str = "",
         status: str = Query("", max_length=8),
         page: int = Query(1, ge=1, le=500), size: int = Query(20, ge=5, le=50)):
    kb = STATE["kb"]
    q = q.strip()
    if q:
        hits = kb.bm25_search(q, 300)
        order = []
        seen = set()
        for d in kb.docs.values():  # 题名或文号直接包含查询词的排最前
            if q in d["title"] or q == d["wenhao"]:
                order.append(d["doc_id"])
                seen.add(d["doc_id"])
        order.sort(key=lambda x: (kb.docs[x]["wenhao"] != q, len(kb.docs[x]["title"])))
        order += [kb.chunks[i]["doc_id"] for i, _ in hits if kb.chunks[i]["doc_id"] not in seen]
        cand = [kb.docs[x] for x in order]
    else:
        cand = sorted(kb.docs.values(), key=lambda d: d["pub_date"] or d["written_date"], reverse=True)
    f = [d for d in cand if (not year or str(d["year"]) == year) and (not issuer or d["issuer"] == issuer)
         and (not topic or d["topic_l1"] == topic) and (not doc_type or d["doc_type"] == doc_type)
         and (not status or TIMELINESS[validity().status(d["doc_id"])["state"]] == status)]
    items = []
    for d in f[(page - 1) * size: page * size]:
        x = card(d)
        x["excerpt"] = "".join(d["paras"][:3])[:120]
        x["has_summary"] = d["doc_id"] in STATE["summaries"]
        items.append(x)
    return {"total": len(f), "page": page, "size": size, "items": items, "facets": STATE["facets"]}


def doc_relations(kb, nid, limit=200):
    g = kb.g
    rows = []
    for u, v, a in list(g.out_edges(nid, data=True)) + list(g.in_edges(nid, data=True)):
        out = u == nid
        other = v if out else u
        if other == nid:
            continue
        o = g.nodes[other]
        rows.append({"rel": a["rel"], "dir": "out" if out else "in", "id": other, "label": o.get("label", other),
                     "type": o["type"], "in_corpus": other.startswith("doc:"), "evidence": (a.get("evidence") or "")[:160],
                     "date": o.get("date", "")})
    prio = {r: i for i, r in enumerate(("废止", "修订", "依据", "批准", "答复", "引用", "转发", "牵头", "负责", "主送",
                                        "发布", "涉及地区", "涉及主题", "属于分类"))}
    rows.sort(key=lambda r: (prio.get(r["rel"], 99), r["dir"], -len(r["label"])))
    return rows[:limit], len(rows)


def validity():
    kb = STATE["kb"]
    if getattr(kb, "_validity", None) is None:
        from kb.validity import Validity
        kb._validity = Validity(kb)
    return kb._validity


@app.get("/api/doc/{doc_id}")
def doc(doc_id: str):
    kb = STATE["kb"]
    d = kb.docs.get(doc_id)
    if not d:
        raise HTTPException(404, "没有这份文件")
    out = card(d)
    nid = f"doc:{doc_id}"
    rels, n_rel = doc_relations(kb, nid)
    out.update({"paras": d["paras"], "recipients": d.get("recipients", ""), "effective_date": d.get("effective_date", ""),
                "n_chars": d["n_chars"], "index_no": d.get("index_no", ""), "relations": rels, "n_relations": n_rel,
                "ego": neighborhood(kb.g, nid, limit=40), "summary": STATE["summaries"].get(doc_id),
                "validity": validity().status(doc_id),
                "llm_ready": S.section_ready(S.load(), "llm")[0]})
    return out


SUMMARY_SYSTEM = """你为政策法规数据库撰写文件摘要，读者是政策研究和法务人员。根据给出的文件信息和正文开头，只输出 JSON：
{"one_line": "主旨，一句，不超过 40 字", "points": ["要点 1，不超过 50 字", "要点 2", "要点 3"],
 "who": "适用对象，不超过 30 字", "terms": []}
只依据给出的内容；使用规范用语，不解释术语，不加括号注释，不用评价性形容词。"""


@app.post("/api/doc/{doc_id}/summary")
async def doc_summary(request: Request, doc_id: str):
    kb = STATE["kb"]
    d = kb.docs.get(doc_id)
    if not d:
        raise HTTPException(404, "没有这份文件")
    if doc_id in STATE["summaries"]:
        return STATE["summaries"][doc_id]
    cli = Client(S.load(), session=request.state.user["sid"])
    body = "".join(d["paras"])[:2400]
    msg = (f"题名：{d['title']}\n文号：{d['wenhao'] or '无'}\n发文机关：{d['issuer']}\n成文日期：{d['written_date']}\n"
           f"正文开头：\n{body}")
    try:
        raw = await cli.chat([{"role": "system", "content": SUMMARY_SYSTEM}, {"role": "user", "content": msg}],
                             max_tokens=400, json_mode=True, temperature=0.2, purpose="summary")
    except LLM_ERRORS as e:
        raise HTTPException(503, str(e))
    try:
        j = json.loads(raw)
    except json.JSONDecodeError:
        raise HTTPException(502, "大模型返回的格式不对，请稍后重试")
    clip = lambda s, n: str(s or "").strip()[:n]
    out = {"one_line": clip(j.get("one_line"), 60),
           "points": [clip(p, 80) for p in (j.get("points") or [])[:3] if clip(p, 80)],
           "who": clip(j.get("who"), 50),
           "terms": [{"term": clip(t.get("term"), 20), "plain": clip(t.get("plain"), 50)}
                     for t in (j.get("terms") or [])[:2] if isinstance(t, dict) and t.get("term")],
           "model": cli.model("llm"), "at": time.strftime("%Y-%m-%d %H:%M")}
    STATE["summaries"][doc_id] = out
    CACHE.mkdir(parents=True, exist_ok=True)
    tmp = CACHE / "summaries.tmp"
    tmp.write_text(json.dumps(STATE["summaries"], ensure_ascii=False), encoding="utf-8")
    tmp.replace(CACHE / "summaries.json")
    return out


# ---------------- 知识图谱 ----------------
@app.get("/api/graph/map")
def graph_map():
    if not STATE.get("map"):
        raise HTTPException(404, "还没生成图谱地图：.\\run.ps1 s09_graphmap.py，然后 node tools/frontend/layout.mjs")
    return STATE["map"]


@app.get("/api/graph/search")
def graph_search(q: str = Query(..., min_length=1, max_length=60), limit: int = Query(12, ge=1, le=50)):
    g = STATE["kb"].g
    q = q.strip()
    in_map = {n["id"] for n in (STATE.get("map") or {}).get("nodes", [])}
    res = []
    for n, a in g.nodes(data=True):
        lab = a.get("label", "")
        if q in lab or q == a.get("wenhao"):
            exact = lab == q or a.get("wenhao") == q
            res.append((not exact, n not in in_map, a["type"] == "extdoc", -a.get("degree", 0), len(lab), n))
    res.sort()
    return [dict(node_view(g, r[-1]), in_map=r[-1] in in_map) for r in res[:limit]]


@app.get("/api/graph/node")
def graph_node(id: str = Query(..., max_length=300), types: str = "", limit: int = Query(40, ge=5, le=120)):
    kb = STATE["kb"]
    g = kb.g
    if id not in g:
        raise HTTPException(404, "图谱里没有这个节点")
    t = [x for x in types.split(",") if x] or None
    nb = neighborhood(g, id, types=t, limit=limit)
    info = node_view(g, id)
    rels = Counter()
    for _, _, a in g.out_edges(id, data=True):
        rels[a["rel"]] += 1
    for _, _, a in g.in_edges(id, data=True):
        rels[a["rel"]] += 1
    info["rel_counts"] = dict(rels.most_common())
    if id.startswith("doc:"):
        d = kb.docs[id[4:]]
        info["excerpt"] = "".join(d["paras"][:3])[:130]
    return {"node": info, **nb}


@app.get("/api/graph/types")
def graph_types():
    return NODE_TYPES


# ---------------- 评测 ----------------
@app.get("/api/eval")
def eval_results():
    r = read_json("reports/eval_v2.json")
    if r is None:
        raise HTTPException(404, "还没跑评测：.\\run.ps1 s10_eval_v2.py")
    r.pop("per_question", None)
    r.pop("per_question_retrieval", None)
    v = read_json("reports/validity_eval.json")
    if v:
        r["validity"] = {"n": v["n"], "summary": v["summary"], "by_kind": v["by_kind"], "model": v["model"],
                         "candidates_scanned": v["candidates_scanned"],
                         "examples": [{k: x[k] for k in ("title", "kind", "q", "current_titles")} for x in v["rows"]
                                      if x["with"]["answer_cites_current"] and not x["without"]["answer_cites_current"]][:3]}
    hb = read_json("reports/hnsw_bench.json")
    if hb:
        r["hnsw"] = hb
    return r


@app.get("/api/monitor")
def monitor_view():
    ev = read_json("reports/eval_v2.json", {}) or {}
    modes = (ev.get("retrieval") or {}).get("modes", {})
    pick = {k: modes[k]["test"] for k in ("bm25", "hybrid", "hybrid_graph", "hybrid_graph_rerank") if k in modes}
    hb = read_json("reports/hnsw_bench.json", {}) or {}
    cfg = S.load()
    vec = STATE["vec"]
    in_use = "text-embedding-v4_1024" if (vec.remote is not None and S.section_ready(cfg, "embedding")[0]
                                          and cfg["embedding"].get("index", "auto") != "local") else "bge-small-zh_512"
    return {"offline": {"n_test": (ev.get("retrieval") or {}).get("n_test"), "modes": pick,
                        "answers": {k: (ev.get("answers") or {}).get(k) for k in ("n", "gold_in_sources", "verify_counts")}},
            "latency": monitor.latency(), "usage": usage_summary(), "limits": S.LIMITS,
            "resources": monitor.resources(), "indexes": monitor.index_files(),
            "hnsw": {"bench": {k: hb.get(k) for k in ("local_bge_small_zh", "bailian_text_embedding_v4", "end_to_end_test")},
                     "mode": cfg["embedding"].get("ann", "hnsw"), "in_use": in_use,
                     "loaded": {k: v is not None for k, v in vec._ann.items()}},
            "load_s": STATE.get("load_s")}


@app.get("/api/facts")
def facts():
    return read_json("FACTS.json", {})


# ---------------- 设置 ----------------
def settings_view():
    cfg = S.load()
    v = S.public_view(cfg)
    kb = STATE["kb"]
    vec = STATE["vec"].status(cfg)
    e = cfg["embedding"]
    meta = read_meta(e["model"], int(e.get("dimensions", 1024)))
    v["embedding"]["index_state"] = {
        "remote_built": vec["remote_built"], "meta": meta, "estimate": estimate(kb, e["model"]),
        "job": JOB.status(), "local_model": S.LOCAL_EMBED_MODEL, "in_use": "remote" if (
            vec["remote_built"] and e["provider"] != "local" and e.get("index", "auto") != "local"
            and S.section_ready(cfg, "embedding")[0]) else "local"}
    v["usage"] = usage_summary()
    return v


@app.get("/api/settings")
def get_settings():
    return settings_view()


@app.put("/api/settings")
def put_settings(body: dict = Body(...)):
    errs = S.update(body)
    if errs:
        return JSONResponse({"detail": "；".join(errs), "errors": errs}, status_code=400)
    return settings_view()


@app.post("/api/settings/test")
async def test_settings(request: Request, body: dict = Body(...)):
    sec = body.get("section")
    if sec not in S.SECTIONS:
        raise HTTPException(400, "section 只能是 llm / rerank / embedding")
    cli = Client(S.load(), session=request.state.user["sid"])
    ok, why = S.section_ready(cli.cfg, sec)
    if not ok:
        return {"ok": False, "kind": "not_configured", "message": why}
    try:
        r = await cli.test(sec)
        return {**r, "model": cli.model(sec)}
    except ProviderError as e:
        return {"ok": False, "kind": e.kind, "message": str(e), "model": cli.model(sec)}
    except LLM_ERRORS as e:
        return {"ok": False, "kind": "limit", "message": str(e), "model": cli.model(sec)}


@app.get("/api/reindex")
def reindex_status():
    return JOB.status()


@app.post("/api/reindex")
def reindex_start(body: dict = Body(...)):
    cfg = S.load()
    ok, why = S.section_ready(cfg, "embedding")
    if not ok:
        raise HTTPException(400, why)
    est = estimate(STATE["kb"], cfg["embedding"]["model"])
    if not body.get("confirm_cost") or abs(float(body["confirm_cost"]) - est["cost_cny"]) > 0.01:
        raise HTTPException(400, "请先确认预计花费")
    spent = usage_summary()["total_cost_cny"]
    if spent + est["cost_cny"] > S.LIMITS["budget_cny"]:
        raise HTTPException(400, f"预计花费 {est['cost_cny']} 元，加上已花的 {spent:.2f} 元会超过 {S.LIMITS['budget_cny']:.0f} 元上限")

    def done():
        STATE["vec"].remote = None
        STATE["vec"].status(S.load())

    if not JOB.start(STATE["kb"], cfg, on_done=done):
        raise HTTPException(409, "已经有一个重建任务在跑了")
    return JOB.status()


# ---------------- 页面 ----------------
@app.get("/")
def index():
    return FileResponse(WEB / "index.html")


app.mount("/", StaticFiles(directory=WEB), name="web")
