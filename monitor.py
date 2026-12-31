"""多订阅源拉取 + 关键词匹配。不含 Telegram 代码。"""
from __future__ import annotations

import html
import io
import logging
import re
import time
import asyncio
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from typing import Any, Optional

import aiohttp
import feedparser
import regex as regex_module

import config
from config import SOURCES

logger = logging.getLogger(__name__)

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Cache-Control": "no-cache",
}

_SCRIPT_RE = re.compile(r"(?is)<(script|style)\b.*?</\1>")
_BLOCK_RE = re.compile(r"(?i)</?(?:p|div|br|li|tr|h[1-6]|blockquote)\b[^>]*>")
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")

_SESSION: Optional[aiohttp.ClientSession] = None
_REQUEST_LIMIT = asyncio.Semaphore(8)


def _timeout_seconds() -> float:
    try:
        return float(getattr(config, "RSS_TIMEOUT", 30))
    except (TypeError, ValueError):
        return 30.0


async def _get_session() -> aiohttp.ClientSession:
    global _SESSION
    if _SESSION is None or _SESSION.closed:
        connector = aiohttp.TCPConnector(ttl_dns_cache=300, use_dns_cache=True)
        _SESSION = aiohttp.ClientSession(connector=connector, cookie_jar=aiohttp.DummyCookieJar())
    return _SESSION


async def close_session() -> None:
    """Close the shared HTTP session. Safe to call more than once."""
    global _SESSION
    session, _SESSION = _SESSION, None
    if session is not None and not session.closed:
        await session.close()


# NodeSeek 版块中文名
CATEGORIES: dict[str, str] = {
    "daily": "日常", "tech": "技术", "info": "情报", "review": "测评",
    "trade": "交易", "carpool": "拼车", "dev": "Dev", "photo-share": "贴图",
    "expose": "曝光", "sandbox": "沙盒",
}


def clean_summary(value: str) -> str:
    """RSS 的 HTML 片段 → 单行纯文本。"""
    if not value:
        return ""
    text = str(value)
    text = _SCRIPT_RE.sub(" ", text)
    text = _BLOCK_RE.sub(" ", text)
    text = _TAG_RE.sub("", text)
    text = html.unescape(text)
    cleaned = _WS_RE.sub(" ", text).strip()
    return strip_health_reports(cleaned)


_REPORT_START_RE = re.compile(
    r'^(?:[💻🎬🌐📊🛜]\s*)?(?:基本信息|IP质量|网络质量)\s*$'
    r'|(?:硬件质量体检报告|IP质量体检报告|网络质量体检报告)'
)
_REPORT_HINT_RE = re.compile(
    r'Check\.Place|xykt|体检报告|感谢使用xy系列脚本|脚本版本：|报告时间：|[+#=]{10,}'
)
_REPORT_END_RE = re.compile(r'报告链接\s*[：:]')
_REPORT_SINGLE_MARKERS = (
    '💻基本信息', '🎬IP质量', '🌐网络质量',
    '硬件质量体检报告', 'IP质量体检报告', '网络质量体检报告',
)

_BENCH_HEADING_RE = re.compile(
    r'^(?:[📊📈🧪🔧💻🎬🌐🛜#>*_`\-\s]*)(?:测评(?:报告|结果)?|测速报告|测试报告|性能测试(?:报告)?|'
    r'Benchmark(?:\s+Report)?|YABS|SICK|NodeQuality|NQ|TQ)\s*[：:]?\s*$',
    re.I,
)
_BENCH_MARKER_RE = re.compile(
    r'Yet-Another-Bench-Script|^YABS\s*$|SICK\s*v?\d|NodeQuality(?:链接)?|TCPQuality|'
    r'Basic System Information:|fio Disk Speed Tests|iperf3 Network Speed Tests|'
    r'[💻🎬🌐📍]\s*(?:基本信息|IP质量|网络质量|回程路由)|'
    r'流媒体解锁|融合怪|LemonBench|SuperBench|UnixBench|Geekbench|^NQ\s*$',
    re.I | re.M,
)
_BENCH_INLINE_LABEL_RE = re.compile(
    r'测评(?:报告|结果)?|测速报告|测试报告|性能测试(?:报告)?|'
    r'Benchmark(?:\s+Report)?|YABS|SICK|NodeQuality',
    re.I,
)


def strip_benchmark_reports(text: str) -> str:
    """移除正文尾部附加的 YABS / SICK / NodeQuality 等测评跑分内容。"""
    text = str(text or '')
    if not text:
        return ''
    lines = text.splitlines()
    if len(lines) <= 1:
        # RSS 摘要常被压成单行；短句里提到 YABS/测评报告不应被误删。
        if len(text) < 300:
            return text
        marker = _BENCH_MARKER_RE.search(text)
        if not marker:
            return text
        marker_pos = marker.start()
        start = marker_pos
        for label in reversed(list(_BENCH_INLINE_LABEL_RE.finditer(text[:marker_pos]))):
            if marker_pos - label.end() > 300:
                break
            start = label.start()
        return text[:start].rstrip()

    start = None
    for index, line in enumerate(lines):
        stripped = line.strip()
        if not stripped:
            continue
        if _BENCH_HEADING_RE.match(stripped):
            window = '\n'.join(lines[index:index + 60])
            if _BENCH_MARKER_RE.search(window):
                start = index
                break
            continue
        if _BENCH_MARKER_RE.search(stripped):
            start = index
            break
    if start is None:
        return text

    # 标记前几行通常还有“测评报告 / YABS”标题，一并截掉，避免留下孤立标题。
    for back in range(1, min(start, 10) + 1):
        prev = lines[start - back].strip()
        if prev and _BENCH_HEADING_RE.match(prev):
            start -= back
            break
    return '\n'.join(lines[:start]).rstrip()


def strip_health_reports(text: str) -> str:
    """移除 xykt / Check.Place 体检报告与 YABS / SICK 等跑分内容，保留正文其余内容。"""
    text = str(text or '')
    if not text:
        return ''
    lines = text.splitlines()
    if len(lines) <= 1:
        positions = [text.find(m) for m in _REPORT_SINGLE_MARKERS if text.find(m) >= 0]
        if positions:
            pos = min(positions)
            if _REPORT_HINT_RE.search(text[pos:]):
                return strip_benchmark_reports(text[:pos].rstrip())
        return strip_benchmark_reports(text)

    out = []
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        stripped = line.strip()
        is_start = bool(_REPORT_START_RE.search(stripped))
        if is_start:
            window = '\n'.join(lines[i:i + 25])
            if not _REPORT_HINT_RE.search(window):
                is_start = False
        if is_start:
            i += 1
            while i < n:
                if _REPORT_END_RE.search(lines[i]):
                    i += 1
                    break
                i += 1
            while i < n:
                tail = lines[i].strip()
                if not tail or re.match(r'^(?:[#*=\-+]{5,}|NodeQuality(?:链接)?|📍.*)$', tail):
                    i += 1
                    continue
                break
            continue
        out.append(line)
        i += 1
    return strip_benchmark_reports('\n'.join(out).strip())


# 版块别名：不同订阅源对同一版块用不同写法，统一归一到 canonical
CATEGORY_ALIASES: dict[str, str] = {
    "trade": "trade", "交易": "trade",
    "service transfers": "trade", "service transfer": "trade",
    "tech": "tech", "技术": "tech",
    "info": "info", "情报": "info",
    "daily": "daily", "日常": "daily",
    "review": "review", "测评": "review",
    "carpool": "carpool", "拼车": "carpool",
    "dev": "dev",
    "expose": "expose", "曝光": "expose",
    "sandbox": "sandbox", "沙盒": "sandbox",
    "photo-share": "photo-share", "贴图": "photo-share",
}

# canonical -> 各源实际使用的经典值（仅支持 category 参数的源需要）
_SOURCE_SLUGS: dict[str, dict[str, str]] = {
    "nodeseek": {
        "trade": "trade", "tech": "tech", "info": "info", "daily": "daily",
        "review": "review", "carpool": "carpool", "dev": "dev",
        "expose": "expose", "sandbox": "sandbox", "photo-share": "photo-share",
    },
}


def canonical_category(value):
    """把版块名归一成 canonical；未识别返回 None（不能原样返回，否则任意词都能当版块）。"""
    if value is None:
        return None
    raw = str(value).strip().lower()
    if not raw:
        return None
    return CATEGORY_ALIASES.get(raw)


def locked_category(source: dict[str, Any]):
    """源的硬锁定版块（来自 default_category）。非空时任何关键词都不得扩大范围。"""
    dc = (source or {}).get("default_category")
    return canonical_category(dc) if dc else None


def is_known_category(value) -> bool:
    return canonical_category(value) is not None


def source_slug(source_key: str, canonical, source: Optional[dict[str, Any]] = None):
    """把 canonical 翻译成该源接受的参数值；不支持则返回 None。"""
    if canonical is None:
        return None
    source = source or get_source(source_key)
    mapping = (source or {}).get("category_slugs") if source else None
    mapping = mapping or _SOURCE_SLUGS.get(source_key)
    if not mapping:
        return None
    return mapping.get(canonical)


def get_source(key: str) -> Optional[dict[str, Any]]:
    for src in SOURCES:
        if src["key"] == key:
            return src
    return None


def _extract_post_id(entry: dict, kind: str) -> Optional[str]:
    raw_id = str(entry.get("id") or "").strip()
    link = str(entry.get("link") or "").strip()
    if kind == "nodeseek":
        try:
            pid = int(raw_id)
            return str(pid) if pid else None
        except (ValueError, TypeError):
            return None
    # generic：从 id/link 里的 /t/<数字> 取稳定标识（SB 为 /t/123/，V2EX 为 tag: URI）
    pat = re.compile("/t/([0-9]+)")
    for candidate in (raw_id, link):
        m = pat.search(candidate)
        if m:
            return kind + ":" + m.group(1)
    if raw_id:
        return raw_id
    # Keep the historical fallback key while removing volatile tracking params.
    if link:
        try:
            parts = urlsplit(link)
            query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
                     if not (k.lower().startswith("utm_") or k.lower() in {"fbclid", "gclid", "ref"})]
            return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))
        except Exception:
            return link
    return None


def _parse_entries(raw: str, source: dict[str, Any]) -> list[dict]:
    if raw is None:
        raise ValueError("RSS payload is empty")
    if isinstance(raw, bytes):
        payload = raw
    else:
        payload = str(raw).encode("utf-8", "replace")
    # Passing a string to feedparser can make it interpret the value as a filename.
    feed = feedparser.parse(io.BytesIO(payload))
    if getattr(feed, "bozo", False):
        exc = getattr(feed, "bozo_exception", None)
        if not isinstance(exc, feedparser.CharacterEncodingOverride):
            raise ValueError(f'Invalid feed ({type(exc).__name__})')
    if not feed.version.startswith(('rss', 'atom')):
        raise ValueError("Invalid RSS payload")
    kind = source.get("kind", "generic")
    entries: list[dict] = []
    for entry in feed.entries:
        post_id = _extract_post_id(entry, kind)
        if not post_id:
            continue

        tags = entry.get("tags") or []
        cat = ""
        for tag in tags:
            term = tag.get("term", "") if isinstance(tag, dict) else str(tag)
            if is_known_category(term):
                cat = term
                break

        raw_summary = entry.get("summary") or ""
        if not raw_summary:
            contents = entry.get("content") or []
            if contents:
                raw_summary = contents[0].get("value", "")

        author = entry.get("author", "")
        if isinstance(author, dict):
            author = author.get("name", "")

        entries.append(
            {
                "post_id": str(post_id),
                "source": source["key"],
                "source_name": source["name"],
                "title": (entry.get("title") or "").strip(),
                "link": entry.get("link", ""),
                "category": cat,
                "author": str(author or "").strip(),
                "summary": clean_summary(raw_summary),
                "published": entry.get("published", "") or entry.get("updated", ""),
            }
        )
    if feed.entries and not entries:
        raise ValueError('No usable entry identifiers')
    return entries


async def fetch_source(
    source: dict[str, Any],
    category: Optional[str] = None,
) -> list[dict]:
    """拉取单个订阅源。category 仅对支持参数的源有效。"""
    url = source["feed_url"]
    if category and source.get("category_param"):
        sep = "&" if "?" in url else "?"
        url += sep + urlencode({'category': category})

    timeout = aiohttp.ClientTimeout(total=_timeout_seconds())
    headers = dict(_HEADERS)
    try:
        from urllib.parse import urlparse
        origin = urlparse(source["feed_url"])
        headers["Referer"] = f"{origin.scheme}://{origin.netloc}/"
    except Exception:
        pass

    session = await _get_session()
    async with _REQUEST_LIMIT:
        async with session.get(url, headers=headers, timeout=timeout) as resp:
            if resp.status != 200:
                resp.raise_for_status()
                raise aiohttp.ClientError(f"HTTP {resp.status}")
            raw = await resp.read()

    return await asyncio.to_thread(_parse_entries, raw, source)


_NODELOC_TOPIC_RE = re.compile(r"https?://(?:www\.)?nodeloc\.com/t/([0-9]+)")
_ARTICLE_OP_RE = re.compile(r'<article[^>]*class="[^"]*\bop\b[^"]*"[^>]*>(.*?)</article>', re.S | re.I)
_PROSE_RE = re.compile(r'<div[^>]*class="[^"]*\bprose\b[^"]*"[^>]*>(.*?)</div>', re.S | re.I)
_NODESEEK_TOPIC_RE = re.compile(r"https?://(?:www\.)?nodeseek\.com/post-([0-9]+)")
_NODESEEK_ARTICLE_RE = re.compile(r'<article[^>]*class="[^"]*\bpost-content\b[^"]*"[^>]*>(.*?)</article>', re.S | re.I)
_TOPIC_CONTENT_CACHE: dict[str, tuple[float, str]] = {}
_TOPIC_CONTENT_CACHE_TTL = 300


def _html_tables_to_markdown(text: str) -> str:
    """把 HTML <table> 转成 Markdown 表格，避免表格内容被拆成一格一行。"""
    def repl(match):
        rows = []
        for tr in re.findall(r"(?is)<tr\b[^>]*>(.*?)</tr>", match.group(0)):
            cells = re.findall(r"(?is)<t[hd]\b[^>]*>(.*?)</t[hd]>", tr)
            if not cells:
                continue
            row = []
            for cell in cells:
                cell = re.sub(r"(?is)<br\s*/?>", " ", cell)
                cell = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", cell)
                cell = re.sub(r"<[^>]+>", "", cell)
                cell = html.unescape(cell)
                cell = re.sub(r"\s+", " ", cell).strip().replace("|", "\\|")
                row.append(cell)
            rows.append(row)
        if not rows:
            return ""
        width = max(len(r) for r in rows)
        rows = [r + [""] * (width - len(r)) for r in rows]
        lines = ["| " + " | ".join(rows[0]) + " |", "| " + " | ".join(["---"] * width) + " |"]
        lines += ["| " + " | ".join(r) + " |" for r in rows[1:]]
        return "\n" + "\n".join(lines) + "\n"
    return re.sub(r"(?is)<table\b[^>]*>.*?</table>", repl, text)


def _extract_nodeseek_op(raw: str) -> str:
    m = _NODESEEK_ARTICLE_RE.search(raw)
    if not m:
        return ""
    text = m.group(1)
    text = _html_tables_to_markdown(text)
    text = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", text)
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r"(?i)</(p|li|div|h[1-6]|tr|blockquote)>", "\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def _extract_nodeloc_op(raw: str) -> str:
    m = _ARTICLE_OP_RE.search(raw)
    chunk = m.group(1) if m else raw
    p = _PROSE_RE.search(chunk)
    if not p:
        return ""
    text = p.group(1)
    text = _html_tables_to_markdown(text)
    text = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", text)
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r"(?i)</(p|li|div|h[1-6]|tr|blockquote)>", "\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


async def fetch_topic_content(post: dict, max_chars: int = 4000) -> Optional[str]:
    """抓取 NodeLoc / NodeSeek 原帖首楼正文；不支持或失败返回 None。"""
    link = post.get("link") or ""
    url = None
    extractor = None
    m = _NODELOC_TOPIC_RE.search(link)
    if m:
        url = f"https://www.nodeloc.com/t/{m.group(1)}"
        extractor = _extract_nodeloc_op
    else:
        m = _NODESEEK_TOPIC_RE.search(link)
        if m:
            url = f"https://www.nodeseek.com/post-{m.group(1)}-1"
            extractor = _extract_nodeseek_op
    if not url or extractor is None:
        return None
    now = time.time()
    cached = _TOPIC_CONTENT_CACHE.get(link)
    if cached and now - cached[0] < _TOPIC_CONTENT_CACHE_TTL:
        text = cached[1]
    else:
        timeout = aiohttp.ClientTimeout(total=min(15.0, _timeout_seconds()))
        try:
            session = await _get_session()
            async with _REQUEST_LIMIT:
                async with session.get(url, headers=dict(_HEADERS), timeout=timeout) as resp:
                    if resp.status != 200:
                        logger.warning("正文抓取 HTTP %s: %s", resp.status, url)
                        return None
                    raw = await resp.text()
        except Exception as exc:
            logger.warning("正文抓取失败 %s: %s", url, exc)
            return None
        text = extractor(raw)
        text = strip_health_reports(text).strip()
        if not text:
            return None
        _TOPIC_CONTENT_CACHE[link] = (now, text)
        if len(_TOPIC_CONTENT_CACHE) > 200:
            oldest = min(_TOPIC_CONTENT_CACHE.items(), key=lambda kv: kv[1][0])[0]
            _TOPIC_CONTENT_CACHE.pop(oldest, None)
    if max_chars > 0 and len(text) > max_chars:
        text = text[:max_chars].rstrip() + "…"
    return text

_URL_START_RE = re.compile(r"https?://|www\.", re.I)
_URL_STOP_RE = re.compile(r"[\s\u4e00-\u9fff<>）)】」》，。！？；、,]")


def strip_links(text: str) -> str:
    """去掉 URL，避免链接里的字符被当成关键词命中；遇中文或空白即截止。"""
    if not text:
        return ""
    out = []
    i = 0
    while True:
        m = _URL_START_RE.search(text, i)
        if not m:
            out.append(text[i:])
            break
        out.append(text[i:m.start()])
        stop = _URL_STOP_RE.search(text, m.end())
        i = stop.start() if stop else len(text)
        out.append(" ")
    return "".join(out)


def matches(title: str, keyword: str, match_mode: str = "substring") -> bool:
    if match_mode == "regex":
        if len(keyword or "") > 512 or len(title or "") > 200_000:
            return False
        try:
            return bool(regex_module.search(keyword, title, regex_module.IGNORECASE, timeout=0.05))
        except (regex_module.error, TimeoutError):
            logger.warning("Invalid regex %r — treated as no-match", keyword)
            return False
    hay = (title or "").lower()
    kw = (keyword or "").lower()
    # 短纯英文关键词（rn/ccs/cdt 等，≤3 位）容易命中单词内部，要求词边界；
    # 4 位品牌词（halo/wawo）按包含匹配，避免漏掉 halocloud、wawo59
    if kw.isascii() and kw.isalpha() and len(kw) <= 3:
        # 同时把 . _ @ - 当作词内字符，避免 cc 命中 q10.cc.cd 这类邮箱/域名
        return re.search(r"(?<![a-z0-9._@-])" + re.escape(kw) + r"(?![a-z0-9._@-])", hay) is not None
    return kw in hay


def validate_rule(keyword: str, match_mode: str = "substring") -> None:
    """Validate a keyword rule and raise ValueError for unsafe or invalid input."""
    keyword = str(keyword or "")
    if not keyword.strip():
        raise ValueError("keyword must not be empty")
    if len(keyword) > 512:
        raise ValueError("keyword is too long")
    if match_mode not in {"substring", "regex"}:
        raise ValueError("unsupported match_mode")
    if match_mode == "regex":
        try:
            regex_module.compile(keyword)
        except regex_module.error as exc:
            raise ValueError(f"invalid regex: {exc}") from exc


_TEST_REPORT_TITLE_RE = re.compile(
    r"(?:^|[\[【(（\s])(?:TQ|NQ)(?:[\]】)）\s/+&]|$)"
    r"|NodeQuality|TCPQuality|TQ\s*测试|NQ\s*测试|晚高峰复测|(?:测速|测试|测评)报告|留档",
    re.I,
)
_SALE_OR_BUY_RE = re.compile(r"出(?!乎|价)|售|卖|转(?!发)|收", re.I)


def is_test_report_title(title: str) -> bool:
    """NQ/TQ/NodeQuality 等测试报告不是出售帖；出售帖附带测试链接则仍保留。"""
    text = title or ""
    if not _TEST_REPORT_TITLE_RE.search(text):
        return False
    return _SALE_OR_BUY_RE.search(text) is None


_TRADE_INTENT_RE = re.compile(
    r"(?<!推|冒)出(?!口|站|现|发|行|差|门|国|境|错|问题|故障|入|网|流|墙|版|处|租|来)"
    r"|售(?!后|前|票)"
    r"|(?<!中|流)转(?!发|换|码|接|向|存|圈|载|播|区|网|链|录|身|弯|折|盘)"
    # 单独提到溢价只是行情信息。出、售、转由上面的分支识别，求购仍交给黑名单和 is_buy_inquiry 过滤。
    r"|溢价\s*(?:[+＋]?\s*\d+(?:\.\d+)?\s*(?:元|刀|rmb|r)?\s*)?(?:求收|收(?!入|费|款)|卖)"
    r"|push|到期|剩余价值|折价|售价|清仓|甩卖",
    re.I,
)
_COMPLETED_SALE_RE = re.compile(
    r"已出(?:了|掉|完|清|售)?|已售(?:出|完|罄)?|售出(?:了|去)?|出(?:售)?(?:出去|完了?|掉了?|清了?|尽|了)|售罄|售完|出清|都出(?:了|去)?|全出(?:了|去)?|没出|未出|不出了|没有了",
    re.I,
)


# ── 求购/询卖问句 ─────────────────────────────────────────
# “有出绿云vds的吗”“taxi 有人出5刀/月这款吗”是在问别人卖不卖，不是卖家在出。
# 只认交易动词；排除“出问题/出教程/出过问题/出路”等常见非交易搭配。
_ASK_SELL_VERB = (
    r"(?:出售|"
    r"出(?!口|站|现|发|行|差|门|国|境|错|问题|故障|入|网|流|墙|版|处|租|过|路|面|品|演|镜|炉|血|局|钱|头|什|啥|账)|"
    r"卖|转让|转手|转售|出手|出货)"
)
_BUY_INQUIRY_TAIL = (
    r"(?:(?:个|位|名)?(?:哪位|哪个|哪些|谁|人|大佬|老哥|兄弟|老铁|朋友|坛友|群友|mjj|MJJ|老板|佬们|佬))?"
    r"(?:要|想|愿意|打算|准备|肯)?(?:在)?"
    + _ASK_SELL_VERB
)
_BUY_INQUIRY_STRONG_RE = re.compile(r"(?<!没)(?:有没有|有木有|有没|有无|可有)" + _BUY_INQUIRY_TAIL)
_BUY_INQUIRY_WEAK_RE = re.compile(r"(?<!没)(?:(?:还)?有|没人|没有人|没大佬|没有大佬|没老哥|没兄弟)" + _BUY_INQUIRY_TAIL)
_BUY_INQUIRY_WHO_RE = re.compile(
    r"(?:哪位|哪个|哪一位)(?:大佬|老哥|兄弟|朋友|坛友|群友|老板)?(?:要|想|愿意|打算)?(?:在)?"
    + _ASK_SELL_VERB
)
_BUY_INQUIRY_END_RE = re.compile(_ASK_SELL_VERB + r"(?:的)?\s*(?:吗|么|嘛|没|不)\s*[？?]?\s*$")
_BUY_INQUIRY_HISTORY_RE = re.compile(r"(?:有没有|有无|是否有|曾经有).{0,24}(?:放出过|卖过|转让过)|放出过.{0,24}(?:这款|这台|这个|那款|那台)", re.I)
_BUY_INQUIRY_PRICE_RE = re.compile(r"(?:多少|多少钱|几钱).{0,12}(?:能|可以|才|可)?(?:收|收到|买到|拿到)|(?:能|可以|才|可)收(?:到|得)多少", re.I)
_BUY_QUESTION_CUE_RE = re.compile(r"[吗？?]|(?:[么嘛]|[不没])\s*[？?]?\s*$")
_BUY_CONTACT_CUE_RE = re.compile(r"(?:联系|私信|私聊|滴滴|带价|报价|开价|出价|报个价|来报|来聊|pm|dd)", re.I)
# 直接向自己喊话：“吃灰的可以出给我”“可否转给我呢”“出我一台”都是在求购，
# 不是本人在卖；但“出我自用的绿云”这种“我”作定语的出售帖不算。
_BUY_TO_ME_RE = re.compile(
    r"(?:出|卖|转|转让|转手|转售|匀|让)给(?:我|俺|偶)"
    r"|(?:出|卖|转|转让|转手|转售)(?:我|俺)(?:一|个|台|款|条|只|把|枚|张|两|几|部|辆|份|波|[吗么嘛呗吧])"
)
# “收+600收独服，赶紧出”是求购帖，不是卖家出售。仅在“收”与
# 明确喊别人出货的语境同时出现时拦截，避免误伤“收款/收货后出…”等普通表达。
_BUY_MIXED_RE = re.compile(
    r"(?:[【\[]?收[】\]]?[^\n]{0,80}(?:赶紧出|有出的|出给我))"
    r"|(?:赶紧出|有出的|出给我)[^\n]{0,80}[【\[]?收[】\]]?",
    re.I,
)

# 英文求购：LowEndTalk 的 Service Transfers 属于交易分区，[WTB] 必须单独拦截。
_WTB_EN_RE = re.compile(
    r"(?<![A-Za-z])WTB(?![A-Za-z])|\bwant(?:ed|ing)?\s+to\s+buy\b|\blooking\s+to\s+buy\b",
    re.I,
)


def is_buy_inquiry(title: str) -> bool:
    """标题是求购/询卖（问别人有没有出某物，或喊话让对方出给自己），不是出售帖。"""
    text = title or ""
    if (_BUY_INQUIRY_STRONG_RE.search(text)
            or _BUY_INQUIRY_WHO_RE.search(text)
            or _BUY_INQUIRY_END_RE.search(text)
            or _BUY_INQUIRY_HISTORY_RE.search(text)
            or _BUY_INQUIRY_PRICE_RE.search(text)
            or _BUY_TO_ME_RE.search(text)
            or _BUY_MIXED_RE.search(text)
            or _WTB_EN_RE.search(text)):
        return True
    # “有出…吗/有人出…吗/有老哥要出…吗”：弱引导词还须带问句或求联系/报价的语气。
    return bool(_BUY_INQUIRY_WEAK_RE.search(text)
                and (_BUY_QUESTION_CUE_RE.search(text) or _BUY_CONTACT_CUE_RE.search(text)))


def has_trade_intent(title: str) -> bool:
    """标题是否带明显的出售/转让特征；已售罄/都出出去了/没出等回顾表述不算。"""
    text = title or ""
    if (_COMPLETED_SALE_RE.search(text) or is_buy_inquiry(text)
            or is_test_report_title(text)):
        return False
    return _TRADE_INTENT_RE.search(text) is not None


def exclude_trade_report(allowed, category, title: str) -> bool:
    """交易源的测评版和明确测试报告不参与直接匹配或 AI 复判。"""
    return allowed == {"trade"} and (
        canonical_category(category or "") == "review" or is_test_report_title(title)
    )


def section_allows(post_category, allowed, title: str, section_feed: bool) -> bool:
    """源锁定版块时，允许非目标版块中带出售特征的帖子参与匹配；求购问句一律跳过。"""
    if is_buy_inquiry(title):
        return False
    if allowed is None:
        return True
    cat = canonical_category(post_category or "")
    if cat is None:
        return bool(section_feed)
    if cat in allowed:
        return True
    return has_trade_intent(title)


_NON_BUY_SHOU_RE = re.compile(r"收(?:的|款|费|到|了|入|取|据|回|纳|管)|(?:刚|已|新|才|先|后)收")
_SELL_MARK_RE = re.compile(r"出(?!乎)|售|卖|转(?!发)|溢价|push|到期|剩余价值|折价", re.I)
# 明确出售动作：用于“出/收同时出现”时避免把转让帖当成纯求购帖。
# “出的联系/卖的私/出价”属于求购帖的常见说法，不算明确出售。
_STRONG_SELL_RE = re.compile(r"(?<!的)出(?!乎|价|的)|售(?!的|家)|卖(?!的|家)|转(?!发|的)", re.I)


def _is_buy_request(title: str) -> bool:
    """标题里出现“收某物”这种求购写法（刚收的/收款/收管理费不算）。"""
    text = title or ""
    start = 0
    while True:
        pos = text.find("收", start)
        if pos < 0:
            return False
        window = text[max(0, pos - 1): pos + 3]
        if not _NON_BUY_SHOU_RE.search(window):
            return True
        start = pos + 1


def is_blacklisted(post: dict, blacklist: list[dict]) -> Optional[str]:
    """命中黑名单则返回命中的词，否则 None。

    正文也参与匹配，但单字中文（如「收」）只看标题：
    正文里的「接收方」「回收」这类词会把正常出售帖误杀。
    """
    title = strip_links(post.get("title") or "")
    body = strip_links(title + " " + (post.get("summary") or ""))
    for rule in blacklist:
        if not rule.get("enabled", True):
            continue
        src = rule.get("source")
        if src and src != post.get("source"):
            continue
        keyword = (rule.get("keyword") or "").strip()
        if not keyword:
            continue
        mode = rule.get("match_mode") or "substring"
        title_only = mode == "substring" and len(keyword) == 1 and not keyword.isascii()
        if title_only:
            if keyword == "收":
                if "收" in title and (
                    (_is_buy_request(title) and not _STRONG_SELL_RE.search(title))
                    or not _SELL_MARK_RE.search(title)
                ):
                    return keyword
                continue
            if matches(title, keyword, mode):
                return keyword
            continue
        if matches(body, keyword, mode):
            return keyword
    return None
