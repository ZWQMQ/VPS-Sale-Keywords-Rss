"""溢价榜：从最近的推送里挑出「溢价最离谱」的帖子，按天/周定时汇报。

数据来源是 notifications 表（标题里通常写了溢价金额），不调用 AI，成本为零。
"""
from __future__ import annotations

import html
import json
import logging
import re
from datetime import datetime, timedelta, timezone

from telegram.constants import ParseMode

import bot
import config
import storage
import webhook

logger = logging.getLogger(__name__)

_TZ = timezone(timedelta(hours=8))
_SETTING_ENABLED = "rank:enabled"
_SETTING_LAST_DAILY = "rank:last_daily"
_SETTING_LAST_RUN = "rank:last_run"

# 「溢价400」「加价200」「剩余价值+90」「[+200]」都算加价
_PREMIUM_PATTERNS = (
    re.compile(r"溢价\s*[+＋]?\s*(\d{2,6})"),
    re.compile(r"加价\s*[+＋]?\s*(\d{2,6})"),
    re.compile(r"剩余价值\s*[+＋]\s*(\d{2,6})"),
    re.compile(r"[\[【（(]\s*[+＋]\s*(\d{2,6})\s*[\]】）)]"),
    re.compile(r"[\[【（(]\s*(\d{2,6})\s*(?:溢价|加价)\s*[\]】）)]"),
)
# 「剩余价值90元出」：按原价卖，没有溢价，不参与排行
_SELL_AT_REMAIN_RE = re.compile(r"剩余价值\s*(\d{2,6})\s*(?:元|块|r|R|￥)?\s*(?:出|卖|转|收)")
_REMAIN_ONLY_RE = re.compile(r"剩余价值\s*(?:约|大概)?\s*[¥￥]?\s*(\d{2,6})")


def is_enabled() -> bool:
    raw = storage.get_setting(_SETTING_ENABLED)
    if raw is None:
        return config.RANK_ENABLED
    return raw == "true"


def set_enabled(value: bool) -> None:
    storage.set_setting(_SETTING_ENABLED, "true" if value else "false")


def parse_premium(title: str) -> tuple[int | None, int | None]:
    """返回 (溢价金额, 剩余价值)；识别不了给 None。"""
    text = title or ""
    # 显式写「溢价/加价/剩余价值+N」的优先级最高
    for pattern in _PREMIUM_PATTERNS:
        m = pattern.search(text)
        if m:
            premium = int(m.group(1))
            remain = None
            rm = _REMAIN_ONLY_RE.search(text)
            if rm and int(rm.group(1)) != premium:
                remain = int(rm.group(1))
            return premium, remain
    # 「剩余价值90元出」：按原价卖，没有溢价
    m = _SELL_AT_REMAIN_RE.search(text)
    if m:
        return None, int(m.group(1))
    return None, None


def _window_days() -> int:
    if config.RANK_WINDOW_DAYS > 0:
        return config.RANK_WINDOW_DAYS
    return 1 if config.RANK_SCHEDULE == "daily" else 7


def collect(top_n: int | None = None, days: int | None = None) -> list[dict]:
    """按溢价从大到小取前 N 条。"""
    top_n = top_n or config.RANK_TOP_N
    days = days or _window_days()
    since = (datetime.utcnow() - timedelta(days=days)).isoformat()
    rows = storage.notifications_since(since)
    picked: list[dict] = []
    for row in rows:
        sent_at = row.get("sent_at") or ""
        if sent_at < since:
            continue
        premium, remain = parse_premium(row.get("title") or "")
        if not premium or premium < config.RANK_MIN_PREMIUM:
            continue
        ratio = premium / remain if (remain and remain > 0) else None
        picked.append(
            {
                "title": row.get("title") or "",
                "link": row.get("link") or "",
                "source": row.get("source") or "",
                "sent_at": sent_at,
                "premium": premium,
                "remain": remain,
                "ratio": ratio,
            }
        )
    picked.sort(key=lambda x: (-x["premium"], -(x["ratio"] or 0)))
    return picked[:top_n]


def _shorten(text: str, limit: int = 60) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def build_report(top_n: int | None = None, days: int | None = None) -> str:
    days = days or _window_days()
    items = collect(top_n, days)
    label = "本周" if days >= 7 else "今日"
    if not items:
        return f"📊 <b>{label}溢价榜</b>\n\n近 {days} 天没有识别到带溢价的帖子"

    lines = [f"📊 <b>{label}溢价榜</b>（近 {days} 天）", ""]
    medals = ["🥇", "🥈", "🥉"]
    for i, item in enumerate(items, 1):
        prefix = medals[i - 1] if i <= len(medals) else f"{i}."
        head = f"{prefix} <b>¥{item['premium']}</b>"
        if item["ratio"]:
            head += f" · 剩余价值 ¥{item['remain']} → <b>{item['ratio']:.1f}×</b>"
        lines.append(head)
        lines.append(f"    {html.escape(_shorten(item['title']))}")
        if item["link"]:
            lines.append(f"    {html.escape(item['link'])}")
        lines.append("")
    return "\n".join(lines).rstrip()


def build_report_plain(top_n: int | None = None, days: int | None = None) -> str:
    return html.unescape(re.sub(r"</?b>", "", build_report(top_n, days)))


def _due(now: datetime) -> bool:
    """到点了吗：daily 看日期，weekly 再看星期，其余按秒数间隔。"""
    schedule = (config.RANK_SCHEDULE or "weekly").lower()
    if schedule not in ("daily", "weekly"):
        digits = "".join(ch for ch in schedule if ch.isdigit())
        if not digits:
            return False
        last = storage.get_setting(_SETTING_LAST_RUN)
        if not last:
            return True
        try:
            return (datetime.utcnow() - datetime.fromisoformat(last)).total_seconds() >= int(digits)
        except ValueError:
            return True

    today = now.strftime("%Y-%m-%d")
    if storage.get_setting(_SETTING_LAST_DAILY) == today:
        return False
    try:
        hour, minute = (int(x) for x in config.RANK_TIME.split(":", 1))
    except ValueError:
        hour, minute = 9, 0
    if (now.hour, now.minute) < (hour, minute):
        return False
    if schedule == "weekly" and now.isoweekday() != config.RANK_WEEKDAY:
        return False
    return True


def _mark_sent(now: datetime) -> None:
    storage.set_setting(_SETTING_LAST_DAILY, now.strftime("%Y-%m-%d"))
    storage.set_setting(_SETTING_LAST_RUN, datetime.utcnow().isoformat())


async def tick(context) -> None:
    """每 60 秒检查一次，到点就发。"""
    if not is_enabled():
        return
    now = datetime.now(_TZ)
    raw = storage.get_setting("rank:pending")
    pending = json.loads(raw) if raw else None
    if not pending:
        if not _due(now):
            return
        pending = {"at": now.isoformat(), "text": build_report(),
                   "tg_done": False, "hook_done": False}
        storage.set_setting("rank:pending", json.dumps(pending, ensure_ascii=False))

    tg_on = bot._telegram_enabled()
    hook_on = bot._webhook_enabled() and webhook.is_configured()

    def save() -> None:
        storage.set_setting("rank:pending", json.dumps(pending, ensure_ascii=False))

    if tg_on and not pending["tg_done"]:
        try:
            pending["tg_done"] = bool(await bot._send_with_retry(
                context.bot, config.ALLOWED_USER_ID, pending["text"],
                parse_mode=ParseMode.HTML, disable_web_page_preview=True,
            ))
        except Exception as exc:
            logger.error("溢价榜 Telegram 推送失败: %s", exc)
        save()
    if hook_on and not pending["hook_done"]:
        try:
            plain = html.unescape(re.sub(r"</?b>", "", pending["text"]))
            pending["hook_done"] = bool(await bot._forward_to_webhooks(plain))
        except Exception as exc:
            logger.error("溢价榜 webhook 转发失败: %s", exc)
        save()

    # 当前关闭的渠道不发送，也不阻塞已开启渠道的完成。
    if (not tg_on or pending["tg_done"]) and (not hook_on or pending["hook_done"]):
        _mark_sent(datetime.fromisoformat(pending["at"]))
        storage.set_setting("rank:pending", "")
        logger.info("溢价榜当前开启渠道均已完成")
    else:
        logger.warning("溢价榜部分渠道失败，下轮仅重试失败渠道")


def describe() -> str:
    schedule = (config.RANK_SCHEDULE or "weekly").lower()
    if schedule == "daily":
        when = f"每天 {config.RANK_TIME}"
    elif schedule == "weekly":
        names = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
        idx = min(max(config.RANK_WEEKDAY, 1), 7) - 1
        when = f"每{names[idx]} {config.RANK_TIME}"
    else:
        when = f"每 {schedule} 秒"
    state = "开启" if is_enabled() else "关闭"
    return (
        f"<b>溢价榜</b>：{state}\n"
        f"频率：{when}（北京时间）\n"
        f"范围：近 {_window_days()} 天，取前 {config.RANK_TOP_N} 名，溢价低于 ¥{config.RANK_MIN_PREMIUM} 不计入"
    )


async def cmd_rank(update, context) -> None:
    """/rank、/rank on、/rank off、/rank now"""
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return
    args = [a.strip().lower() for a in (context.args or [])]
    action = args[0] if args else ""

    if action in ("on", "开", "开启"):
        set_enabled(True)
        await bot._reply(update, "✅ 溢价榜已开启\n\n" + describe(), parse_mode=ParseMode.HTML)
        return
    if action in ("off", "关", "关闭"):
        set_enabled(False)
        await bot._reply(update, "⏸ 溢价榜已关闭", parse_mode=ParseMode.HTML)
        return
    if action in ("now", "预览", "preview"):
        await bot._reply(
            update,
            build_report(),
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
        )
        return
    await bot._reply(update, describe() + "\n\n用法：<code>/rank on|off|now</code>", parse_mode=ParseMode.HTML)
