"""Telegram bot：命令处理 + 多源轮询 + AI 分析。"""
from __future__ import annotations

import asyncio
import hashlib
import html
import logging
import health
import re
import time
from datetime import datetime, timedelta
from typing import Optional

from telegram import Update
from telegram.constants import ParseMode
from telegram.error import NetworkError, RetryAfter
from telegram.ext import ContextTypes

import ai
import digest
import archive
import config
import monitor
import storage
import webhook

logger = logging.getLogger(__name__)

_rss_fail_count: dict[str, int] = {}
_alerted_sources: dict[str, int] = {}
_push_retry: dict[str, int] = {}
_poll_busy: bool = False
_source_fetch_tasks: dict[str, asyncio.Task] = {}
_delivery_task: Optional[asyncio.Task] = None
_delivery_pending: dict[str, tuple] = {}
_delivery_active: set[str] = set()
_resume_busy: bool = False
_flood_until: float = 0.0
_SHORT_FLOOD_MAX_RETRIES = 3
_SHORT_FLOOD_MAX_WAIT = 30


def _retry_after_seconds(exc) -> int:
    """把 RetryAfter 的 retry_after 统一成秒数（PTB 新版本是 timedelta）。"""
    raw = getattr(exc, "retry_after", 5)
    if hasattr(raw, "total_seconds"):
        try:
            return max(1, int(raw.total_seconds()))
        except Exception:
            return 5
    try:
        return max(1, int(raw))
    except Exception:
        return 5


def _mark_flood(wait_seconds: int) -> None:
    """记录 Telegram 限流窗口，窗口内不消耗推送重试次数。"""
    global _flood_until
    _flood_until = max(_flood_until, time.time() + wait_seconds)


def _flood_active():
    return time.time() < _flood_until


# ── 推送通道开关（存 settings 表，默认开启）──────────────
PUSH_TG_SETTING = "push_telegram"
PUSH_HOOK_SETTING = "push_webhook"


def _channel_enabled(channel: str) -> bool:
    """channel: telegram / webhook。默认开启，只有显式写成 false 才关闭。"""
    key = PUSH_TG_SETTING if channel == "telegram" else PUSH_HOOK_SETTING
    return storage.get_setting(key) != "false"


def _telegram_enabled() -> bool:
    return _channel_enabled("telegram")


def _webhook_enabled() -> bool:
    return _channel_enabled("webhook")


def _push_summary_html() -> str:
    tg = "开启" if _telegram_enabled() else "关闭"
    hook = "开启" if _webhook_enabled() else "关闭"
    return (
        "<b>推送通道</b>\n"
        f"Telegram：{tg}\n"
        f"Webhook：{hook}（{_esc(webhook.describe())}）"
    )


async def _reply(update, text: str, max_retries: int = 3, **kwargs):
    """回复命令。网络抖动/限流时重试，避免命令已生效却只回一句“执行失败”。"""
    msg = getattr(update, "message", None) or getattr(update, "effective_message", None)
    if msg is None:
        return None
    attempt = 0
    flood_retries = 0
    flood_wait = 0
    while attempt < max_retries:
        try:
            return await msg.reply_text(text, **kwargs)
        except RetryAfter as exc:
            wait = _retry_after_seconds(exc)
            if (wait > 15 or flood_retries >= _SHORT_FLOOD_MAX_RETRIES
                    or flood_wait + wait > _SHORT_FLOOD_MAX_WAIT):
                _mark_flood(wait)
                logger.warning("Telegram 限流 %ss，命令回执放弃发送", wait)
                return None
            flood_retries += 1
            flood_wait += wait
            await asyncio.sleep(wait)
            continue
        except Exception as exc:
            attempt += 1
            if attempt >= max_retries:
                logger.error("命令回执发送失败（已重试 %d 次）: %s", max_retries, exc)
                return None
            await asyncio.sleep(2 ** attempt)
    return None


def _esc(text: str) -> str:
    return html.escape(str(text))


def _authorized(update: Update) -> bool:
    return update.effective_user.id == config.ALLOWED_USER_ID


async def _forward_to_webhooks(text: str) -> bool:
    """转发到所有 webhook；关闭或未配置时返回 False。"""
    if not _webhook_enabled() or not webhook.is_configured():
        return False
    try:
        result = await webhook.send_all(text)
        ok = any(result.values()) if isinstance(result, dict) else bool(result)
        if not ok:
            logger.error("Webhook 全部转发失败")
        return ok
    except Exception as exc:
        logger.error("Webhook 转发异常（已忽略）: %s", exc)
        return False


def _webhook_target_id(hook: dict) -> str:
    """端点身份用哈希：库里不落 URL 或密钥。"""
    raw = ((hook.get("name") or "webhook") + chr(10) + (hook.get("url") or "")).encode("utf-8")
    return "hook:" + hashlib.sha256(raw).hexdigest()[:16]


def _webhook_targets() -> dict[str, dict]:
    hooks = config._unique_webhook_names(getattr(config, "WEBHOOKS", []))
    return {_webhook_target_id(hook): hook for hook in hooks}


def _split_utf8_bytes(text: str, limit: int = 4000) -> list[str]:
    """按 UTF-8 字节上限切分正文，避免截断中文或丢失尾部内容。"""
    if limit <= 0 or len(text.encode("utf-8")) <= limit:
        return [text]
    chunks: list[str] = []
    current: list[str] = []
    used = 0
    for char in str(text):
        size = len(char.encode("utf-8"))
        if current and used + size > limit:
            chunks.append("".join(current))
            current = []
            used = 0
        if size > limit:
            # 仅在极小 limit 下可能发生，避免永远无法推进。
            continue
        current.append(char)
        used += size
    if current or not chunks:
        chunks.append("".join(current))
    return chunks


def _active_targets() -> list[str]:
    """当前开启的推送目标：telegram 加每个 webhook 端点（端点级独立记账）。"""
    targets = []
    if _telegram_enabled():
        targets.append("telegram")
    if _webhook_enabled() and webhook.is_configured():
        targets.extend(sorted(_webhook_targets()))
    return targets


async def _send_to_target(context, target: str, html_text: str, plain_text: str) -> bool:
    """只发一个目标，失败不抛给上层。"""
    if target == "telegram":
        if not _telegram_enabled():
            return True
        return await _send_with_retry(
            context.bot, config.ALLOWED_USER_ID, html_text,
            parse_mode=ParseMode.HTML, disable_web_page_preview=True,
        )
    if not _webhook_enabled():
        return True
    hook = _webhook_targets().get(target)
    if hook is None:
        # 端点已从配置删除：视为不必再送，避免永远卡在队列里
        return True
    # 企业微信 markdown_v2 限制正文为 4096 字节。分片发送保留完整正文，
    # 只有所有分片都成功时才把该端点记为完成，失败端点会在下一轮单独重试。
    chunks = _split_utf8_bytes(plain_text, 4000) if hook.get("type") == "wecom" else [plain_text]
    for chunk in chunks:
        result = await webhook.send_all(chunk, hooks=[hook])
        if not any(result.values()):
            return False
    return True


async def _attempt(context, target, html_text, plain_text):
    try:
        ok = await _send_to_target(context, target, html_text, plain_text)
    except Exception as exc:
        logger.error('投递异常 %s %s', target, type(exc).__name__)
        ok = False
    health.failures[target] = 0 if ok else health.failures.get(target, 0) + 1
    return ok


async def _deliver_message(context, message_key: str,
                           html_text: str, plain_text: str) -> tuple[bool, list[str]]:
    """冻结正文与目标集合，逐目标记账；返回（是否全部送达，仍未送达的目标）。"""
    targets = _active_targets()
    if not targets:
        return True, []
    msg = storage.ensure_push_message(message_key, html_text, plain_text, targets)
    if not msg:
        return False, list(targets)
    for target in [t for t in msg["targets"] if t not in msg["done"]]:
        try:
            ok = await _attempt(context, target, msg["html_text"], msg["plain_text"])
        except Exception as exc:  # 单个目标异常不能拖垮其它目标
            logger.error("推送目标 %s 异常: %s", target, exc)
            ok = False
        if ok:
            msg = storage.mark_push_target(message_key, target) or msg
    remaining = [t for t in msg["targets"] if t not in msg["done"]]
    return not remaining, remaining


async def _send_with_retry(bot, chat_id: int, text: str, max_retries: int = 3, **kwargs) -> bool:
    """发送消息。Telegram 限流（RetryAfter）不算失败：短等继续，长等记录等待时间、本轮放弃。"""
    attempt = 0
    flood_retries = 0
    flood_wait = 0
    while attempt < max_retries:
        try:
            await bot.send_message(chat_id=chat_id, text=text, **kwargs)
            return True
        except RetryAfter as exc:
            wait = _retry_after_seconds(exc)
            if (wait <= 15 and flood_retries < _SHORT_FLOOD_MAX_RETRIES
                    and flood_wait + wait <= _SHORT_FLOOD_MAX_WAIT):
                flood_retries += 1
                flood_wait += wait
                logger.warning("Telegram 限流，等待 %ss 后重试", wait)
                await asyncio.sleep(wait)
                continue  # 不消耗重试次数
            _mark_flood(wait)
            logger.warning("Telegram 限流 %ss，本轮放弃推送，稍后重试", wait)
            return False
        except Exception as exc:
            attempt += 1
            if attempt >= max_retries:
                logger.error("发送失败（已重试 %d 次）: %s", max_retries, exc)
                return False
            await asyncio.sleep(2 ** attempt)
    return False


def _source_label(post: dict) -> str:
    return post.get("source_name") or post.get("source") or ""


_TELEGRAM_FULLTEXT_MAX_CHARS = 3000


def _summary_text(post: dict, max_chars: Optional[int] = None) -> str:
    if not config.SUMMARY_ENABLED:
        return ""
    body = (post.get("content") or post.get("summary") or "").strip()
    body = monitor.strip_health_reports(body).strip()
    if not body:
        return ""
    limit = config.NOTIFY_FULLTEXT_MAX_CHARS if post.get("content") else config.SUMMARY_MAX_CHARS
    if max_chars is not None and limit > 0:
        limit = min(limit, max_chars)
    if limit > 0 and len(body) > limit:
        body = body[:limit].rstrip() + "…"
    return body


_CN_BRAND_RE = re.compile(
    r"绿云|搬瓦工|腾讯云?|阿里云?|华为云?|谷歌云|甲骨文|亚马逊|火山引擎|"
    r"hosthatch|racknerd|colocrossing|cloudcone|v\.ps|akile|wawo|tamago|"
    r"dartnode|bytevirt|dmit|pqs|zouter|bero|nobrand|nnb|halo"
)
_SPEC_RE = re.compile(r"(\d{1,2})\s*[cC]\s*(\d{1,3})\s*[gG]")


def _history_tokens(text: str) -> set[str]:
    """从标题提取用于筛历史记录的英文/型号 token；数字和泛硬件词不算。"""
    tokens = set(re.findall(r"[a-z0-9]{3,}", (text or "").lower()))
    stop = {
        "vps", "push", "the", "and", "for", "with", "www", "com", "net", "org",
        "http", "https", "amd", "intel", "ddr4", "ddr5", "nvme", "ssd", "hdd",
        "kvm", "pro", "max", "plus", "year", "month",
    }
    out = {t for t in tokens if t not in stop and not t.isdigit()}
    # 中文品牌词典：中文标题提不出英文 token，靠这个才能匹配到本地历史里的同款
    for m in _CN_BRAND_RE.finditer((text or "").lower()):
        out.add(m.group(0))
    for m in _SPEC_RE.finditer(text or ""):
        out.add(f"{m.group(1)}c{m.group(2)}g")
    # 地区代码也是同款机型的强特征，避免同品牌其他地区帖子把本地区测试挤掉
    for m in re.finditer(r"(?<![a-z])(hk|sg|jp|tw|us|de|uk|fr|nl|ca|au|kr|in|br)(?![a-z])", (text or "").lower()):
        out.add(m.group(1))
    # 连写机型如 taxisg5 / datawavehk：拆出品牌与地区代码
    for m in re.finditer(r"(?<![a-z])([a-z]{3,}?)(hk|sg|jp|tw|us|de|uk|fr|nl|ca|au|kr|in|br)(?=\d|[^a-z]|$)", (text or "").lower()):
        out.add(m.group(1))
        out.add(m.group(2))
    return out


def _is_test_report_title(title: str) -> bool:
    """NQ/TQ/NodeQuality 等测试报告不是行情；出售帖附带测试链接则仍保留。"""
    return monitor.is_test_report_title(title)


def _filter_history(rows: list[dict], title: str, source: str | None = None) -> list[dict]:
    tokens = _history_tokens(title)
    if not tokens:
        # 中文标题提取不到型号 token 时，退回同源最近记录，避免把全站无关帖塞给 AI
        return [r for r in rows if not source or r.get("source") == source][:20]
    scored = []
    for row in rows:
        hay = ((row.get("title") or "") + " " + (row.get("summary") or "")).lower()
        hits = [t for t in tokens if t in hay]
        if not hits:
            continue
        # 品牌/长英文词权重更高，型号（2c4g）次之
        score = sum(2 if len(t) >= 4 and t.isalpha() else 1 for t in hits)
        if _is_test_report_title(row.get("title") or ""):
            score += 1
        scored.append((score, row))
    if not scored:
        return [r for r in rows if not source or r.get("source") == source][:20]
    scored.sort(key=lambda item: -item[0])
    sales = []
    reviews = []
    for _, row in scored:
        if _is_test_report_title(row.get("title") or ""):
            reviews.append(row)
        else:
            sales.append(row)
    # 行情与评测都需要证据，避免大量测试报告把出售帖挤出历史
    return sales[:12] + reviews[:8]


def _format_history(rows: list[dict], max_chars: int = 2500) -> str:
    """把近期 RSS 记录压成给 AI 的比价参考，标题里通常带价格。"""
    lines = []
    total = 0
    for row in rows:
        title = (row.get("title") or "").strip()
        if not title:
            continue
        summary = (row.get("summary") or "").strip().replace(chr(10), " ")
        label = "评测" if _is_test_report_title(title) else row.get("source")
        line = f"- [{label}] {title}"
        if summary:
            line += f"｜{summary[:120]}"
        link = row.get("link") or ""
        if link:
            line += f"｜{link}"
        if total + len(line) + 1 > max_chars:
            break
        lines.append(line)
        total += len(line) + 1
    return chr(10).join(lines) or "无"


_TG_TABLE_ROW_RE = re.compile(r"^\s*\|.*\|\s*$")
_TG_TABLE_SEP_RE = re.compile(r"^\s*\|(?:\s*:?-{2,}:?\s*\|)+\s*$")


def _tg_display_width(text: str) -> int:
    return sum(2 if ord(ch) > 127 else 1 for ch in str(text or ""))


def _tg_split_md_row(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in s.split("|")]


def _tg_truncate_cell(text: str, width: int) -> str:
    if _tg_display_width(text) <= width:
        return text
    out = ""
    w = 0
    for ch in text:
        cw = 2 if ord(ch) > 127 else 1
        if w + cw > width - 1:
            break
        out += ch
        w += cw
    return out + "…"


def _telegram_html_body(text: str) -> str:
    """Telegram 不支持表格；转为紧凑列表：表头只显示一次，每条数据一行标题 + 一行值。"""
    lines = str(text or "").splitlines()
    out = []
    i = 0
    n = len(lines)
    while i < n:
        if (i + 1 < n and _TG_TABLE_ROW_RE.match(lines[i])
                and _TG_TABLE_SEP_RE.match(lines[i + 1])):
            header = _tg_split_md_row(lines[i])
            j = i + 2
            rows = []
            while j < n and _TG_TABLE_ROW_RE.match(lines[j]) and not _TG_TABLE_SEP_RE.match(lines[j]):
                rows.append(_tg_split_md_row(lines[j]))
                j += 1
            cols = max([len(header)] + [len(r) for r in rows])
            header = [c.strip() for c in header] + [""] * (cols - len(header))
            block = []
            labels = [c for c in header if c]
            if len(labels) > 1:
                block.append(_esc(" / ".join(labels)))
            for row in rows:
                row = [c.strip() for c in row] + [""] * (cols - len(row))
                title = row[0]
                vals = [c for c in row[1:] if c]
                if title:
                    block.append("• " + _esc(title))
                if vals:
                    block.append("  " + _esc(" / ".join(vals)))
            if block:
                out.append("<pre>" + chr(10).join(block) + "</pre>")
                out.append("")
            i = j
        else:
            out.append(_esc(lines[i]))
            i += 1
    return chr(10).join(out).strip()


def _build_notification(post: dict, matched_keywords: list[str], ai_text: Optional[str] = None) -> str:
    kw_tags = " ".join(f"<code>{_esc(k)}</code>" for k in matched_keywords)
    cat = post.get("category") or ""
    cat_name = (monitor.CATEGORIES.get(cat)
                or monitor.CATEGORIES.get(monitor.canonical_category(cat) or "")
                or cat or "—")
    text = (
        f"🔔 <b>关键词提醒</b>  {kw_tags}\n\n"
        f"📌 <b>{_esc(post['title'])}</b>\n"
        f"🌐 {_esc(_source_label(post))}\n"
        f"🏷 {_esc(cat_name)}\n"
        f"👤 {_esc(post['author'])}\n"
        f"🔗 {_esc(post['link'])}"
    )
    body = _summary_text(post, _TELEGRAM_FULLTEXT_MAX_CHARS)
    if body and ai_text:
        # Reserve Telegram space for the analysis before rendering HTML.
        available = 4050 - len((html.unescape(text) + ai_text).encode('utf-16-le')) // 2
        if len(body.encode('utf-16-le')) > 2 * available:
            body = (body.encode('utf-16-le')[:2 * (available - 1)].decode('utf-16-le', 'ignore') + '…'
                    if available > 1 else '')
    if body:
        text += f"\n\n📝 {_telegram_html_body(body)}"
    if ai_text:
        text += f"\n\n🤖 <b>AI 分析</b>\n{_telegram_html_body(ai_text)}"
    return text


def _with_markdown_table_spacing(text: str) -> str:
    """Markdown 表格前必须空一行，否则企业微信等解析器会把它当普通段落。"""
    lines = str(text or "").splitlines()
    table_re = re.compile(r"^\s*\|.*\|\s*$")
    out = []
    i = 0
    while i < len(lines):
        if not table_re.match(lines[i]):
            out.append(lines[i])
            i += 1
            continue
        if out and out[-1].strip():
            out.append("")
        while i < len(lines) and table_re.match(lines[i]):
            out.append(lines[i])
            i += 1
        if i < len(lines) and lines[i].strip():
            out.append("")
    return chr(10).join(out)


def _build_notification_plain(post: dict, matched_keywords: list[str], ai_text: Optional[str] = None) -> str:
    kw_tags = " ".join(matched_keywords)
    cat = post.get("category") or ""
    cat_name = (monitor.CATEGORIES.get(cat)
                or monitor.CATEGORIES.get(monitor.canonical_category(cat) or "")
                or cat or "—")
    text = (
        f"🔔 关键词提醒  {kw_tags}\n\n"
        f"📌 {post['title']}\n"
        f"🌐 {_source_label(post)}\n"
        f"🏷 {cat_name}\n"
        f"👤 {post['author']}\n"
        f"🔗 {_esc(post['link'])}"
    )
    body = _summary_text(post)
    if body:
        text += f"\n\n📝 {_with_markdown_table_spacing(body)}"
    if ai_text:
        text += f"\n\n🤖 AI 分析\n{ai_text}"
    return text


def _build_ai_notification(post: dict, ai_text: str) -> str:
    """分开推送时的 AI 消息：带原帖标题和链接，方便对应。"""
    return (
        "🤖 <b>AI 分析</b>\n"
        f"📌 <a href=\"{_esc(post.get('link') or '')}\">{_esc(post.get('title') or '')}</a>\n\n"
        f"{_telegram_html_body(ai_text)}"
    )


def _build_ai_notification_plain(post: dict, ai_text: str) -> str:
    return (
        "🤖 AI 分析\n"
        f"📌 {post.get('title') or ''}\n"
        f"🔗 {post.get('link') or ''}\n\n"
        f"{ai_text}"
    )


async def _analyze_post(post: dict) -> tuple[dict, Optional[str]]:
    """抓正文 + 查历史 + 调 AI；返回（可能补过正文的）post 和分析结果。"""
    if config.AI_FETCH_FULLTEXT:
        content = await monitor.fetch_topic_content(post, config.AI_MAX_INPUT_CHARS)
        if content:
            post = {**post, "content": content}
            logger.info("[正文] %s 字: %s", len(content), post["title"][:30])

    tokens = _history_tokens(post.get("title") or "")
    since = None
    if config.AI_HISTORY_DAYS > 0:
        since = (datetime.utcnow() - timedelta(days=config.AI_HISTORY_DAYS)).isoformat()
    history_rows = storage.query_feed_items(
        since=since,
        source=None if tokens else post.get("source"),
        tokens=tokens or None,
        limit=config.AI_HISTORY_MAX_ROWS,
    )
    history_rows = [r for r in history_rows if r.get("link") != post.get("link")]
    history_rows = _filter_history(history_rows, post.get("title") or "", post.get("source"))
    history = _format_history(history_rows)

    ai_text = await ai.analyze(post, history)
    if ai_text:
        logger.info("[AI] 已分析: %s", post["title"][:40])
    return post, ai_text


def _post_message_key(post_key: Optional[str], post: dict) -> str:
    return "post:" + (post_key or f"{post.get('source')}:{post.get('post_id')}")


async def _with_full_content(post: dict) -> dict:
    """优先抓原帖正文用于推送文本；失败时退回 RSS 摘要。"""
    if post.get("content"):
        return post
    try:
        content = await monitor.fetch_topic_content(post, max(config.AI_MAX_INPUT_CHARS, config.NOTIFY_FULLTEXT_MAX_CHARS))
    except Exception as exc:
        logger.warning("原帖正文抓取异常，使用 RSS 摘要: %s", exc)
        return post
    if content:
        return {**post, "content": content}
    return post


def _active_keywords_or_all(matched_keywords: list[str]) -> list[str]:
    """读取当前启用关键词；已从数据库删除的关键词不再参与推送。读取失败时放行，避免误丢通知。"""
    try:
        active = {
            str(kw.get("keyword") or "").strip().lower()
            for kw in storage.list_keywords()
            if kw.get("enabled", True)
        }
    except Exception as exc:
        logger.warning("读取关键词表失败，跳过删除复查: %s", exc)
        return list(matched_keywords or [])
    return [k for k in (matched_keywords or []) if str(k).strip().lower() in active]


def _pending_delivery_keywords(post_key: str) -> Optional[list[str]]:
    try:
        for item in storage.pending_deliveries():
            if item.get("post_key") == post_key:
                return item.get("keywords") or []
    except Exception:
        pass
    return None


async def _deliver_notification(context, post: dict, matched_keywords: list[str],
                                ai_text: Optional[str],
                                post_key: Optional[str] = None) -> tuple[bool, list[str]]:
    """返回（是否所有渠道都送达，仍未送达的目标）；不再用「任一成功」判断整帖成功。"""
    if not _active_targets():
        logger.info("推送通道均已关闭，跳过: %s", post["title"][:40])
        return True, []
    matched_keywords = _active_keywords_or_all(matched_keywords)
    if not matched_keywords:
        logger.info("命中关键词已删除，取消推送: %s", post["title"][:40])
        return True, []
    post = await _with_full_content(post)
    key = _post_message_key(post_key, post)
    complete, remaining = await _deliver_message(
        context, key,
        _build_notification(post, matched_keywords, ai_text),
        _build_notification_plain(post, matched_keywords, ai_text),
    )
    if complete:
        storage.delete_push_message(key)
    return complete, remaining


_ai_notice_lock = asyncio.Lock()
_NOTICE_BACKOFF_MAX = 900


def _notice_delay(attempts: int) -> int:
    return min(5 * (2 ** min(max(attempts, 1) - 1, 7)), _NOTICE_BACKOFF_MAX)


async def ai_switch_notifications(context) -> None:
    """持久化队列：每个事件、每个渠道独立重试；单个渠道故障不阻塞其它事件。"""
    async with _ai_notice_lock:
        now = time.time()
        labels = {"primary": "主模型", "backup": "备用模型"}
        for event in storage.due_ai_switch_events(now, 20):
            text = f"🔄 AI 切换：{labels[event['previous']]} → {labels[event['current']]}"
            text += chr(10) + f"原因：{event['reason']}"
            if not event["tg_done"] and now >= float(event["tg_next_at"] or 0):
                if not _telegram_enabled():
                    storage.mark_ai_switch_delivery(event["id"], "tg")
                elif await _send_with_retry(context.bot, config.ALLOWED_USER_ID, text):
                    storage.mark_ai_switch_delivery(event["id"], "tg")
                else:
                    attempts = int(event["tg_attempts"] or 0) + 1
                    delay = _notice_delay(attempts)
                    storage.record_ai_switch_failure(event["id"], "tg", attempts, now + delay)
                    logger.error("AI 切换通知 Telegram 发送失败（第 %d 次），%d 秒后重试", attempts, delay)
            if not event["hook_done"] and now >= float(event["hook_next_at"] or 0):
                if not _webhook_enabled() or not webhook.is_configured() or await _forward_to_webhooks(text):
                    storage.mark_ai_switch_delivery(event["id"], "hook")
                else:
                    attempts = int(event["hook_attempts"] or 0) + 1
                    delay = _notice_delay(attempts)
                    storage.record_ai_switch_failure(event["id"], "hook", attempts, now + delay)
                    logger.error("AI 切换通知 webhook 发送失败（第 %d 次），%d 秒后重试", attempts, delay)


async def ai_recovery_check(context) -> None:
    await ai.check_primary_recovery()
    await ai_switch_notifications(context)


async def _deliver_ai_notification(context, post: dict, ai_text: str,
                                   post_key: Optional[str] = None) -> tuple[bool, list[str]]:
    """AI 追加消息单独记账：正文留在库里，失败可跨轮次补发。"""
    if not _active_targets():
        logger.info("推送通道均已关闭，跳过 AI 分析推送: %s", post["title"][:40])
        return True, []
    if post_key:
        pending_kws = _pending_delivery_keywords(post_key)
        if pending_kws is not None and not _active_keywords_or_all(pending_kws):
            logger.info("命中关键词已删除，取消 AI 分析推送: %s", post["title"][:40])
            return True, []
    key = "ai:" + (post_key or f"{post.get('source')}:{post.get('post_id')}")
    complete, remaining = await _deliver_message(
        context, key,
        _build_ai_notification(post, ai_text),
        _build_ai_notification_plain(post, ai_text),
    )
    if complete:
        storage.delete_push_message(key)
    return complete, remaining


def _record_delivery(
    post_key: str,
    post: dict,
    kws: list[str],
    delivered: bool,
    ai_used: bool,
    keep_queued: bool = False,
) -> None:
    status = "sent" if delivered else "failed"
    if delivered:
        storage.mark_seen(post_key)
        _push_retry.pop(post_key, None)
        if not keep_queued:
            storage.remove_delivery(post_key)
    elif _flood_active():
        # 限流期间不算推送失败：本轮不累计次数，避免帖子被“重试到放弃”而丢失
        logger.warning("Telegram 限流中，本轮暂缓推送: %s", post["title"][:40])
    else:
        tries = _push_retry.get(post_key, 0) + 1
        _push_retry[post_key] = tries
        if tries >= config.PUSH_MAX_RETRIES:
            storage.mark_seen(post_key)
            storage.remove_delivery(post_key)
            # 放弃后连未完成的消息记录一起删掉，否则补发任务会无限重试
            storage.delete_push_message(_post_message_key(post_key, post))
            _push_retry.pop(post_key, None)
            logger.error("推送连续失败 %d 次，放弃: %s", tries, post["title"][:40])
        else:
            logger.warning("推送失败，第 %d 次，下轮重试: %s", tries, post["title"][:40])
    for kw in kws:
        storage.log_notification(
            post_key, post["post_id"], post["source"],
            kw, post["title"], post["link"], post["category"], post["author"],
            status, ai_used=ai_used,
        )


# -- Commands --

async def on_error(update, context) -> None:
    """椒获命令/任务异常：记日志，并尽量告知用户，避免无任何反馈的静默失败。"""
    err = getattr(context, "error", None)
    if update is None and isinstance(err, (NetworkError, RetryAfter)):
        # Telegram 轮询/限流异常由 PTB 自动重试，没有“命令”失败，避免误发告警。
        logger.warning("Telegram 轮询网络异常，稍后自动重试: %s", err)
        return
    logger.error("命令执行异常: %s", err, exc_info=err)
    try:
        target = None
        if update is not None:
            target = getattr(update, "effective_message", None) or getattr(update, "message", None)
        text = "⚠️ 命令执行失败：" + str(err)[:200]
        if target is not None:
            await target.reply_text(text)
        elif config.ALLOWED_USER_ID:
            await context.bot.send_message(chat_id=config.ALLOWED_USER_ID, text=text)
    except Exception as notify_exc:
        logger.error("错误通知发送失败: %s", notify_exc)


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _authorized(update):
        return
    srcs = "、".join(f"{s['name']}({s['key']})" for s in config.SOURCES if s.get("enabled"))
    ai_line = "开启" if ai.is_enabled() else "关闭"
    if not ai.is_enabled():
        failover_line = "AI 未启用"
    elif not ai.backup_configured():
        failover_line = "未配置备用模型"
    else:
        current = "备用模型" if ai.active_provider() == "backup" else "主模型"
        failover_line = f"已启用（当前：{current}；备用时每 {config.AI_HEALTH_INTERVAL} 秒检查主模型）"
    tg_line = "开启" if _telegram_enabled() else "关闭"
    hook_line = "开启" if _webhook_enabled() else "关闭"
    await _reply(update, 
        "🤖 <b>RSShub</b> — 多源 RSS 关键词监控 + AI 分析\n\n"
        f"<b>订阅源</b>：{_esc(srcs)}\n"
        f"<b>AI 分析</b>：{_esc(ai_line)}\n"
        f"<b>AI 主备</b>：{_esc(failover_line)}\n"
        f"<b>推送</b>：TG {tg_line} / Webhook {hook_line}\n\n"
        "<b>关键词</b>\n"
        "/add &lt;词&gt; [源]\n"
        "/remove &lt;词&gt; [源]\n"
        "/list — 列出关键词\n"
        "\n"
        "<b>黑名单</b>\n"
        "/block &lt;词&gt; [源]\n"
        "/unblock &lt;词&gt; [源]\n"
        "/blocks — 列出黑名单\n"
        "\n"
        "<b>运行</b>\n"
        "/status — 运行状态\n"
        "/pause /resume — 暂停或恢复\n"
        "/history [N] — 最近通知\n"
        "/range &lt;起&gt; [止] [源] — 范围查历史\n"
        "/sources — 订阅源详情\n"
        "/testhook — 测试 webhook\n\n"
        "<b>推送开关</b>\n"
        "/push — 查看通道状态\n"
        "/push tg on|off — 开关 Telegram 推送\n"
        "/push hook on|off — 开关 Webhook 推送\n\n"
        "/rank — 溢价榜（on/off/now）\n/digest — 每日日报（now/on/off）\n\n"
        "<b>AI</b>\n"
        "/ai — AI 配置与主备状态\n"
        "/combine [on/off] — 查看或切换 RSS 与 AI 合并推送\n"
        "/aitest [primary|backup] — 测试模型分析\n"
        "/analyze &lt;标题&gt; — 手工试分析",
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )


async def cmd_add(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _authorized(update):
        return
    args = context.args or []
    if not args:
        await _reply(update, 
            "用法：<code>/add &lt;关键词&gt; [源]</code>\n"
            "例：<code>/add 大盘</code>\n"
            "例：<code>/add 大盘 sbsb</code>\n"
            "源可选：%s；不写则对所有源生效。" % " / ".join(src["key"] for src in config.SOURCES),
            parse_mode=ParseMode.HTML,
        )
        return
    keyword = (args[0] if args else "").strip()
    if not keyword:
        await _reply(update, "❌ 关键词不能为空", parse_mode=ParseMode.HTML)
        return
    rest = [a.strip().lower() for a in args[1:]]

    # 智能解构：只识别订阅源 key；交易板块已全局锁定
    source = None
    for token in rest:
        if token in {src["key"] for src in config.SOURCES}:
            source = token
        elif token in ("trade", "交易"):
            # 兼容旧用法：交易板块已全局锁定，写了也直接忽略
            continue
        else:
            valid_src = ", ".join(src["key"] for src in config.SOURCES)
            await _reply(update, 
                f"❌ 无法识别 <code>{_esc(token)}</code>\n\n<b>源</b>：{_esc(valid_src)}",
                parse_mode=ParseMode.HTML,
            )
            return
    # 重复检验：全局规则已覆盖所有源，再加同名词的源限定规则是纯冗余
    dup = [
        k for k in storage.list_keywords()
        if k["keyword"].lower() == keyword.lower()
        and (k["source"] is None or k["source"] == source)
    ]
    if dup:
        covered = "全部源" if dup[0]["source"] is None else f"源={dup[0]['source']}"
        await _reply(update, 
            f"⚠️ 已存在：<code>{_esc(keyword)}</code>（{_esc(covered)}），无需重复添加",
            parse_mode=ParseMode.HTML,
        )
        return

    if storage.add_keyword(keyword, source=source, category=None):
        scope = [f"源={source}"] if source else []
        scope_text = f"（{'，'.join(scope)}）" if scope else "（全部）"
        await _reply(update, f"✅ 已添加：<code>{_esc(keyword)}</code> {_esc(scope_text)}", parse_mode=ParseMode.HTML)
    else:
        await _reply(update, f"⚠️ 已存在：<code>{_esc(keyword)}</code>", parse_mode=ParseMode.HTML)


async def cmd_remove(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _authorized(update):
        return
    args = context.args or []
    if not args:
        await _reply(update, "用法：<code>/remove &lt;关键词&gt; [源]</code>", parse_mode=ParseMode.HTML)
        return
    keyword = (args[0] if args else "").strip()
    if not keyword:
        await _reply(update, "❌ 关键词不能为空", parse_mode=ParseMode.HTML)
        return
    rest = [a.strip().lower() for a in args[1:]]

    source = None
    for token in rest:
        if token in {src["key"] for src in config.SOURCES}:
            source = token
        elif token in ("trade", "交易"):
            continue
        else:
            await _reply(update, 
                f"❌ 无法识别 <code>{_esc(token)}</code>\n\n"
                f"<b>源</b>：{_esc(', '.join(src['key'] for src in config.SOURCES))}",
                parse_mode=ParseMode.HTML,
            )
            return
    n = storage.remove_keyword(keyword, source=source)
    if n:
        await _reply(update, f"🗑 已删除 <code>{_esc(keyword)}</code>（{n} 条）", parse_mode=ParseMode.HTML)
    else:
        await _reply(update, f"❌ 未找到 <code>{_esc(keyword)}</code>", parse_mode=ParseMode.HTML)


async def cmd_list(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _authorized(update):
        return
    kws = storage.list_keywords()
    if not kws:
        await _reply(update, "暂无关键词，用 /add 添加")
        return
    lines = [f"<b>关键词规则（{len(kws)} 条）</b>\n"]
    for kw in kws:
        flag = "✅" if kw["enabled"] else "⏸"
        scope = []
        if kw["source"]:
            scope.append(kw["source"])
        if kw["category"]:
            scope.append(kw["category"])
        scope_text = f" [{'/'.join(scope)}]" if scope else " [全部]"
        mode = "" if kw["match_mode"] == "substring" else f" ({kw['match_mode']})"
        lines.append(f"{flag} <code>{_esc(kw['keyword'])}</code>{_esc(scope_text)}{mode}")
    await _reply(update, "\n".join(lines), parse_mode=ParseMode.HTML)


async def cmd_block(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _authorized(update):
        return
    args = context.args or []
    if not args:
        await _reply(update, 
            "用法：<code>/block &lt;关键词&gt; [源]</code>\n"
            "例：<code>/block 骗子</code>\n"
            "例：<code>/block 套路 nodeloc</code>",
            parse_mode=ParseMode.HTML,
        )
        return
    keyword = args[0].strip()
    if not keyword:
        await _reply(update, "❌ 关键词不能为空", parse_mode=ParseMode.HTML)
        return
    source = None
    for token in (a.strip().lower() for a in args[1:]):
        if token in {src["key"] for src in config.SOURCES}:
            source = token
        else:
            valid_src = ", ".join(src["key"] for src in config.SOURCES)
            await _reply(update, 
                f"❌ 无法识别 <code>{_esc(token)}</code>\n\n<b>源</b>：{_esc(valid_src)}",
                parse_mode=ParseMode.HTML,
            )
            return
    if storage.add_blacklist(keyword, source=source):
        scope_text = f"（源={source}）" if source else "（全部源）"
        await _reply(update, 
            f"🚫 已加入黑名单：<code>{_esc(keyword)}</code> {_esc(scope_text)}",
            parse_mode=ParseMode.HTML,
        )
    else:
        await _reply(update, 
            f"⚠️ 黑名单里已有：<code>{_esc(keyword)}</code>", parse_mode=ParseMode.HTML
        )


async def cmd_unblock(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _authorized(update):
        return
    args = context.args or []
    if not args:
        await _reply(update, 
            "用法：<code>/unblock &lt;关键词&gt; [源]</code>", parse_mode=ParseMode.HTML
        )
        return
    keyword = args[0].strip()
    if not keyword:
        await _reply(update, "❌ 关键词不能为空", parse_mode=ParseMode.HTML)
        return
    source = None
    for token in (a.strip().lower() for a in args[1:]):
        if token in {src["key"] for src in config.SOURCES}:
            source = token
        else:
            valid_src = ", ".join(src["key"] for src in config.SOURCES)
            await _reply(update, 
                f"❌ 无法识别 <code>{_esc(token)}</code>\n\n<b>源</b>：{_esc(valid_src)}",
                parse_mode=ParseMode.HTML,
            )
            return
    n = storage.remove_blacklist(keyword, source=source)
    if n:
        await _reply(update, 
            f"🗑 已移出黑名单：<code>{_esc(keyword)}</code>（{n} 条）",
            parse_mode=ParseMode.HTML,
        )
    else:
        await _reply(update, 
            f"❌ 黑名单里没有 <code>{_esc(keyword)}</code>", parse_mode=ParseMode.HTML
        )


async def cmd_blocks(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _authorized(update):
        return
    rules = storage.list_blacklist()
    if not rules:
        await _reply(update, "黑名单为空，用 /block 添加")
        return
    lines = [f"<b>黑名单（{len(rules)} 条）</b>\n"]
    for r in rules:
        flag = "✅" if r["enabled"] else "⏸"
        scope = f" [{r['source']}]" if r["source"] else " [全部]"
        mode = "" if r["match_mode"] == "substring" else f" ({r['match_mode']})"
        lines.append(f"{flag} <code>{_esc(r['keyword'])}</code>{_esc(scope)}{mode}")
    await _reply(update, "\n".join(lines), parse_mode=ParseMode.HTML)


async def cmd_sources(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _authorized(update):
        return
    lines = ["<b>订阅源</b>\n"]
    for s in config.SOURCES:
        state = "✅" if s.get("enabled") else "⏸"
        lines.append(f"{state} <b>{_esc(s['name'])}</b>（<code>{_esc(s['key'])}</code>）\n   {_esc(health.describe(s['key']))}")
    await _reply(update, "\n".join(lines), parse_mode=ParseMode.HTML)


def _combine_enabled():
    saved = storage.get_setting('ai_combine_push')
    return config.AI_COMBINE_PUSH if saved is None else saved == 'true'


def _combine_label():
    return '合并（等待 AI 后一起发）' if _combine_enabled() else '分开（先原帖，后 AI）'


async def cmd_combine(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _authorized(update):
        return
    args = [arg.lower() for arg in (context.args or [])]
    if args and args not in (['on'], ['off']):
        await _reply(update, '用法：/combine 查询，/combine on 合并，/combine off 分开')
        return
    if args:
        storage.set_setting('ai_combine_push', 'true' if args == ['on'] else 'false')
    note = '新入队的帖子使用此设置。' if args else '/combine on 合并，/combine off 分开。'
    if not ai.is_enabled():
        note += '当前未启用 AI，仅发送原帖。'
    await _reply(update, f'RSS 与 AI 推送方式：{_combine_label()}\n{note}')


async def cmd_status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _authorized(update):
        return
    kws = storage.list_keywords()
    enabled = [k for k in kws if k["enabled"]]
    paused = storage.get_setting("paused") == "true"
    history_count = storage.count_notifications()
    ai_state = f"✅ {config.AI_MODEL}" if ai.is_enabled() else "❌ 未启用"
    try:
        info = storage.feed_archive_stats()
        archive_line = (
            f"归档：{len(info['archives'])} 个月 / {info['archive_rows']} 条 / "
            f"{info['archive_bytes'] / 1024 / 1024:.1f} MB\n"
            f"保留：{config.ARCHIVE_RETENTION}（热库 {config.FEED_HOT_KEEP_DAYS} 天）\n"
        )
    except Exception:
        archive_line = "归档：读取失败\n"
    await _reply(update, 
        "<b>运行状态</b>\n\n"
        f"运行：{'⏸ 已暂停' if paused else '✅ 正常'}\n"
        f"轮询：{config.POLL_INTERVAL}s\n"
        f"RSS 与 AI：{_combine_label()}\n"
        f"订阅源：{len([s for s in config.SOURCES if s.get('enabled')])} 个\n"
        f"关键词：{len(enabled)}/{len(kws)} 启用\n"
        f"通知历史：{history_count} 条\n"
        f"推送：TG {'开' if _telegram_enabled() else '关'} / Webhook {'开' if _webhook_enabled() else '关'}\n"
        f"{archive_line}"
        f"AI：{_esc(ai_state)}",
        parse_mode=ParseMode.HTML,
    )


async def cmd_push(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _authorized(update):
        return
    args = [a.strip().lower() for a in (context.args or [])]
    if not args:
        await _reply(update, _push_summary_html(), parse_mode=ParseMode.HTML)
        return
    aliases = {"tg": "telegram", "telegram": "telegram",
               "hook": "webhook", "webhook": "webhook", "wh": "webhook", "all": "all"}
    channel = aliases.get(args[0])
    action = args[1] if len(args) > 1 else ""
    if channel is None or action not in ("on", "off"):
        await _reply(update, "用法：/push tg on|off、/push hook on|off，不带参数查看当前状态")
        return
    enabled = action == "on"
    targets = ["telegram", "webhook"] if channel == "all" else [channel]
    for ch in targets:
        storage.set_setting(PUSH_TG_SETTING if ch == "telegram" else PUSH_HOOK_SETTING,
                            "true" if enabled else "false")
    await _reply(update, _push_summary_html(), parse_mode=ParseMode.HTML)


async def cmd_pause(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _authorized(update):
        return
    storage.set_setting("paused", "true")
    await _reply(update, "⏸ 已暂停推送（仍会标记已读）")


async def cmd_resume(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _authorized(update):
        return
    storage.set_setting("paused", "false")
    await _reply(update, "✅ 已恢复推送")


async def cmd_history(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _authorized(update):
        return
    limit = 10
    if context.args:
        try:
            limit = max(1, min(50, int(context.args[0])))
        except ValueError:
            pass
    rows = storage.get_history(limit=limit)
    if not rows:
        await _reply(update, "暂无通知记录")
        return
    lines = [f"<b>最近 {len(rows)} 条通知</b>\n"]
    for r in rows:
        flag = "🤖" if r["ai_used"] else "•"
        src = r["source"] or ""
        lines.append(
            f"{flag} <a href=\"{r['link']}\">{_esc(r['title'][:40])}</a>\n"
            f"   <code>{_esc(r['keywords'])}</code> · {_esc(src)}"
        )
    await _reply(update, "\n".join(lines), parse_mode=ParseMode.HTML, disable_web_page_preview=True)


async def cmd_range(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """按时间范围查历史库（热库 + 按月归档）。"""
    if not _authorized(update):
        return
    if not context.args:
        await _reply(update, 
            "用法：/range <起> [止] [源]\n"
            "例：/range 2026-01 2026-03\n"
            "    /range 2026-01-15 nodeseek"
        )
        return

    since = context.args[0]
    until = since
    source = None
    for arg in context.args[1:]:
        if re.fullmatch(r"\d{4}-\d{2}(-\d{2})?", arg):
            until = arg
        else:
            source = arg
    try:
        archive.range_bounds(since, until)
    except ValueError:
        await _reply(update, "时间格式：YYYY-MM 或 YYYY-MM-DD，且起始要早于结束")
        return

    total = storage.count_feed_items(since=since, until=until, source=source)
    rows = storage.query_feed_items(since=since, until=until, source=source, limit=10)
    if not total:
        await _reply(update, f"范围 {since} ~ {until} 没有记录")
        return

    lines = [
        f"<b>{_esc(since)} ~ {_esc(until)}</b>（UTC）",
        f"约 {total} 条，显示前 {len(rows)} 条",
    ]
    for r in rows:
        lines.append(
            f"• <a href=\"{_esc(r.get('link') or '')}\">"
            f"{_esc((r.get('first_seen') or '')[:10])} "
            f"[{_esc(r.get('source') or '')}] {_esc((r.get('title') or '')[:40])}</a>"
        )
    await _reply(update, 
        "\n".join(lines), parse_mode=ParseMode.HTML, disable_web_page_preview=True
    )


async def cmd_ai(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _authorized(update):
        return
    if not ai.is_enabled():
        await _reply(update, 
            "AI 分析未启用。需在 .env 设置：\n"
            "<code>AI_ENABLED=true</code>\n"
            "<code>AI_BASE_URL=https://api.deepseek.com/v1</code>\n"
            "<code>AI_API_KEY=sk-...</code>\n"
            "<code>AI_MODEL=deepseek-chat</code>",
            parse_mode=ParseMode.HTML,
        )
        return
    key = config.AI_API_KEY
    masked = (key[:6] + "…" + key[-4:]) if len(key) > 12 else "***"
    await _reply(update, 
        "<b>AI 配置</b>\n\n"
        f"状态：✅ 启用\n"
        f"地址：<code>{_esc(config.AI_BASE_URL)}</code>\n"
        f"模型：<code>{_esc(config.AI_MODEL)}</code>\n"
        f"密钥：<code>{_esc(masked)}</code>\n"
        f"超时：{config.AI_TIMEOUT}s\n"
        f"最大输出：{config.AI_MAX_TOKENS} tokens\n"
        f"失败时仍推送：{'是' if config.AI_FALLBACK_NOTIFY else '否'}\n"
        f"推送方式：{_combine_label()}（/combine）\n"
        f"当前使用：{'备用模型' if ai.active_provider() == 'backup' else '主模型'}\n"
        f"备用模型：{_esc(config.AI_BACKUP_MODEL) if ai.backup_configured() else '未配置'}\n"
        f"主模型恢复检查：{config.AI_HEALTH_INTERVAL} 秒（使用备用时）",
        parse_mode=ParseMode.HTML,
    )


async def cmd_aitest(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _authorized(update):
        return
    args = context.args or []
    if args and (len(args) != 1 or args[0].lower() not in ("primary", "backup")):
        await _reply(update, "用法：/aitest [primary|backup]")
        return
    provider = args[0].lower() if args else "primary"
    msg = await _reply(update, "⏳ 测试中…")
    ok, detail = await ai.test_connection(provider)
    if msg:
        await msg.edit_text(("✅ " if ok else "❌ ") + detail)


async def cmd_analyze(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _authorized(update):
        return
    if not context.args:
        await _reply(update, "用法：<code>/analyze &lt;标题或描述&gt;</code>", parse_mode=ParseMode.HTML)
        return
    if not ai.is_enabled():
        await _reply(update, "AI 未启用")
        return
    text = " ".join(context.args)
    msg = await _reply(update, "⏳ AI 分析中…")
    try:
        result = await ai.analyze({"title": text, "summary": "", "category": "", "source_name": ""})
        await msg.edit_text(result[:4000])
    except ai.AIAnalysisError as exc:
        await msg.edit_text(f"❌ AI 分析失败：{exc}")
    except Exception:
        logger.exception("手工 AI 分析内部错误")
        await msg.edit_text("❌ AI 分析失败：分析准备或内部处理失败，请查看服务日志")


async def cmd_testhook(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _authorized(update):
        return
    if not webhook.is_configured():
        await _reply(update, "未配置 webhook")
        return
    result = await webhook.send_all("🔔 RSShub webhook 测试")
    lines = ["<b>Webhook 测试</b>\n"]
    for name, ok in result.items():
        lines.append(f"{'✅' if ok else '❌'} {_esc(name)}")
    await _reply(update, "\n".join(lines), parse_mode=ParseMode.HTML)


# -- Poll job --

async def _send_source_alert(context, src, count):
    name = str(src.get("name") or src.get("key") or "")
    url = health.describe(src['key'])
    nl = chr(10)
    tg = "⚠️ <b>" + _esc(name) + " 连续拉取失败 " + str(count) + " 次</b>" + nl + nl + "数据源：" + url
    pl = "⚠️ " + name + " 连续拉取失败 " + str(count) + " 次" + nl + nl + "数据源：" + url
    ok = False
    if _telegram_enabled():
        ok = await _send_with_retry(context.bot, config.ALLOWED_USER_ID, tg, parse_mode=ParseMode.HTML, disable_web_page_preview=True)
        logger.info("拉取失败告警 %s：TG %s", name, "已发送" if ok else "发送失败")
    try:
        hook_ok = await _forward_to_webhooks(pl)
        if webhook.is_configured():
            logger.info("拉取失败告警 %s：webhook %s", name, "已转发" if hook_ok else "转发失败")
    except Exception as exc:
        logger.error("拉取失败告警 %s：webhook 失败 %s", name, exc)


async def _send_source_recovery(context, src, count):
    name = str(src.get("name") or src.get("key") or "")
    nl = chr(10)
    tg = "✅ <b>" + _esc(name) + " 拉取已恢复</b>" + nl + nl + "此前连续失败 " + str(count) + " 次。"
    pl = "✅ " + name + " 拉取已恢复" + nl + nl + "此前连续失败 " + str(count) + " 次。"
    ok = False
    if _telegram_enabled():
        ok = await _send_with_retry(context.bot, config.ALLOWED_USER_ID, tg, parse_mode=ParseMode.HTML, disable_web_page_preview=True)
        logger.info("恢复通知 %s：TG %s", name, "已发送" if ok else "发送失败")
    try:
        await _forward_to_webhooks(pl)
    except Exception as exc:
        logger.error("恢复通知 %s：webhook 失败 %s", name, exc)


def _run_maintenance() -> None:
    """每轮都跑一次的清理/归档；归档内部还会按小时节流。"""
    storage.cleanup_old_seen(keep_days=config.SEEN_KEEP_DAYS)
    storage.cleanup_old_notifications(keep_days=30)
    if config.ARCHIVE_ENABLED:
        stats = storage.archive_and_prune()
        if stats.get("archived") or stats.get("purged"):
            logger.info(
                "归档: %d 条 → %s；清理过期文件 %s",
                stats.get("archived", 0),
                stats.get("months") or "-",
                stats.get("purged") or "-",
            )
    else:
        storage.cleanup_old_feed_items(keep_days=config.FEED_HOT_KEEP_DAYS)


async def poll_rss(context: ContextTypes.DEFAULT_TYPE) -> None:
    """轮询入口：互斥保护，避免上一轮未结束时并发跑第二轮造成重复推送。"""
    global _poll_busy
    if _poll_busy:
        logger.warning("上一轮轮询仍在进行，本轮跳过")
        return
    _poll_busy = True
    try:
        await _poll_once(context, background_delivery=True)
        health.heartbeat()
    finally:
        _poll_busy = False
        try:
            _run_maintenance()
        except Exception as exc:
            logger.error("维护任务失败: %s", exc)
        try:
            await _resume_deliveries(context)
        except Exception as exc:
            logger.error("补发任务失败: %s", exc)


async def _fetch_source_entries(src: dict, keywords: list) -> list[dict]:
    key = src["key"]
    cats = {
        monitor.canonical_category(kw["category"])
        for kw in keywords if not kw["source"] or kw["source"] == key
    }
    locked = monitor.locked_category(src)
    if locked:
        cats = {locked}
    need_global = not src.get("category_param") or (
        not src.get("default_category") and (not cats or None in cats)
    )
    if need_global:
        return await monitor.fetch_source(src)
    slugs = {monitor.source_slug(key, cat, src) for cat in cats}
    if not slugs or None in slugs:
        raise ValueError('category_slugs 映射不完整')
    batches = await asyncio.gather(*(monitor.fetch_source(src, slug) for slug in sorted(slugs)))
    return [entry for batch in batches for entry in batch]


def _start_delivery_worker(context) -> None:
    global _delivery_task
    if _delivery_pending and (_delivery_task is None or _delivery_task.done()):
        _delivery_task = context.application.create_task(_drain_deliveries(context))


async def _drain_deliveries(context) -> None:
    while _delivery_pending:
        if storage.get_setting("paused") == "true":
            return
        items = list(_delivery_pending.values())
        _delivery_pending.clear()
        _delivery_active.update(item[0] for item in items)
        try:
            seen = [item for item in items if storage.is_seen(item[0])]
            items = [item for item in items if not storage.is_seen(item[0])]
            for item in seen:
                await _complete_seen_delivery(context, item[0], item[1], item[2])
            if items:
                await _deliver_posts(context, items)
            retry = [item for item in items if not storage.is_seen(item[0])
                     and not storage.get_push_message("overflow:" + item[0])]
            for item in retry:
                _delivery_pending.setdefault(item[0], item)
            if retry:
                return
        except (Exception, asyncio.CancelledError) as exc:
            # Retain undispatched entries even if they leave the next feed window.
            for item in items:
                if not storage.is_seen(item[0]) and not storage.get_push_message("overflow:" + item[0]):
                    _delivery_pending.setdefault(item[0], item)
            if isinstance(exc, asyncio.CancelledError):
                raise
            logger.exception("推送任务异常，保留未发送帖子等待下一轮")
            return
        finally:
            _delivery_active.clear()


async def _resume_deliveries(context) -> None:
    """补发：先按端点补齐半途失败的消息，再处理还没发完的帖子。"""
    global _resume_busy
    if storage.get_setting("paused") == "true":
        return
    if _poll_busy or _resume_busy or _delivery_pending or _delivery_active:
        return
    _resume_busy = True
    try:
        await _resume_pass(context)
    finally:
        _resume_busy = False


async def _resume_pass(context) -> None:
    max_attempts = max(8, int(config.PUSH_MAX_RETRIES) * 3)
    pending_keywords = {}
    try:
        pending_keywords = {item["post_key"]: item.get("keywords") or [] for item in storage.pending_deliveries()}
    except Exception as exc:
        logger.warning("读取待发送队列失败: %s", exc)
    for msg in storage.pending_push_messages(time.time()):
        key = msg["message_key"]
        if key.startswith(("post:", "ai:", "overflow:")):
            delivery_key = key.split(":", 1)[1]
            if delivery_key in pending_keywords and not _active_keywords_or_all(pending_keywords[delivery_key]):
                logger.info("命中关键词已删除，取消补发消息: %s", delivery_key)
                storage.delete_push_message(key)
                storage.remove_delivery(delivery_key)
                storage.mark_seen(delivery_key)
                continue
        if msg["attempts"] >= max_attempts:
            if key.startswith("ai:"):
                storage.remove_delivery(key[3:])
                logger.error("AI 补发超过上限 %d 次，放弃: %s", max_attempts, key[3:])
            else:
                post_key = key.split(":", 1)[1] if key.startswith(("post:", "overflow:")) else key
                storage.mark_seen(post_key)
                storage.remove_delivery(post_key)
                logger.error("推送补发超过上限 %d 次，放弃: %s", max_attempts, post_key)
            storage.delete_push_message(key)
            continue
        for target in [t for t in msg["targets"] if t not in msg["done"]]:
            try:
                ok = await _attempt(context, target, msg["html_text"], msg["plain_text"])
            except Exception as exc:
                logger.error("补发目标 %s 异常: %s", target, exc)
                ok = False
            if not ok:
                continue
            storage.mark_push_target(key, target)
        fresh = storage.get_push_message(key)
        if fresh and all(t in fresh["done"] for t in fresh["targets"]):
            if key.startswith("ai:"):
                storage.mark_notifications_ai(key[3:])
                storage.remove_delivery(key[3:])
                storage.delete_push_message(key)
                logger.info("AI 补发成功: %s", key[3:])
            elif key.startswith("overflow:"):
                # 溢出汇总按帖子冻结，成功后只清理该帖该段，不触碰其它段。
                post_key = key.split(":", 1)[1]
                storage.mark_seen(post_key)
                storage.remove_delivery(post_key)
                storage.delete_push_message(key)
            # post: 消息已全部送达时保留记录，交给投递 worker 做收尾
            # （标记已见 / 继续 AI 阶段）；这里删记录会让队列把整帖重发一遍
        else:
            storage.defer_push_message(key, time.time() + _notice_delay(msg["attempts"] + 1))
            logger.warning("补发仍未全部送达: %s", key)

    if _delivery_pending:
        return
    remaining = storage.pending_deliveries()
    if not remaining:
        return
    queued = []
    for item in remaining:
        post_key = item["post_key"]
        summary = storage.get_push_message('overflow:' + post_key)
        if summary:
            if set(summary['targets']) <= set(summary['done']):
                storage.mark_seen(post_key)
                storage.remove_delivery(post_key)
                storage.delete_push_message(summary['message_key'])
            continue
        if (storage.is_seen(post_key)
                and storage.get_push_message("ai:" + post_key)
                and not storage.notifications_ai_done(post_key)):
            # AI 正文已冻结，由上面的端点补发流程接管，避免每轮重复分析或空转
            continue
        queued.append(item)
    if not queued:
        return
    for item in queued:
        _delivery_pending[item["post_key"]] = (item["post_key"], item["post"], item["keywords"])
    logger.info("从持久队列补投/收尾 %d 条", len(queued))
    _start_delivery_worker(context)


async def _poll_once(context: ContextTypes.DEFAULT_TYPE, *, background_delivery: bool = False) -> None:
    """轮询所有源，匹配关键词，AI 分析后推送。"""
    if storage.get_setting("paused") == "true":
        return
    if background_delivery:
        _start_delivery_worker(context)
    keywords = [kw for kw in storage.list_keywords() if kw["enabled"]]
    enabled_sources = [s for s in config.SOURCES if s.get("enabled")]
    # 无关键词时仍需拉取一次以建立基线，否则用户首次添加关键词会把历史帖子全部推送
    idle = not keywords and storage.get_setting("initialized") == "true"
    if background_delivery:
        live_keys = {src["key"] for src in enabled_sources} if not idle else set()
        retired = []
        for key, task in list(_source_fetch_tasks.items()):
            if key not in live_keys:
                task.cancel()
                retired.append(task)
                del _source_fetch_tasks[key]
        if retired:
            await asyncio.gather(*retired, return_exceptions=True)
    if not enabled_sources or idle:
        return

    entries: dict[str, dict] = {}
    if background_delivery:
        for src in enabled_sources:
            key = src["key"]
            if key not in _source_fetch_tasks:
                _source_fetch_tasks[key] = asyncio.create_task(_fetch_source_entries(src, keywords))
        # Fast sources may finish now; slow requests are collected by the next tick.
        await asyncio.wait(list(_source_fetch_tasks.values()), timeout=0.05)
        results = []
        for src in enabled_sources:
            key = src["key"]
            task = _source_fetch_tasks[key]
            if task.done():
                del _source_fetch_tasks[key]
                try:
                    results.append((src, task.result()))
                except Exception as exc:
                    results.append((src, exc))
    else:
        fetched_results = await asyncio.gather(
            *(_fetch_source_entries(src, keywords) for src in enabled_sources),
            return_exceptions=True,
        )
        results = list(zip(enabled_sources, fetched_results))
    for src, result in results:
        key = src["key"]
        try:
            if isinstance(result, BaseException):
                raise result
            fetched = result
            if fetched:
                storage.upsert_feed_items([
                    {
                        "post_key": f"{key}:{e['post_id']}",
                        "source": key,
                        "title": e.get("title") or "",
                        "link": e.get("link") or "",
                        "summary": e.get("summary") or "",
                        "published": e.get("published") or "",
                    }
                    for e in fetched
                ])

            # 每个源独立基线：首次接入时把当前条目全标已见，不补推历史。
            # 全局 initialized 只管首次建库；后加的源靠这个自保。
            if storage.get_setting("baseline:" + key) != "true":
                if fetched:
                    storage.mark_many_seen([f"{key}:{e['post_id']}" for e in fetched])
                    storage.set_setting("baseline:" + key, "true")
                    storage.set_setting("initialized", "true")
                    logger.info("[%s] 首次接入 — 建立基线 %d 条", key, len(fetched))
                # 基线轮的条目一律不推送
            else:
                for e in fetched:
                    entries[f"{key}:{e['post_id']}"] = e
            health.record(key, count=len(fetched))
            if key in _alerted_sources:
                prev_count = _alerted_sources.pop(key)
                context.application.create_task(_send_source_recovery(context, src, prev_count))
            _rss_fail_count[key] = 0
        except Exception as exc:
            health.record(key, error=exc)
            logger.error("[%s] 拉取失败 %s", key, health.describe(key))
            _rss_fail_count[key] = _rss_fail_count.get(key, 0) + 1
            fc = _rss_fail_count[key]
            if fc >= config.RSS_FAIL_ALERT_THRESHOLD and key not in _alerted_sources:
                _alerted_sources[key] = fc
                context.application.create_task(_send_source_alert(context, src, fc))

    if not entries:
        if background_delivery:
            _start_delivery_worker(context)
        return

    if storage.get_setting("initialized") != "true":
        logger.info("首次轮询 — 建立基线 %d 条", len(entries))
        storage.mark_many_seen(list(entries.keys()))
        storage.set_setting("initialized", "true")
        return

    # 每个源允许的版块集合（来自 default_category）；源可能忽略 category 参数，必须在此再拦一道
    source_categories: dict[str, set] = {}
    # 专用分区源（feed 本身就是某个分区，如 SB 的 /go/trade、V2EX 的节点源）：
    # 这类源的条目通常不带版块标签，靠 feed 自身范围限定。
    source_section_feed: dict[str, bool] = {}
    for src in enabled_sources:
        dc = src.get("default_category")
        if dc:
            source_categories[src["key"]] = {monitor.canonical_category(dc)}
        source_section_feed[src["key"]] = not bool(src.get("category_param"))

    blacklist = [b for b in storage.list_blacklist() if b["enabled"]]
    matched_posts: list = []
    new_count = 0
    queued = {item["post_key"] for item in storage.pending_deliveries()}
    for post_key, post in sorted(entries.items()):
        if post_key in queued:
            # 上一轮没发全，交给补发任务，避免重复入队
            continue
        if storage.is_seen(post_key) or (background_delivery and (post_key in _delivery_pending or post_key in _delivery_active)):
            continue
        new_count += 1
        blocked_by = monitor.is_blacklisted(post, blacklist)
        if blocked_by:
            storage.mark_seen(post_key)
            logger.info("黑名单跳过 [%s]: %s", blocked_by, post["title"][:40])
            continue
        clean_title = monitor.strip_links(post.get('title') or '')
        if monitor.is_buy_inquiry(clean_title):
            storage.mark_seen(post_key)
            logger.info("求购问句跳过: %s", clean_title[:40])
            continue
        haystack = clean_title + ' ' + monitor.strip_links(post.get('summary') or '')
        matched = []
        gate_candidates = []
        for kw in keywords:
            if kw["source"] and kw["source"] != post["source"]:
                continue
            allowed = source_categories.get(post["source"])
            if kw["category"]:
                kw_cat = monitor.canonical_category(kw["category"])
                post_cat = monitor.canonical_category(post["category"])
                if kw_cat != post_cat:
                    continue
            if monitor.exclude_trade_report(allowed, post.get("category"), clean_title):
                continue
            if not monitor.section_allows(
                post.get("category"), allowed, clean_title,
                source_section_feed.get(post["source"], False),
            ):
                if monitor.matches(haystack, kw["keyword"], kw["match_mode"]):
                    gate_candidates.append(kw)
                continue
            if monitor.matches(haystack, kw["keyword"], kw["match_mode"]):
                matched.append(kw["keyword"])
        if not matched and gate_candidates and config.AI_TRADE_GATE_ENABLED and ai.is_enabled():
            classification = await ai.classify_trade_post(post)
            label = classification.get("label")
            confidence = float(classification.get("confidence") or 0)
            if label == "trade" and confidence >= config.AI_TRADE_GATE_CONFIDENCE:
                matched = [kw["keyword"] for kw in gate_candidates]
                logger.info("AI 交易门禁放行 %.2f: %s", confidence, clean_title[:60])
            else:
                logger.info("AI 交易门禁拦截 %s %.2f: %s", label, confidence, clean_title[:60])
        if matched:
            matched_posts.append((post_key, post, matched))
        else:
            # 未命中的立即标已见，避免下轮重复扫描
            storage.mark_seen(post_key)

    if new_count:
        logger.debug("轮询 — %d 条新帖，%d 条命中", new_count, len(matched_posts))
    if not matched_posts:
        return
    logger.info("轮询 — 推送 %d 条", len(matched_posts))

    if background_delivery:
        combine = _combine_enabled()
        for item in matched_posts:
            item[1]['_combine'] = combine
            # 先落库再发：崩在发送中途也能在重启后补
            storage.enqueue_delivery(item[0], item[1], item[2])
            _delivery_pending[item[0]] = item
        _start_delivery_worker(context)
    else:
        await _deliver_posts(context, matched_posts)


async def _finish_pending_ai(context, post_key: str, post: dict, kws: list[str]) -> None:
    """原帖已送达后完成该帖 AI 阶段（正常流程与重启补完共用）。"""
    if not _active_keywords_or_all(kws):
        logger.info("命中关键词已删除，跳过 AI 分析推送: %s", post["title"][:40])
        storage.remove_delivery(post_key)
        return
    try:
        post, ai_text = await _analyze_post(post)
    except Exception as exc:
        # 原帖已推送；失败原因单独推送，不记录为分析成功。
        reason = str(exc) if isinstance(exc, ai.AIAnalysisError) else "分析准备或内部处理失败，请查看服务日志"
        logger.error("AI 分析失败（原帖已推送）: %s", reason)
        await _deliver_ai_notification(
            context, post, f"❌ AI 分析失败：{reason}", post_key=post_key)
        storage.remove_delivery(post_key)
        return
    if not ai_text:
        logger.warning("[AI] 未生成分析，仅保留原帖推送: %s", post["title"][:40])
        storage.remove_delivery(post_key)
        return
    ai_complete, ai_remaining = await _deliver_ai_notification(
        context, post, ai_text, post_key=post_key)
    if ai_complete:
        storage.mark_notifications_ai(post_key)
        storage.remove_delivery(post_key)
    else:
        # AI 正文已冻结在库里，交给补发任务，不会因为帖子离开 window 而丢
        ai_msg = storage.get_push_message("ai:" + post_key) or {}
        storage.defer_push_message(
            "ai:" + post_key,
            time.time() + _notice_delay(int(ai_msg.get("attempts", 0)) + 1))
        logger.warning("AI 分析生成但分开推送失败，已入队补发: %s（未送达 %s）",
                       post["title"][:40], ",".join(ai_remaining))


async def _complete_seen_delivery(context, post_key: str, post: dict, kws: list[str]) -> None:
    """队列中已标记已见的帖子：原帖不重发，只补 AI 收尾或清理遗留记录。"""
    if not _active_keywords_or_all(kws):
        logger.info("命中关键词已删除，清理已送达遗留队列: %s", post["title"][:40])
        storage.remove_delivery(post_key)
        storage.delete_push_message(_post_message_key(post_key, post))
        storage.delete_push_message("ai:" + post_key)
        return
    if storage.notifications_ai_done(post_key):
        storage.remove_delivery(post_key)
        return
    if storage.get_push_message("ai:" + post_key):
        # AI 正文已生成，等待补发任务按端重试；这里不重复分析
        return
    if ai.is_enabled() and not (post['_combine'] if '_combine' in post else _combine_enabled()):
        await _finish_pending_ai(context, post_key, post, kws)
        return
    # 合并推送或关闭 AI 时原帖送达即完成，无需保留队列
    storage.remove_delivery(post_key)


async def _deliver_posts(context, matched_posts: list) -> None:
    active_posts = []
    for post_key, post, kws in matched_posts:
        kept = _active_keywords_or_all(kws)
        if not kept:
            logger.info("命中关键词已删除，取消推送: %s", post["title"][:40])
            storage.mark_seen(post_key)
            storage.remove_delivery(post_key)
            storage.delete_push_message(_post_message_key(post_key, post))
            storage.delete_push_message("ai:" + post_key)
            continue
        active_posts.append((post_key, post, kept))
    matched_posts = active_posts
    if not matched_posts:
        return
    cap = config.MAX_NOTIFICATIONS_PER_POLL
    to_send = matched_posts[:cap]
    overflow = matched_posts[cap:]

    sent = 0
    default_mode = _combine_enabled()
    split = [row for row in to_send if ai.is_enabled() and not row[1].get('_combine', default_mode)]
    combined = [row for row in to_send if not ai.is_enabled() or row[1].get('_combine', default_mode)]
    if split:
        # 分开推送：先把所有原帖发出去并落库，再逐条补 AI，避免 AI 慢拖住后面的原帖。
        # 原帖先 mark_seen，即使 AI 阶段异常/重启也不会重复推送。
        pending: list[tuple] = []
        for post_key, post, kws in split:
            delivered, remaining = await _deliver_notification(
                context, post, kws, None, post_key=post_key)
            if delivered:
                sent += 1
            else:
                logger.warning("原帖仅部分渠道送达，保留队列等下轮补发: %s（未送达 %s）",
                               post["title"][:40], ",".join(remaining))
            _record_delivery(post_key, post, kws, delivered, False, keep_queued=True)
            pending.append((post_key, post, kws, delivered))
            await asyncio.sleep(0.3)

        for post_key, post, kws, delivered in pending:
            if not delivered:
                # 原帖还没发全：留在队列里等下一轮只补失败渠道，AI 阶段等发全再做
                continue
            await _finish_pending_ai(context, post_key, post, kws)
    if combined:
        for post_key, post, kws in combined:
            if not _active_keywords_or_all(kws):
                logger.info("命中关键词已删除，取消推送: %s", post["title"][:40])
                storage.mark_seen(post_key)
                storage.remove_delivery(post_key)
                continue
            ai_text = None
            ai_succeeded = False
            if ai.is_enabled():
                try:
                    post, ai_text = await _analyze_post(post)
                    ai_succeeded = bool(ai_text)
                except Exception as exc:
                    reason = str(exc) if isinstance(exc, ai.AIAnalysisError) else "分析准备或内部处理失败，请查看服务日志"
                    logger.error("AI 分析失败: %s", reason)
                    ai_text = f"❌ AI 分析失败：{reason}"
            delivered, remaining = await _deliver_notification(
                context, post, kws, ai_text, post_key=post_key)
            if delivered:
                sent += 1
            _record_delivery(post_key, post, kws, delivered, ai_succeeded)
            await asyncio.sleep(0.3)

    if overflow:
        header = ("⚠️ 本轮命中 " + str(len(matched_posts)) + " 条，已推 "
                  + str(sent) + " 条，其余 " + str(len(overflow)) + " 条汇总：")
        # 每帖冻结单行，首发按段合并。重试仅补发对应端点缺少的行。
        groups = []
        rows = []
        used = len(header.encode())
        targets = _active_targets()
        for post_key, post, kws in overflow:
            if not targets:
                _record_delivery(post_key, post, kws, True, False)
                continue
            storage.enqueue_delivery(post_key, post, kws)
            title = ' '.join(kws)[:160] + ' — ' + post['title'][:400]
            line = '• ' + title + ' ' + post['link'][:400]
            size = len(line.encode()) + 1
            if rows and used + size > 3900:
                groups.append(rows)
                rows = []
                used = len(header.encode())
            msg = storage.ensure_push_message('overflow:' + post_key, _esc(line), line, targets)
            rows.append((post_key, post, kws, msg))
            used += size
        if rows:
            groups.append(rows)
        for rows in groups:
            for target in targets:
                due = [msg for *_, msg in rows if target in msg['targets'] and target not in msg['done']]
                if not due:
                    continue
                text = header + chr(10) + chr(10).join(msg['plain_text'] for msg in due)
                if await _attempt(context, target, _esc(text), text):
                    for msg in due:
                        storage.mark_push_target(msg['message_key'], target)
            for post_key, post, kws, msg in rows:
                key = msg['message_key']
                fresh = storage.get_push_message(key)
                if set(fresh['targets']) <= set(fresh['done']):
                    _record_delivery(post_key, post, kws, True, False)
                    storage.delete_push_message(key)
                else:
                    storage.defer_push_message(key, time.time() + _notice_delay(1))

    logger.info("轮询完成 — 推送 %d，汇总 %d", sent, len(overflow))

async def cmd_digest(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _authorized(update):
        return
    args = [a.strip().lower() for a in (context.args or [])]
    if not args:
        st = digest.status()
        await _reply(update, f"日报：{'开启' if st['enabled'] else '关闭'}\n时间：{st['time']}\n窗口：{st['start']:%m-%d %H:%M} ～ {st['end']:%m-%d %H:%M}\n帖子：{st['count']}\n本窗口：{'已推送' if st['done'] else '未推送'}\n用法：/digest now、/digest on、/digest off")
        return
    if args[0] in ('on', 'off') and len(args) == 1:
        digest.set_enabled(args[0] == 'on')
        await _reply(update, f"✅ 每日日报已{'开启' if args[0] == 'on' else '关闭'}")
        return
    if args[0] != 'now':
        await _reply(update, "用法：/digest 查看，/digest now 立即推送，/digest on|off 开关")
        return
    start, end = digest.window()
    key = digest._setting_key(start, end)
    storage.set_setting(key, "0")
    msg = await _reply(update, "⏳ 正在生成日报，按每批 500 帖处理…")
    try:
        result = await digest.build(start, end)
        if not result:
            await _reply(update, "ℹ️ 本窗口日报已经推送过，或正在生成中")
            return
        ok, remaining = await _deliver_message(context, "digest:" + start.isoformat(), result["html"], result["plain"])
        if ok:
            storage.set_setting(key, "1")
            await _reply(update, f"✅ 日报已推送：{result['total']} 帖，{result['batches']} 批")
        else:
            storage.set_setting(key, "0")
            await _reply(update, f"⚠️ 日报已生成但部分目标失败：{', '.join(remaining)}")
    except Exception as exc:
        logger.exception("手动日报失败")
        await _reply(update, f"❌ 日报生成失败：{type(exc).__name__}")
