"""Discord Webhook へダイジェストを送信する。"""
from __future__ import annotations

import logging
import time

import requests

from render import fmt_jst

log = logging.getLogger("notify")

COLOR = {"official": 0x1F4E8C, "news": 0x3C6E47, "leak": 0xE0A100, "header": 0xC8202A}
KIND_ICON = {"official": "🟦 公式", "news": "🟩 ニュース", "leak": "🟨 リーク(未確定)"}
MAX_EMBEDS = 10
MAX_TOTAL_CHARS = 5800  # Discordの上限6000に余裕を持たせる


def _trim(s: str, n: int) -> str:
    return s if len(s) <= n else s[: n - 1] + "…"


def build_payloads(edition: dict, arts: list[dict], site_url: str) -> list[dict]:
    top3 = "\n".join(f"**{i}.** {t}" for i, t in enumerate(edition["top3"], 1))
    site_line = f"\n\n📰 **新聞で読む → {site_url}**" if site_url else ""
    header = {
        "title": "📰 APEX DAILY NEWS",
        "color": COLOR["header"],
        "description": _trim(
            f"🕒 {fmt_jst(edition['published_at'], True)} 更新（第{edition['no']}号）\n\n"
            f"**【{edition['headline']}】**\n\n"
            f"__**3行でわかる今号**__\n{top3}\n\n新着 **{len(arts)}** 本"
            + site_line,
            4000,
        ),
    }
    if site_url:
        header["url"] = site_url
    embeds = []
    for a in arts:
        cats = " ".join(f"`{c}`" for c in a["category"] if c not in ("公式", "リーク"))
        points = "\n".join(f"• {p}" for p in a["points"])
        links = f"[🔗 元記事]({a['url']})"
        if site_url:
            links += f"　[📰 新聞で読む]({site_url.rstrip('/')}/#a-{a['id']})"
        embeds.append({
            "title": _trim(a["title"], 250),
            "url": a["url"],
            "color": COLOR.get(a["kind"], COLOR["news"]),
            "description": _trim(f"{KIND_ICON.get(a['kind'], '')} {cats}\n{points}\n{links}", 1500),
            "footer": {"text": _trim(a["site_name"], 200)},
        })

    def size(e: dict) -> int:
        return len(e.get("title") or "") + len(e.get("description") or "") + len((e.get("footer") or {}).get("text", ""))

    payloads, current, total = [], [header], size(header)
    for e in embeds:
        if len(current) >= MAX_EMBEDS or total + size(e) > MAX_TOTAL_CHARS:
            payloads.append(current)
            current, total = [], 0
        current.append(e)
        total += size(e)
    payloads.append(current)
    return [{"username": "APEX DAILY NEWS", "embeds": p, "allowed_mentions": {"parse": []}} for p in payloads]


def send(webhook_url: str, payloads: list[dict]) -> None:
    for idx, body in enumerate(payloads, 1):
        for attempt in range(5):
            r = requests.post(webhook_url, json=body, params={"wait": "true"}, timeout=30)
            if r.status_code == 429:
                wait = float(r.json().get("retry_after", 2))
                log.warning("Discord rate limited, wait %.1fs", wait)
                time.sleep(wait + 0.5)
                continue
            if r.status_code >= 500 and attempt < 4:
                time.sleep(3 * (attempt + 1))
                continue
            if r.status_code >= 400:
                raise RuntimeError(f"Discord webhook error {r.status_code}: {r.text[:300]}")
            break
        else:
            raise RuntimeError("Discord webhook: retries exhausted")
        log.info("Discord message %d/%d sent", idx, len(payloads))
        time.sleep(1.0)
