"""每日 19:00 帖子摘要，按批次调用 AI 并保证窗口幂等。"""
from __future__ import annotations
import asyncio, json, logging, re, html
from datetime import datetime, timedelta, timezone
import aiohttp
import ai, config, storage

logger = logging.getLogger(__name__)
TZ = timezone(timedelta(hours=8))
_BUSY = False


def _now(): return datetime.now(TZ)

def _parse_hhmm(value):
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", value or "")
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        return 19, 0
    return int(m.group(1)), int(m.group(2))

def window(now=None):
    now = now or _now()
    h, minute = _parse_hhmm(config.DIGEST_TIME)
    end = now.replace(hour=h, minute=minute, second=0, microsecond=0)
    if now < end: end -= timedelta(days=1)
    return end - timedelta(days=1), end

def _setting_key(start, end): return f"digest:done:{start.isoformat()}:{end.isoformat()}"

def enabled(): return storage.get_setting("digest:enabled") != "false" and config.DIGEST_ENABLED

def set_enabled(value): storage.set_setting("digest:enabled", "true" if value else "false")

def status():
    start, end = window()
    return {"enabled": enabled(), "time": config.DIGEST_TIME, "start": start, "end": end,
            "done": storage.get_setting(_setting_key(start, end)) == "1", "count": storage.count_feed_items(start.isoformat(), end.isoformat())}

def _telegram_body(text: str) -> str:
    """将 AI Markdown 转成 Telegram 可接受的简化 HTML。"""
    value = html.escape(str(text or ""), quote=False)
    value = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", value)
    value = re.sub(r"(?m)^#{1,3}\s+", "", value)
    value = re.sub(r"`([^`]+)`", r"<code>\1</code>", value)
    return value


def _trim(text, limit):
    text = str(text or "").replace("\x00", " ").strip()
    return text if len(text) <= limit else text[:limit] + "…"

def _post_line(row):
    title = _trim(row.get("title"), 180)
    summary = _trim(row.get("summary") or row.get("content"), 500)
    return f"[{row.get('source') or row.get('source_name') or ''}] {title}\n{summary}\n{row.get('link') or ''}"

async def _call(prompt, max_tokens=1800):
    if not config.DIGEST_AI_ENABLED or not ai.is_enabled(): return "AI 未启用，已仅推送帖子统计。"
    provider = getattr(ai, "_active_provider", "primary")
    base, key, model, web = ai._provider(provider)
    payload = {"model": model, "messages": [
        {"role":"system", "content":"你是 RSSHUB 每日交易信息汇总助手。只根据输入内容归纳，不要编造。输出中文 Markdown，简洁、可执行，保留原帖链接。"},
        {"role":"user", "content": prompt}], "temperature": 0.2, "max_tokens": max_tokens, "stream": False}
    if web: payload["tools"] = [{"type":"web_search"}]
    headers = {"Authorization": f"Bearer {key}", "Content-Type":"application/json"}
    try:
        timeout = aiohttp.ClientTimeout(total=config.AI_TIMEOUT)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(f"{base}/chat/completions", json=payload, headers=headers) as resp:
                raw = await resp.text()
                if resp.status != 200: raise RuntimeError(f"HTTP {resp.status}")
                data = json.loads(raw)
                return str(data["choices"][0]["message"].get("content") or "").strip()
    except Exception as exc:
        logger.warning("日报 AI 调用失败: %s", exc)
        return "AI 汇总失败，本批只保留帖子标题与链接。"

async def build(start, end):
    global _BUSY
    if _BUSY: return None
    key = _setting_key(start, end)
    if storage.get_setting(key) == "1": return None
    _BUSY = True
    try:
        rows = storage.query_feed_items(start.isoformat(), end.isoformat(), limit=config.DIGEST_MAX_POSTS)
        total = len(rows)
        if not rows:
            empty = "过去 24 小时没有新帖子。"
            header = f"📊 <b>RSSHUB 每日摘要</b>\n窗口：{start:%Y-%m-%d %H:%M} ～ {end:%Y-%m-%d %H:%M}\n帖子：0"
            return {"start": start, "end": end, "total": 0, "batches": 0, "text": empty,
                    "html": header + "\n\n" + empty,
                    "plain": f"RSSHUB 每日摘要\n窗口：{start:%Y-%m-%d %H:%M} ～ {end:%Y-%m-%d %H:%M}\n帖子：0\n\n" + empty}
        batch_size = config.DIGEST_BATCH_SIZE
        notes = []
        for index in range(0, total, batch_size):
            batch = rows[index:index + batch_size]
            text = "\n\n".join(_post_line(row) for row in batch)
            text = _trim(text, config.DIGEST_MAX_INPUT_CHARS)
            prompt = (f"时间窗口：{start.isoformat()} 至 {end.isoformat()}\n"
                      f"这是第 {index // batch_size + 1} 批，共 {total} 帖，本批 {len(batch)} 帖。\n"
                      "请提取值得关注的交易、价格、服务器配置和风险点。相似帖子合并，最多列出 12 项，每项保留链接。\n\n" + text)
            notes.append(await _call(prompt, 1800))
        final_prompt = (f"时间窗口：{start.isoformat()} 至 {end.isoformat()}\n总帖子数：{total}\n"
                        "下面是分批摘要。请合并重复内容，输出最终日报，包含：整体概况、值得关注的交易/价格、风险或待核实事项。最多 20 条，保留链接，禁止编造。\n\n"
                        + "\n\n--- 分批摘要 ---\n".join(notes))
        final = await _call(final_prompt, 2600)
        header = f"📊 <b>RSSHUB 每日摘要</b>\n窗口：{start:%Y-%m-%d %H:%M} ～ {end:%Y-%m-%d %H:%M}\n帖子：{total}｜批次：{len(notes)}"
        plain = f"RSSHUB 每日摘要\n窗口：{start:%Y-%m-%d %H:%M} ～ {end:%Y-%m-%d %H:%M}\n帖子：{total}｜批次：{len(notes)}\n\n{final}"
        telegram_text = _telegram_body(final)
        # Telegram 单条消息上限约 4096 字符，给 HTML 标记和窗口标题留出余量。
        if len(telegram_text) > 2400:
            telegram_text = telegram_text[:2390].rstrip() + "…"
        return {"start":start, "end":end, "total":total, "batches":len(notes), "html":header + "\n\n" + telegram_text, "plain":plain, "text":final}
    finally:
        _BUSY = False

async def tick(context):
    if not enabled():
        return
    start, end = window()
    key = _setting_key(start, end)
    if storage.get_setting(key) == "1":
        return
    # 只在日报时刻之后触发，避免服务刚重启时提前发送未完整窗口。
    if _now() < end:
        return
    result = await build(start, end)
    if not result:
        return
    # 由 bot 统一负责 Telegram/Webhook 目标、重试、分片和落库。
    import bot
    ok, remaining = await bot._deliver_message(context, "digest:" + start.isoformat(), result["html"], result["plain"])
    if ok:
        storage.set_setting(key, "1")
        logger.info("日报推送成功：%d 帖，%d 批", result["total"], result["batches"])
    else:
        logger.warning("日报推送部分失败：%s", remaining)
