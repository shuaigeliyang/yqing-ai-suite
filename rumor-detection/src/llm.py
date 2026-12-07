# -*- coding: utf-8 -*-
"""GLM 调用封装。

凭据安全约定：
  - API Key 只从环境变量 ZHIPUAI_API_KEY（或项目根目录 .env 文件）读取；
  - 任何源码、示例、测试中都不允许出现明文 Key。
"""

import html
import itertools
import json
import os
import re
import time
import urllib.parse
import urllib.request

from dotenv import load_dotenv

from .state import AnalysisState

# 项目根目录 = src/ 的上一级
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

load_dotenv(os.path.join(PROJECT_ROOT, ".env"))

MODEL_NAME = os.environ.get("ZHIPUAI_MODEL", "glm-5.3-flash")

_client = None  # 兼容旧引用；实际按线程缓存在 _tls
import threading as _threading  # noqa: E402
_tls = _threading.local()


class LLMConfigError(RuntimeError):
    """缺少 API Key 等配置错误。"""


def get_client():
    """获取智谱客户端（线程本地懒加载单例）。

    2026-11-25 实测：多线程共用一个 SDK 客户端时，并发请求会「黑洞化」（连接被另一线程占用，
    当前线程等响应等到天荒地老，读超时也不触发）；改为每线程独立客户端（独立连接池）后消失。
    """
    cached = getattr(_tls, "client", None)
    if cached is not None:
        return cached
    global _client
    if True:   # 线程本地：每个线程都独立创建（不复用其他线程的客户端/连接池）
        api_key = os.environ.get("ZHIPUAI_API_KEY", "").strip()
        if not api_key or "在这里填入" in api_key:
            raise LLMConfigError(
                "未配置 ZHIPUAI_API_KEY。请复制 .env.example 为 .env，"
                "填入你的智谱 API Key（https://open.bigmodel.cn/）。"
            )
        from zhipuai import ZhipuAI

        # 显式超时（2026-11-25 实测教训）：SDK 默认读超时 300s + 内部重试 3 次，服务端一次不回包
        # 就能把调用方拖 15 分钟。收短到 60s、SDK 内部只重试 1 次，重试节奏交给 chat_json（带 429 退避）。
        kwargs = {"api_key": api_key, "max_retries": 1}
        try:
            import httpx
            kwargs["timeout"] = httpx.Timeout(60.0, connect=8.0)
        except Exception:
            pass
        _client = ZhipuAI(**kwargs)
    _tls.client = _client
    return _client


def extract_json(text: str):
    """从模型回复中容错地提取 JSON 对象。

    模型有时会包一层 ```json 代码块或前后缀说明文字，
    这里做三层尝试：直接解析 -> 剥代码块 -> 正则截取最外层 {}。
    """
    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    # 剥掉 markdown 代码块围栏
    m = re.search(r"```(?:json)?\s*(.+?)\s*```", text, re.S)
    if m:
        try:
            return json.loads(m.group(1))
        except json.JSONDecodeError:
            pass
    # 正则截取第一个 { 到最后一个 } 之间的内容
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        try:
            return json.loads(text[start:end + 1])
        except json.JSONDecodeError:
            pass
    raise ValueError(f"模型未返回合法 JSON：{text[:200]}...")


def chat_json(system: str, user: str, temperature: float = 0.1) -> dict:
    """调用 GLM 并要求返回 JSON，返回解析后的 dict。

    低温度保证判定稳定；重试 2 次应对偶发格式错误。
    """
    client = get_client()
    last_err = None
    for attempt in range(3):
        try:
            resp = client.chat.completions.create(
                model=MODEL_NAME,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                temperature=temperature,
                # 强制 JSON 输出（glm-5.3-flash 支持）
                response_format={"type": "json_object"},
                # 关闭思考模式：实测单次调用 13.8s -> 1.8s，
                # 本流水线的任务规则明确，无需长思考
                extra_body={"thinking": {"type": "disabled"}},
            )
            return extract_json(resp.choices[0].message.content)
        except LLMConfigError:
            raise
        except Exception as e:  # 网络抖动 / 格式偶发错误：重试
            last_err = e
            msg = str(e).lower()
            if "429" in msg or "1302" in msg or "rate limit" in msg or "速率" in msg:
                time.sleep(6.0 * (attempt + 1))      # 限流：等久一点再试（并发 4 实测会碰到）
            else:
                time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"GLM 调用连续失败：{last_err}")


def _api_key() -> str:
    """当前配置的智谱 Key（已由本模块 load_dotenv 加载）。"""
    return os.environ.get("ZHIPUAI_API_KEY", "").strip()


# 直连 opener：绕开系统代理/VPN——open.bigmodel.cn 是国内端点，走代理只会添乱
# （移植自 leimu 桌宠项目的实测经验）
_DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))

# 智谱 Coding Plan 内置的联网搜索 MCP（webSearchPrime）：
# 额度含在套餐里，不产生 web-search-pro 那种按次现金计费——作为第一优先渠道
_MCP_URL = "https://open.bigmodel.cn/api/mcp/web_search_prime/mcp"

# MCP 会话线程本地复用：每条工作线程只做一次 initialize 握手，
# 后续 tools/call 直接复用 session，省掉每次搜索 2 个多余的 HTTP 往返
import threading  # noqa: E402

_MCP_TLS = threading.local()


def _mcp_session() -> str:
    """获取（或建立）当前线程的 MCP 会话 ID。"""
    sid = getattr(_MCP_TLS, "sid", None)
    if sid:
        return sid
    sid, _ = _mcp_post({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                        "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                                   "clientInfo": {"name": "rumor-detector", "version": "1.0"}}})
    _mcp_post({"jsonrpc": "2.0", "method": "notifications/initialized"}, sid)
    _MCP_TLS.sid = sid
    return sid

_SEARCH_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                            "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"}


def _mcp_post(body: dict, session: str | None = None):
    """向 MCP Server 发一条 JSON-RPC；streamable HTTP 的响应可能是裸 JSON 或 SSE，都兼容。"""
    h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
         "Authorization": "Bearer " + _api_key()}
    if session:
        h["mcp-session-id"] = session
    req = urllib.request.Request(_MCP_URL, data=json.dumps(body).encode("utf-8"), headers=h)
    with _DIRECT.open(req, timeout=30) as r:
        sid = r.headers.get("mcp-session-id")
        raw = r.read().decode("utf-8")
    if raw.startswith("data:") or "\ndata:" in raw:
        lines = [l[5:].strip() for l in raw.splitlines() if l.startswith("data:")]
        raw = lines[-1] if lines else "{}"
    return sid, (json.loads(raw) if raw.strip() else {})


def _mcp_search(query: str) -> list:
    """套餐内置 webSearchPrime。会话线程内复用；额度耗尽时进程内自动停用。"""
    if getattr(_MCP_TLS, "disabled", False):
        raise RuntimeError("MCP 搜索额度已耗尽（本进程已停用该渠道）")
    sid = _mcp_session()
    _, call = _mcp_post({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                         "params": {"name": "web_search_prime",
                                    "arguments": {"search_query": query}}}, sid)
    parts = (call.get("result") or {}).get("content") or []
    text = "\n".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()
    if "error" in call or text.startswith("MCP error"):
        msg = str(call.get("error", text))[:200]
        if "-429" in msg or "上限" in msg or "1310" in msg:
            _MCP_TLS.disabled = True  # 额度耗尽：本进程不再尝试，避免每次白跑 3 个往返
        raise RuntimeError(f"MCP 搜索失败：{msg}")
    # webSearchPrime 的正文是双层编码：JSON 字符串里再套一段 JSON 数组，解两层才见真身
    arr = json.loads(text)
    if isinstance(arr, str):
        arr = json.loads(arr)
    if not isinstance(arr, list):
        return []
    out = []
    for it in arr:
        if isinstance(it, dict):
            out.append({"title": it.get("title", ""),
                        "url": it.get("link", "") or it.get("url", ""),
                        "snippet": re.sub(r"\s+", " ", it.get("content", ""))[:300],
                        "source": ""})
    return out


def _zhipu_tools_search(query: str) -> list:
    """智谱 v4/tools 的 web-search-pro（按次计费，作为第二级）。"""
    payload = json.dumps({"tool": "web-search-pro",
                          "messages": [{"role": "user", "content": query}],
                          "stream": False}).encode("utf-8")
    req = urllib.request.Request("https://open.bigmodel.cn/api/paas/v4/tools", data=payload,
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Bearer " + _api_key()})
    with _DIRECT.open(req, timeout=30) as r:
        data = json.loads(r.read().decode("utf-8"))
    items = []
    for ch in data.get("choices", []):
        for tc in (ch.get("message") or {}).get("tool_calls") or []:
            items.extend(tc.get("search_result") or [])
    return [{"title": it.get("title", ""), "url": it.get("link", "") or it.get("url", ""),
             "snippet": re.sub(r"\s+", " ", it.get("content", ""))[:300], "source": ""}
            for it in items]


def _bing_search(query: str) -> list:
    """必应网页版兜底（免费，无 Key）。

    质量保障（重要）：无登录的必应对长关键词切词很差，常返回完全无关的
    词条（如搜政策却返回汉字百科），因此做两层防护：
      1. 只取查询的前 4 个关键词（核心词）拼必应查询；
      2. 结果的标题+摘要必须命中至少一个核心词，否则丢弃，防止垃圾证据污染核验。
    """
    words = [w for w in query.split() if len(w) >= 2 and not w.startswith("site:")] or [query]
    url = "https://cn.bing.com/search?q=" + urllib.parse.quote(query) + "&setmkt=zh-CN&count=8"
    html = _DIRECT.open(urllib.request.Request(url, headers=_SEARCH_UA),
                        timeout=15).read().decode("utf-8", "replace")
    out = []
    for m in re.finditer(
            r'<li class="b_algo".*?<h2[^>]*><a[^>]+href="([^"]+)"[^>]*>(.*?)</a></h2>(.*?)</li>',
            html, re.S):
        title = re.sub(r"<[^>]+>", "", m.group(2))
        sm = re.search(r"<p[^>]*>(.*?)</p>", m.group(3), re.S)
        snip = re.sub(r"<[^>]+>", "", sm.group(1)) if sm else ""
        # 相关性过滤：标题+摘要须命中至少 min(2, 词数) 个核心词，
        # 否则丢弃（防"2026年日历"这类只蹭年份的无关结果污染核验）
        hay = title + " " + snip
        need = min(2, len(words))
        if sum(1 for w in words if w in hay) < need:
            continue
        out.append({"title": title, "url": m.group(1),
                    "snippet": re.sub(r"\s+", " ", snip)[:300], "source": ""})
    return out


def _ddg_search(query: str) -> list:
    """DuckDuckGo HTML 版（免费直连，无 Key，对爬取宽容）。

    质量说明：无登录 DDG 的切词与相关性普遍好于无登录必应，
    且结果结构类名稳定（result__a / result__snippet）。
    注意其链接是重定向包装（uddg 参数），要解出真实 URL。
    """
    url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(query)
    html = _DIRECT.open(urllib.request.Request(url, headers=_SEARCH_UA),
                        timeout=15).read().decode("utf-8", "replace")
    out = []
    for m in re.finditer(
            r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>'
            r'(?:(?!<a[^>]+class="result__a").)*?'
            r'(?:<a[^>]+class="result__snippet"[^>]*>(.*?)</a>)?',
            html, re.S):
        href = m.group(1)
        um = re.search(r"[?&]uddg=([^&]+)", href)
        if um:
            href = urllib.parse.unquote(um.group(1))
        title = re.sub(r"<[^>]+>", "", m.group(2))
        snip = re.sub(r"<[^>]+>", "", m.group(3) or "")
        title = re.sub(r"\s+", " ", title).strip()
        if title:
            out.append({"title": title, "url": href,
                        "snippet": re.sub(r"\s+", " ", snip).strip()[:300], "source": ""})
    return out


def _wiki_search(query: str) -> list:
    """中文维基百科搜索 API（免费，无 Key，JSON 返回，结构稳定）。

    对"顶尖/第一/首创/创始人"这类知识性声明是高质量信源；
    对夸大/对比类声明常能命中"排行榜/地位"类词条。
    """
    api = ("https://zh.wikipedia.org/w/api.php?action=query&list=search"
           "&srsearch=" + urllib.parse.quote(query) + "&srlimit=5&format=json&utf8=1")
    req = urllib.request.Request(api, headers={"User-Agent": "rumor-detector/1.0 (educational fact-check)"})
    data = json.loads(_DIRECT.open(req, timeout=15).read().decode("utf-8"))
    out = []
    for it in (data.get("query") or {}).get("search") or []:
        title = it.get("title", "")
        if not title:
            continue
        snippet = re.sub(r"<[^>]+>", "", it.get("snippet", ""))
        out.append({"title": "[维基] " + title,
                    "url": "https://zh.wikipedia.org/wiki/" + urllib.parse.quote(title.replace(" ", "_")),
                    "snippet": re.sub(r"\s+", " ", snippet).strip()[:300], "source": "维基百科"})
    return out


def _hf_search(query: str) -> list:
    """HuggingFace 模型库 API（走国内镜像 hf-mirror.com，免费 JSON）。

    对"XX 模型是否真实/是否最火/下载量第一"类声明是客观数据源：
    返回模型 id、下载量、点赞数，按下载量降序。
    """
    api = ("https://hf-mirror.com/api/models?search=" + urllib.parse.quote(query)
           + "&limit=5&sort=downloads&direction=-1")
    req = urllib.request.Request(api, headers={"User-Agent": "rumor-detector/1.0"})
    data = json.loads(_DIRECT.open(req, timeout=15).read().decode("utf-8"))
    out = []
    for m in data or []:
        mid = m.get("modelId") or m.get("id") or ""
        if not mid:
            continue
        dl = m.get("downloads", 0)
        likes = m.get("likes", 0)
        out.append({"title": "[HF] " + mid, "url": "https://huggingface.co/" + mid,
                    "snippet": f"模型 {mid}，累计下载量 {dl:,}，点赞 {likes}",
                    "source": "HuggingFace"})
    return out


def _sogou_weixin_search(query: str) -> list:
    """搜狗微信搜索（免费直连，独家收录微信公众号文章）。

    微信是传言的主要传播地，公众号文章是中文事实核查的重要补充信源。
    结构：标题 <a href=.. uigs="article_title_N">..</a> + 摘要 <p class="txt-info">
    （href 在 uigs 之前——属性顺序敏感，别写反）。
    """
    import html as _html

    url = ("https://weixin.sogou.com/weixin?type=2&query=" + urllib.parse.quote(query))
    html = _DIRECT.open(urllib.request.Request(url, headers=_SEARCH_UA),
                        timeout=15).read().decode("utf-8", "replace")
    out = []
    for m in re.finditer(
            r'<a[^>]*href="([^"]+)"[^>]*uigs="article_title_\d+"[^>]*>(.*?)</a>'
            r'(?:\s*</h3>)?\s*<p class="txt-info"[^>]*>(.*?)</p>', html, re.S):
        href = _html.unescape(m.group(1))
        if href.startswith("/link"):
            href = "https://weixin.sogou.com" + href
        title = _html.unescape(re.sub(r"<!--.*?-->|<[^>]+>", "", m.group(2))).strip()
        snippet = _html.unescape(re.sub(r"<!--.*?-->|<[^>]+>", "", m.group(3))).strip()
        if title:
            out.append({"title": "[微信] " + title, "url": href,
                        "snippet": re.sub(r"\s+", " ", snippet)[:300], "source": "微信公众号"})
    return out


class SearchBlocked(RuntimeError):
    """搜索引擎回了验证码/风控页。这是「被限流」不是「查无实据」——调用方不得把它当空结果用。"""


_SEARCH_UA_MOBILE = {"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
                                   "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"}
# 免费引擎的节流与熔断（2026-11-27 实测教训：11 QPS 打 360，87% 的请求被 302 到验证码页——空页不报错，
# 会被当成「查无实据」写进证据结论。所以：每引擎串行 + 最小间隔 + 撞验证码即熔断）
_SEARCH_MIN_INTERVAL = 1.5     # 同一引擎两次请求的最小间隔（秒）
_SEARCH_COOLDOWN = 900.0       # 撞到验证码后该引擎熔断多久（秒）
_search_state = {}             # engine -> [lock, 上次请求时刻, 熔断截止时刻]
_search_state_lock = threading.Lock()
_search_rr = itertools.count()


def _plain_text(s: str) -> str:
    """去标签（用空串替换，免得在中文词中间插空格）→ 解实体 → 压空白。"""
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", s or ""))).strip()


def _fetch_page(url: str, headers: dict, engine: str, timeout: int = 10) -> tuple:
    """直连抓页（绕系统代理），返回 (最终 URL, 页面文本)。被 302 到验证码页 → 就地熔断该引擎并抛 SearchBlocked。"""
    with _DIRECT.open(urllib.request.Request(url, headers=headers), timeout=timeout) as r:
        final, page = r.geturl(), r.read().decode("utf-8", "replace")
    if "qcaptcha.so.com" in final or "wappass." in final or "/captcha" in final \
            or "<title>访问异常页面" in page:
        _mark_blocked(engine)
        raise SearchBlocked(f"搜索引擎风控（验证码页）：{final[:60]}")
    return final, page


def _search_gate(engine: str) -> None:
    """节流 + 熔断闸门：同一引擎串行、间隔 ≥ _SEARCH_MIN_INTERVAL；熔断期内直接抛 SearchBlocked，不白跑。"""
    with _search_state_lock:
        st = _search_state.setdefault(engine, [threading.Lock(), 0.0, 0.0])
    with st[0]:
        now = time.time()
        if st[2] > now:
            raise SearchBlocked(f"{engine} 熔断中（刚撞过验证码），{int(st[2] - now)}s 后再试")
        time.sleep(max(0.0, _SEARCH_MIN_INTERVAL - (now - st[1])))
        st[1] = time.time()


def _mark_blocked(engine: str) -> None:
    with _search_state_lock:
        st = _search_state.setdefault(engine, [threading.Lock(), 0.0, 0.0])
    st[2] = time.time() + _SEARCH_COOLDOWN


def _run_engine(engine: str, fn, query: str) -> list:
    _search_gate(engine)             # 熔断中 → SearchBlocked；否则限频放行
    return fn(query)                 # 撞验证码时 _fetch_page 已就地熔断；其它异常抛给 _free_search 换引擎


def _so_search(query: str) -> list:
    """360 搜索桌面版（免费直连，无 Key）。融合判定 v4 取证通道的第一级（2026-11-27 新增，老瀑布不接）。

    为什么加它：MCP 搜索额度耗尽后老管线只剩必应，而必应的相关性闸门会把中文关键词查询
    几乎全部滤空（实测 33 条辟谣检索 0 命中，深查证据池恒为空）；360 中文切词稳，
    「白娅倩准考证 / 果粒橙多菌灵 / 榴莲可乐」等历史辟谣页单查 ~1s 即命中。
    结构：每个结果一个 <li class="res-list">；标题在 <h3 class="res-title"><a data-mdurl=真实网址>；
    摘要在 <span class="res-list-summary">（块内首个 <p> 常为空，不能拿它当摘要）。
    注意：选择器随引擎改版会失效——发现 0 命中先 dump 页面看结构再修正则，别急着换引擎。
    """
    _, page = _fetch_page("https://www.so.com/s?q=" + urllib.parse.quote(query), _SEARCH_UA, "so")
    out = []
    starts = [m.start() for m in re.finditer(r'<li class="res-', page)]
    for a, b in zip(starts, starts[1:] + [len(page)]):
        seg = page[a:b]
        if not seg.startswith('<li class="res-list'):
            continue   # 「其他人还搜了」之类的推荐块
        m = re.search(r'<h3[^>]*class="res-title[^"]*"[^>]*>\s*<a([^>]*)>(.*?)</a>', seg, re.S)
        if not m:
            continue
        u = re.search(r'data-mdurl="([^"]+)"', m.group(1)) or re.search(r'href="([^"]+)"', m.group(1))
        title = _plain_text(m.group(2))
        snip = ""
        sm = re.search(r'<span[^>]*class="res-list-summary"[^>]*>(.*?)</span>', seg, re.S)
        if sm:
            snip = _plain_text(sm.group(1))
        else:
            for pm in re.finditer(r"<p[^>]*>(.*?)</p>", seg, re.S):
                snip = _plain_text(pm.group(1))
                if snip:
                    break
        if title:
            out.append({"title": title, "url": html.unescape(u.group(1)) if u else "",
                        "snippet": snip[:300], "source": "360搜索"})
    return out


def _so_m_search(query: str) -> list:
    """360 搜索移动版（取证通道第二级）。实测桌面域名被验证码风控时移动域名仍可用（风控按域名分开）。
    结构：每个结果一个 <div data-pcurl=真实网址 class="g-card res-list …">；标题 <h3 class="res-title">；
    摘要 <div class="summary …">。带 mso-recommend 的是推荐卡片，跳过。"""
    _, page = _fetch_page("https://m.so.com/s?q=" + urllib.parse.quote(query), _SEARCH_UA_MOBILE, "so_m")
    out = []
    starts = [m.start() for m in re.finditer(r'<div data-pcurl="', page)]
    for a, b in zip(starts, starts[1:] + [len(page)]):
        seg = page[a:b]
        if "res-list" not in seg[:400] or "mso-recommend" in seg[:400]:
            continue
        t = re.search(r'<h3[^>]*class="res-title"[^>]*>(.*?)</h3>', seg, re.S)
        sm = re.search(r'<div class="summary[^"]*"[^>]*>(.*?)</div>', seg, re.S)
        title = _plain_text(t.group(1)) if t else ""
        if title:
            out.append({"title": title, "url": html.unescape(seg.split('"')[1]),
                        "snippet": (_plain_text(sm.group(1))[:300] if sm else ""), "source": "360搜索"})
    return out


def _sogou_m_search(query: str) -> list:
    """搜狗搜索移动版（取证通道第三级；百度 PC/移动版、搜狗 PC 版实测都是验证码页）。
    结构：<a href="…pcurl=编码后的真实网址…linkid=title"><h3><span class="…title__titleText…">标题</span></h3></a>，
    其后 <div class="…text__saText…"><div>摘要</div></div>。类名带构建哈希，只认前缀。"""
    _, page = _fetch_page("https://m.sogou.com/web/searchList.jsp?keyword=" + urllib.parse.quote(query),
                          _SEARCH_UA_MOBILE, "sogou_m")
    out = []
    pat = re.compile(r'<a[^>]+href="([^"]+)"[^>]*>\s*<h3[^>]*>\s*'
                     r'<span[^>]*class="[^"]*title__titleText[^"]*"[^>]*>(.*?)</span>\s*</h3>', re.S)
    ms = list(pat.finditer(page))
    for i, m in enumerate(ms):
        end = ms[i + 1].start() if i + 1 < len(ms) else min(len(page), m.end() + 4000)
        seg = page[m.end():end]
        href = html.unescape(m.group(1))
        um = re.search(r"[?&]pcurl=([^&]+)", href) or re.search(r"[?&]url=([^&]+)", href)
        sm = re.search(r'<div class="[^"]*text__saText[^"]*"[^>]*>\s*<div[^>]*>(.*?)</div>', seg, re.S)
        out.append({"title": _plain_text(m.group(2)), "url": urllib.parse.unquote(um.group(1)) if um else href,
                    "snippet": (_plain_text(sm.group(1))[:300] if sm else ""), "source": "搜狗搜索"})
    return out


# 取证通道：免费引擎三级兜底。轮转起点把负载摊到三个引擎（每个引擎 ≤ 0.67 QPS）
_FREE_CHAIN = (("so", _so_search), ("so_m", _so_m_search), ("sogou_m", _sogou_m_search))


def _free_search(query: str) -> list:
    start = next(_search_rr) % len(_FREE_CHAIN)
    for name, fn in _FREE_CHAIN[start:] + _FREE_CHAIN[:start]:
        try:
            hits = _run_engine(name, fn, query)
        except Exception:      # noqa: BLE001 —— 熔断 / 验证码 / 超时 / 解析失败：换下一个引擎
            continue
        if hits:
            return hits
    return []


def search_chain_available() -> bool:
    """取证通道是否还有未被熔断的引擎。全部熔断时「无证据」= 取证不可用，不是查无实据。"""
    now = time.time()
    with _search_state_lock:
        blocked = sum(1 for name, _fn in _FREE_CHAIN if _search_state.get(name, [None, 0.0, 0.0])[2] > now)
    return blocked < len(_FREE_CHAIN)


def web_search(query: str, count: int = 5, engine: str = "waterfall") -> list:
    """联网搜索。

    engine：
      "waterfall" —— 三级免费瀑布：MCP(套餐额度内) → 必应(免费，主力) → 搜狗微信(免费，公众号补充)；（智谱 web-search-pro 按次现金计费，已从自动瀑布移除，仅显式调用；DDG/维基在国内网络不可达）
      "weixin"    —— 搜狗微信搜索（公众号文章）；
      "bing"      —— 直接走必应（支持 site: 定向语法，用于辟谣平台等定向检索）；
      "wiki"      —— 中文维基百科 API（知识/对比类声明的高置信信源）；
      "hf"        —— HuggingFace 模型库 API（核验模型真实性与下载量）；
      "so360"     —— 取证通道：360 桌面 → 360 移动 → 搜狗移动 三级兜底（限频 + 熔断；融合判定 v4 用，不在老瀑布里）。

    返回 [{title, url, snippet, source}, ...]；失败返回空列表
    （上游按'查无实据'处理，不能因为搜索挂了就中断整条流水线）。
    """
    if engine == "so360":
        return _free_search(query)[:count]
    if engine == "weixin":
        try:
            return _sogou_weixin_search(query)[:count]
        except Exception:
            return []
    if engine == "bing":
        try:
            return _bing_search(query)[:count]
        except Exception:
            return []
    if engine == "wiki":
        try:
            return _wiki_search(query)[:count]
        except Exception:
            return []
    if engine == "hf":
        try:
            return _hf_search(query)[:count]
        except Exception:
            return []
    for name, fn in (("mcp", _mcp_search),
                     ("bing", _bing_search), ("weixin", _sogou_weixin_search)):
        try:
            results = fn(query)[:count]
            if results:
                return results
        except Exception:
            continue
    return []


# 步骤进度钩子：Web 界面可注册回调，实时显示流水线当前节点
_STEP_HOOK = None


def set_step_hook(fn) -> None:
    """注册/清除进度回调 fn(node_name: str)。"""
    global _STEP_HOOK
    _STEP_HOOK = fn


def timed(name: str, state: AnalysisState):
    """节点计时上下文管理器。

    用法（注意：耗时必须通过 t.patch() 放进节点返回值才能进入全局状态，
    直接写 state 无效——LangGraph 给节点的是状态副本）：
        with timed("2-证据检索", state) as t:
            ...
        return {"evidence_pool": ..., "step_timings": t.patch()}
    """

    class _Timer:
        def __init__(self):
            self.elapsed = 0.0

        def __enter__(self):
            self.t0 = time.time()
            if _STEP_HOOK:
                try:
                    _STEP_HOOK(name)
                except Exception:
                    pass
            return self

        def __exit__(self, *exc):
            self.elapsed = round(time.time() - self.t0, 1)

        def patch(self) -> dict:
            prev = dict(state.get("step_timings") or {})
            prev[name] = self.elapsed
            return prev

    return _Timer()
