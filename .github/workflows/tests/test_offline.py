"""ネットワーク不要の動作テスト: python tests/test_offline.py

偽の一覧ページ/フィード/記事ページを返すように HTTP をモックし、
初回ベースライン → 新着1件 → 新着なし → 1サイト障害 の流れを検証する。
"""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import crawler  # noqa: E402
import main  # noqa: E402
import notify  # noqa: E402

EA = "https://www.ea.com/ja/games/apex-legends/apex-legends/news"
NEWS = "https://apexlegends-news.com"
LEAK = "https://apexlegends-leaksnews.com"

ea_slugs = ["winter-express-event", "godzilla-event", "cipher-patch-notes", "31-0-designers-notes"]
news_slugs = ["xmas_spa1209", "red-bull-legends-inn-2026", "vsai_return"]
leak_slugs = ["apex-20261202-184034", "apex-20261129-190659", "s29patch"]
broken = {"leak": False}


def ea_list():
    links = "".join(f'<a href="/ja/games/apex-legends/apex-legends/news/{s}">記事 {s}</a>' for s in ea_slugs)
    return f'<html><body><nav><a href="/ja/games/apex-legends/apex-legends/news/nav-junk">x</a></nav>{links}<a href="{EA}?page=2">2</a></body></html>'


def feed(base, slugs):
    items = "".join(f"<item><title>タイトル {s}</title><link>{base}/{s}/</link><pubDate>Fri, 04 Dec 2026 01:00:00 +0000</pubDate></item>" for s in slugs)
    return f'<?xml version="1.0"?><rss><channel>{items}</channel></rss>'


def article(title, body):
    return (f'<html><head><meta property="og:title" content="{title}">'
            f'<meta property="article:published_time" content="2026-12-04T09:00:00+09:00"></head>'
            f'<body><header>ヘッダ</header><article><div class="entry-content"><p>{body}</p>'
            f'<div class="sns">シェア</div><script>evil()</script></div></article></body></html>')


class Resp:
    def __init__(self, text):
        self.text = text


def fake_get(url, retries=2):
    if url.startswith(EA + "?"):
        return Resp(ea_list())
    if url == NEWS + "/feed/":
        return Resp(feed(NEWS, news_slugs))
    if url == LEAK + "/feed/":
        if broken["leak"]:
            raise RuntimeError("403 Forbidden")
        return Resp(feed(LEAK, leak_slugs))
    if url in (NEWS + "/", LEAK + "/"):
        if broken["leak"] and url.startswith(LEAK):
            raise RuntimeError("403 Forbidden")
        return Resp("<html></html>")
    slug = url.rstrip("/").rsplit("/", 1)[-1]
    body = f"{slug} の本文です。新しいレジェンドの能力が調整されました。イベントは12月9日から開始します。" * 3
    return Resp(article(f"<script>見出し {slug}</script>", body))


def no_browser(url):
    raise RuntimeError("no browser in test")


def run(tmp: Path, sent: list):
    main.STATE, main.DB, main.SITE = tmp / "seen.json", tmp / "articles.json", tmp / "index.html"
    sent.clear()
    rc = main.main()
    return rc


def test():
    crawler.http_get = fake_get
    crawler.render_with_browser = no_browser
    crawler.POLITE_DELAY = 0
    sent: list = []
    notify.send = lambda url, payloads: sent.extend(payloads)
    os.environ.update(DISCORD_WEBHOOK_URL="https://discord.invalid/x", GITHUB_REPOSITORY="me/apex-news")
    os.environ.pop("ANTHROPIC_API_KEY", None)  # 簡易要約の経路で検証

    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)

        # 1) 初回: 各サイト直近2件だけ配信、残りはベースライン
        assert run(tmp, sent) == 0
        state = json.loads((tmp / "seen.json").read_text())
        assert len(state["sites"]) == 3
        assert len(state["sites"]["ea-official"]["urls"]) == 4, state["sites"]["ea-official"]
        embeds = [e for p in sent for e in p["embeds"]]
        assert len(embeds) == 1 + 6, len(embeds)   # ヘッダ + 2件×3サイト
        assert not any("nav-junk" in json.dumps(p) for p in sent), "nav内リンクが混入"
        html = (tmp / "index.html").read_text()
        assert "<script>見出し" not in html and "&lt;script&gt;" in html, "HTMLエスケープ漏れ"
        assert "リーク・未確定" in html and "第1号" in html
        assert "https://me.github.io/apex-news/#a-" in json.dumps(sent, ensure_ascii=False)
        print("1) 初回ベースライン OK: 配信", len(embeds) - 1, "件")

        # 2) 新着1件だけ配信される
        ea_slugs.insert(0, "new-season-30")
        assert run(tmp, sent) == 0
        embeds = [e for p in sent for e in p["embeds"]][1:]
        assert len(embeds) == 1 and "new-season-30" in embeds[0]["url"], embeds
        assert "第2号" in (tmp / "index.html").read_text()
        print("2) 新着1件のみ配信 OK")

        # 3) 新着なし → Discordに送らない
        assert run(tmp, sent) == 0 and sent == []
        print("3) 新着なし → 通知なし OK")

        # 4) 1サイトが403でも他サイトは継続
        broken["leak"] = True
        news_slugs.insert(0, "brand-new")
        assert run(tmp, sent) == 0
        embeds = [e for p in sent for e in p["embeds"]][1:]
        assert len(embeds) == 1 and "brand-new" in embeds[0]["url"]
        print("4) 1サイト障害でも他サイト継続 OK")

    # 5) Discordの上限（1メッセージ10embed・6000字）で分割される
    arts = [{"id": str(i), "url": f"https://x/{i}", "kind": "leak", "title": "あ" * 200,
             "category": ["リーク", "パッチ"], "points": ["い" * 110] * 3, "site_name": "s"} for i in range(25)]
    ed = {"no": 9, "published_at": "2026-12-04T01:00:00+00:00", "headline": "h", "top3": ["a", "b", "c"]}
    payloads = notify.build_payloads(ed, arts, "https://me.github.io/apex-news/")
    for p in payloads:
        assert len(p["embeds"]) <= 10
        total = sum(len(e.get("title", "")) + len(e.get("description", "")) + len(e.get("footer", {}).get("text", "")) for e in p["embeds"])
        assert total <= 6000, total
    assert sum(len(p["embeds"]) for p in payloads) == 26
    print(f"5) Discord分割 OK: {len(payloads)} メッセージ")
    print("ALL TESTS PASSED")


if __name__ == "__main__":
    test()
