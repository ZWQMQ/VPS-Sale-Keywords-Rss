"""多订阅源拉取 + 关键词匹配。不含 Telegram 代码。"""
from __future__ import annotations

import html
import logging
import re
import time
from typing import Any, Optional

import aiohttp
import feedparser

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


def strip_health_reports(text: str) -> str:
    """移除 xykt / Check.Place 系列的长篇体检报告，保留正文其余内容。"""
    text = str(text or '')
    if not text:
        return ''
    lines = text.splitlines()
    if len(lines) <= 1:
        positions = [text.find(m) for m in _REPORT_SINGLE_MARKERS if text.find(m) >= 0]
        if positions:
            pos = min(positions)
            if _REPORT_HINT_RE.search(text[pos:]):
                return text[:pos].rstrip()
        return text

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
    return '\n'.join(out).strip()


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


def source_slug(source_key: str, canonical):
    """把 canonical 翻译成该源接受的参数值；不支持则返回 None。"""
    if canonical is None:
        return None
    mapping = _SOURCE_SLUGS.get(source_key)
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
    return raw_id or link or None


def _parse_entries(raw: str, source: dict[str, Any]) -> list[dict]:
    feed = feedparser.parse(raw)
    kind = source.get("kind", "generic")
    entries: list[dict] = []
    for entry in feed.entries:
        post_id = _extract_post_id(entry, kind)
        if not post_id:
            continue

        tags = entry.get("tags") or []
        cat = tags[0].get("term", "") if tags else ""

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
    return entries


async def fetch_source(
    source: dict[str, Any],
    category: Optional[str] = None,
) -> list[dict]:
    """拉取单个订阅源。category 仅对支持参数的源有效。"""
    url = source["feed_url"]
    if category and source.get("category_param"):
        sep = "&" if "?" in url else "?"
        url = f"{url}{sep}category={category}"

    timeout = aiohttp.ClientTimeout(total=30)
    headers = dict(_HEADERS)
    try:
        from urllib.parse import urlparse
        origin = urlparse(source["feed_url"])
        headers["Referer"] = f"{origin.scheme}://{origin.netloc}/"
    except Exception:
        pass

    async with aiohttp.ClientSession(headers=headers, timeout=timeout) as session:
        async with session.get(url) as resp:
            if resp.status != 200:
                raise aiohttp.ClientError(f"HTTP {resp.status} from {url}")
            raw = await resp.text()

    return _parse_entries(raw, source)


_NODELOC_TOPIC_RE = re.compile(r"https?://(?:www\.)?nodeloc\.com/t/([0-9]+)")
_ARTICLE_OP_RE = re.compile(r'<article[^>]*class="[^"]*\bop\b[^"]*"[^>]*>(.*?)</article>', re.S | re.I)
_PROSE_RE = re.compile(r'<div[^>]*class="[^"]*\bprose\b[^"]*"[^>]*>(.*?)</div>', re.S | re.I)
_NODESEEK_TOPIC_RE = re.compile(r"https?://(?:www\.)?nodeseek\.com/post-([0-9]+)")
_NODESEEK_ARTICLE_RE = re.compile(r'<article[^>]*class="[^"]*\bpost-content\b[^"]*"[^>]*>(.*?)</article>', re.S | re.I)
_TOPIC_CONTENT_CACHE: dict[str, tuple[float, str]] = {}
_TOPIC_CONTENT_CACHE_TTL = 300


def _display_width(text: str) -> int:
    return sum(2 if ord(ch) > 127 else 1 for ch in str(text or ""))


def _wrap_table_fields(fields: list[str], limit: int = 56) -> list[str]:
    lines = []
    cur = ""
    for field in fields:
        field = field.strip()
        if not field:
            continue
        if not cur:
            cur = field
        elif _display_width(cur + " ｜ " + field) <= limit:
            cur += " ｜ " + field
        else:
            lines.append(cur)
            cur = field
    if cur:
        lines.append(cur)
    return lines


def _html_tables_to_text(text: str) -> str:
    """把 HTML <table> 转成卡片式纯文本，不依赖 Markdown 表格渲染。"""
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
                row.append(re.sub(r"\s+", " ", cell).strip())
            rows.append(row)
        if not rows:
            return ""
        header = rows[0]
        out = []
        for row in rows[1:]:
            if not any(cell for cell in row):
                continue
            if len(row) == 1:
                out.append("• " + row[0])
                continue
            title = row[0]
            fields = []
            for idx, val in enumerate(row[1:], 1):
                label = header[idx] if idx < len(header) else ""
                if label:
                    fields.append(f"{label}：{val}" if val else f"{label}：—")
                elif val:
                    fields.append(val)
            if title:
                out.append(f"• {title}")
            for line in _wrap_table_fields(fields):
                out.append("  " + line)
        if not out:
            out = [" ｜ ".join(row) for row in rows]
        return "\n" + "\n".join(out) + "\n"
    return re.sub(r"(?is)<table\b[^>]*>.*?</table>", repl, text)


def _extract_nodeseek_op(raw: str) -> str:
    m = _NODESEEK_ARTICLE_RE.search(raw)
    if not m:
        return ""
    text = m.group(1)
    text = _html_tables_to_text(text)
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
    text = _html_tables_to_text(text)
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
        timeout = aiohttp.ClientTimeout(total=15)
        try:
            async with aiohttp.ClientSession(headers=dict(_HEADERS), timeout=timeout) as session:
                async with session.get(url) as resp:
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
_URL_STOP_RE = re.compile(r"[ \t\r\n\u4e00-\u9fff<>）)】」》]")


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
        try:
            return bool(re.search(keyword, title, re.IGNORECASE))
        except re.error:
            logger.warning("Invalid regex %r — treated as no-match", keyword)
            return False
    hay = (title or "").lower()
    kw = (keyword or "").lower()
    # 短纯英文关键词（rn/ccs/cdt 等，≤3 位）容易命中单词内部，要求词边界；
    # 4 位品牌词（halo/wawo）按包含匹配，避免漏掉 halocloud、wawo59
    if kw.isascii() and kw.isalpha() and len(kw) <= 3:
        return re.search(r"(?<![a-z0-9])" + re.escape(kw) + r"(?![a-z0-9])", hay) is not None
    return kw in hay


_TRADE_INTENT_RE = re.compile(r"出|售|转|溢价|push|到期|剩余价值|折价|售价|清仓|甩卖", re.I)
_COMPLETED_SALE_RE = re.compile(
    r"已出(?:了|掉|完|清|售)?|出(?:售)?(?:出去|完了?|掉了?|清了?|尽|了)|售罄|售完|出清|都出(?:了|去)?|全出(?:了|去)?|没出|未出|不出了|没有了",
    re.I,
)


def has_trade_intent(title: str) -> bool:
    """标题是否带明显的出售/转让特征；已售罄/都出出去了/没出等回顾表述不算。"""
    text = title or ""
    if _COMPLETED_SALE_RE.search(text):
        return False
    return _TRADE_INTENT_RE.search(text) is not None


def section_allows(post_category, allowed, title: str, section_feed: bool) -> bool:
    """源锁定版块时，允许非目标版块中带出售特征的帖子参与匹配。"""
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
    title = post.get("title") or ""
    body = title + " " + (post.get("summary") or "")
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
                if "收" in title and (_is_buy_request(title) or not _SELL_MARK_RE.search(title)):
                    return keyword
                continue
            if matches(title, keyword, mode):
                return keyword
            continue
        if matches(body, keyword, mode):
            return keyword
    return None
