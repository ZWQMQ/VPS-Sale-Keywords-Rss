"""
Webhook fan-out: mirror the notifications Telegram receives to extra webhooks.

Supported payload styles
------------------------
  wecom   (企业微信 群机器人):
      {"msgtype": "markdown_v2", "markdown_v2": {"content": "..."}}
  generic (默认，大多数自建 webhook / n8n / Slack 兼容端点):
      {"text": "..."}

Design goals
------------
  * 纯增量：现有 Telegram 推送逻辑完全不变，webhook 只是"再多发一份"。
  * 绝不反噬：任何 webhook 失败都只记日志并吞掉，不会中断 Telegram 推送，
    也不会让轮询任务崩溃。
  * 并发发送：所有 webhook 同时请求，单个慢/坏端点不会拖累其它端点。
"""
from __future__ import annotations

import asyncio
import logging
import json
from typing import Any, Optional

import aiohttp

import config

logger = logging.getLogger(__name__)

# 企业微信 markdown_v2 消息体上限 4096 字节，留出安全余量
_WECOM_MAX_BYTES = 4000

# 单次请求超时（秒）与重试次数
_TIMEOUT = aiohttp.ClientTimeout(total=15)
_MAX_RETRIES = 2


# ── Payload helpers ────────────────────────────────────────────────────────────

def _truncate_bytes(text: str, limit: int) -> str:
    """Truncate text so its UTF-8 encoding fits within `limit` bytes."""
    raw = text.encode("utf-8")
    if len(raw) <= limit:
        return text
    return raw[: limit - 3].decode("utf-8", errors="ignore") + "..."


def build_payload(webhook: dict, text: str) -> dict:
    """Build the JSON body for a webhook according to its type."""
    if webhook.get("type") == "wecom":
        return {
            "msgtype": "markdown_v2",
            "markdown_v2": {"content": _truncate_bytes(text, _WECOM_MAX_BYTES)},
        }
    return {"text": text}


# ── Introspection ──────────────────────────────────────────────────────────────

def is_configured() -> bool:
    """True when at least one webhook is configured."""
    return bool(getattr(config, "WEBHOOKS", []))


def describe() -> str:
    """Human-readable summary for /status, e.g. '企业微信 x1, 通用 x1'."""
    hooks = getattr(config, "WEBHOOKS", [])
    if not hooks:
        return "未配置"
    counts: dict[str, int] = {}
    for h in hooks:
        label = "企业微信" if h.get("type") == "wecom" else "通用"
        counts[label] = counts.get(label, 0) + 1
    return "，".join(f"{k} x{v}" for k, v in counts.items())


# ── Delivery ───────────────────────────────────────────────────────────────────

async def _post_one(
    session: aiohttp.ClientSession,
    webhook: dict,
    text: str,
) -> bool:
    """POST to a single webhook with retry. Never raises."""
    name = webhook.get("name") or "webhook"
    url = webhook["url"]
    payload = build_payload(webhook, text)

    for attempt in range(_MAX_RETRIES):
        try:
            async with session.post(url, json=payload) as resp:
                if 200 <= resp.status < 300:
                    if webhook.get("type") != "wecom":
                        return True
                    try:
                        result = json.loads(await resp.text())
                        code = result.get("errcode") if isinstance(result, dict) else None
                        if type(code) is int and code == 0:
                            return True
                        logger.warning("Webhook [%s] 返回业务错误 errcode=%s", name, code if type(code) is int else "无效")
                    except (ValueError, TypeError):
                        logger.warning("Webhook [%s] 返回无效 JSON", name)
                else:
                    logger.warning("Webhook [%s] HTTP %s", name, resp.status)
        except Exception as exc:  # network error, timeout, bad URL …
            logger.warning(
                "Webhook [%s] 第 %d 次发送失败: %s", name, attempt + 1, exc
            )
        if attempt < _MAX_RETRIES - 1:
            await asyncio.sleep(1.5 * (attempt + 1))
    logger.error("Webhook [%s] 发送失败（已重试 %d 次）", name, _MAX_RETRIES)
    return False


async def send_all(text: str, *, hooks: Optional[list[dict]] = None) -> dict[str, bool]:
    """
    Fan the given notification text out to every configured webhook,
    concurrently (WeCom receives Markdown V2, generic hooks receive plain text).

    Returns {webhook_name: success}. Never raises — a total failure to even
    start the session is logged and reported as all-False.
    """
    hooks = config._unique_webhook_names(getattr(config, "WEBHOOKS", []) if hooks is None else hooks)
    if not hooks:
        return {}

    results: dict[str, bool] = {}
    try:
        async with aiohttp.ClientSession(timeout=_TIMEOUT) as session:
            tasks = [_post_one(session, h, text) for h in hooks]
            outcomes = await asyncio.gather(*tasks, return_exceptions=True)
        for h, outcome in zip(hooks, outcomes):
            name = h.get("name") or "webhook"
            if isinstance(outcome, BaseException):
                logger.error("Webhook [%s] 异常: %s", name, outcome)
                results[name] = False
            else:
                results[name] = bool(outcome)
    except Exception as exc:  # pragma: no cover - defensive
        logger.error("Webhook 转发整体失败: %s", exc)
        for h in hooks:
            results.setdefault(h.get("name") or "webhook", False)

    ok = sum(1 for v in results.values() if v)
    logger.info("Webhook 转发完成 — %d/%d 成功", ok, len(results))
    return results


# ── CLI self-test: python webhook.py "some text" ───────────────────────────────

if __name__ == "__main__":  # pragma: no cover
    import sys

    logging.basicConfig(level=logging.INFO, format="%(levelname)-8s %(message)s")
    if not is_configured():
        print("未配置任何 webhook（检查 .env 中的 WEBHOOK_URLS / WECOM_WEBHOOK_URL）")
        raise SystemExit(1)

    msg = sys.argv[1] if len(sys.argv) > 1 else "🔔 NodeSeek Bot webhook 测试消息"
    print(f"已配置 {len(config.WEBHOOKS)} 个 webhook：{describe()}")
    res = asyncio.run(send_all(msg))
    for name, ok in res.items():
        print(("  ✅ " if ok else "  ❌ ") + name)
    raise SystemExit(0 if all(res.values()) else 2)
