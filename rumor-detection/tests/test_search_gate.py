# -*- coding: utf-8 -*-
"""取证通道（so360：限频 + 熔断 + 三级兜底）单测——全程假页面，不联网。

背景（2026-11-27 实测教训）：11 QPS 打 360，87% 的请求被 302 到验证码页；空页不报错，
会被当成「查无实据」写进证据结论。这里守住三件事：验证码必须被识别成「被限流」、
同一引擎必须限频、单引擎熔断后必须能降级到下一个。
"""
import itertools
import os
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import src.llm as L  # noqa: E402

PC = ("https://www.so.com/s?q=", ("<unused>", """
<li class="res-list" data-result-pos="1"><h3 class="res-title"><a href="https://www.so.com/link?m=x"
data-mdurl="http://edu.sina.com.cn/gaokao/1.shtml" rel="noopener">高考<em>辟谣</em>: <em>白娅倩</em>丢<em>准考证</em> 系虚假消息_新浪教育</a></h3>
<div class='res-rich so-rich-news clearfix'><p></p><span class="g-c-gray">2014年6月6日&nbsp;-&nbsp;</span>
<span class="res-list-summary" data-result-summary>称<em>白娅倩</em>丢<em>准考证</em>的信息为虚假信息.</span></div></li>
<li class="res-recommend-tag-cover "><div class="tag-wrap">其他人还搜了</div></li>"""))
MOBILE = ("https://m.so.com/s?q=", ("<unused>", """
<div data-pcurl="https://www.jiaodong.net/news/1.shtml" class="g-card res-list sumext-tpl-image-multi mso" data-cat="mso-news-pic">
<a class=alink href="https://m.so.com/jump?u=x"><h3 class="res-title"> <em>白娅倩</em>又双叒叕丢<em>准考证</em>了?旧<em>谣言</em>! 烟台新闻网 </h3></a>
<div class="res-con"><div class="summary sumext-line-3"> 据查证,早在2013年6月,人民网 求真 栏目曾发布<b>辟谣</b>新闻. </div></div></div>
<div data-pcurl="https://x/rec" class="g-card res-list g-block2 mb mso-recommend-card mso-rec-nlp_top"><h3 class="res-title">推荐卡片</h3></div>"""))
SOGOU = ("https://m.sogou.com/web/searchList.jsp?keyword=", ("<unused>", """
<a href="./id=a?pcurl=http%3A%2F%2Fwww.chinanews.com%2Fsh%2F2015%2F06-06%2F7325965.shtml&amp;url=http%3A%2F%2Fsamex&amp;linkid=title" class="link__saLink_b05d">
<h3 class="sa-text-clamp2"><span class="title__titleText_287f card_normal_result__fontWeight_a7e7">网上“<em>白娅倩</em>丢高考<em>准考证</em>”为假</span></h3></a>
<div><a href="./t?pcurl=y&amp;linkid=content"><div class="text__saText_545b sa-text-r-4"><div class="">信息中称,<em>白娅倩</em>是一中学生</div></div></a></div>"""))


class _Resp:
    def __init__(self, final, body):
        self._final, self._body = final, body.encode("utf-8")

    def geturl(self):
        return self._final

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _Opener:
    """按 URL 前缀返回预置页面，并记录每次请求。value 为 Exception 实例时抛出。"""

    def __init__(self, pages):
        self.pages, self.calls = pages, []

    def open(self, req, timeout=None):
        self.calls.append(req.full_url)
        for prefix, val in self.pages.items():
            if req.full_url.startswith(prefix):
                if isinstance(val, Exception):
                    raise val
                return _Resp(*val)
        raise RuntimeError(f"unexpected url {req.full_url}")


@pytest.fixture
def offline(monkeypatch):
    monkeypatch.setattr(L, "_SEARCH_MIN_INTERVAL", 0.0)
    monkeypatch.setattr(L, "_search_state", {})
    monkeypatch.setattr(L, "_search_rr", itertools.count())

    def install(pages):
        op = _Opener(pages)
        monkeypatch.setattr(L, "_DIRECT", op)
        return op
    return install


def test_parsers_extract_title_url_snippet(offline):
    op = offline({PC[0]: PC[1], MOBILE[0]: MOBILE[1], SOGOU[0]: SOGOU[1]})
    d = L._so_search("白娅倩")
    assert d == [{"title": "高考辟谣: 白娅倩丢准考证 系虚假消息_新浪教育", "url": "http://edu.sina.com.cn/gaokao/1.shtml",
                  "snippet": "称白娅倩丢准考证的信息为虚假信息.", "source": "360搜索"}]      # 推荐块不进结果
    m = L._so_m_search("白娅倩")
    assert len(m) == 1 and m[0]["title"] == "白娅倩又双叒叕丢准考证了?旧谣言! 烟台新闻网"
    assert m[0]["url"] == "https://www.jiaodong.net/news/1.shtml" and "辟谣" in m[0]["snippet"]
    s = L._sogou_m_search("白娅倩")
    assert s == [{"title": "网上“白娅倩丢高考准考证”为假", "url": "http://www.chinanews.com/sh/2015/06-06/7325965.shtml",
                  "snippet": "信息中称,白娅倩是一中学生", "source": "搜狗搜索"}]
    assert len(op.calls) == 3


def test_captcha_page_is_blocked_not_empty(offline):
    offline({PC[0]: ("https://qcaptcha.so.com/?ret=x", "<html><title>访问异常页面</title>请输入验证码</html>")})
    with pytest.raises(L.SearchBlocked):                 # 验证码 ≠ 空结果
        L._so_search("白娅倩")
    with pytest.raises(L.SearchBlocked):                 # 熔断期内不再白跑
        L._search_gate("so")
    assert L.search_chain_available() is True            # 另外两个引擎还在
    L._mark_blocked("so_m")
    L._mark_blocked("sogou_m")
    assert L.search_chain_available() is False           # 全部熔断 → 「无证据」= 通道不可用


def test_free_search_falls_back_across_engines(offline):
    empty = "<html><body>没有结果</body></html>"
    op = offline({PC[0]: ("https://www.so.com/s?q=x", empty), MOBILE[0]: MOBILE[1], SOGOU[0]: SOGOU[1]})
    hits = L.web_search("白娅倩 准考证", 5, "so360")
    assert len(hits) == 1 and hits[0]["url"].startswith("https://www.jiaodong.net")   # 桌面空 → 移动版接住
    assert op.calls[0].startswith(PC[0]) and op.calls[1].startswith(MOBILE[0])
    n = len(op.calls)
    assert L.web_search("白娅倩", 5, "so360")               # 轮转起点：第 2 次从移动版开始，直接命中
    assert len(op.calls) == n + 1 and op.calls[-1].startswith(MOBILE[0])


def test_free_search_empty_when_all_fail(offline):
    offline({PC[0]: RuntimeError("timeout"), MOBILE[0]: ("https://m.so.com/s?q=x", "<html></html>"),
             SOGOU[0]: RuntimeError("timeout")})
    assert L.web_search("白娅倩", 5, "so360") == []


def test_same_engine_is_rate_limited(monkeypatch):
    monkeypatch.setattr(L, "_SEARCH_MIN_INTERVAL", 0.2)
    monkeypatch.setattr(L, "_search_state", {})
    t0 = time.time()
    for _ in range(3):
        L._search_gate("so")
    assert time.time() - t0 >= 0.4                        # 3 次请求至少隔 2 个间隔
