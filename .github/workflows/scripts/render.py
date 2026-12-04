"""蓄積データ(data/articles.json)から新聞風の単一 index.html を生成する。"""
from __future__ import annotations

from datetime import datetime
from html import escape
from zoneinfo import ZoneInfo

JST = ZoneInfo("Asia/Tokyo")
KIND_BADGE = {
    "official": ("公式", "b-official"),
    "news": ("ニュース", "b-news"),
    "leak": ("リーク・未確定", "b-leak"),
}
FILTERS = ["すべて", "公式", "パッチ", "イベント", "リーク", "大会", "コラボ", "ストア"]


def fmt_jst(iso: str, with_wd: bool = False) -> str:
    try:
        d = datetime.fromisoformat(iso).astimezone(JST)
    except (TypeError, ValueError):
        return ""
    wd = "月火水木金土日"[d.weekday()]
    return d.strftime(f"%Y年%-m月%-d日（{wd}）%H:%M") if with_wd else d.strftime("%-m/%-d %H:%M")


def _card(a: dict, size: str = "") -> str:
    label, cls = KIND_BADGE.get(a["kind"], ("ニュース", "b-news"))
    cats = "".join(f'<span class="tag">{escape(c)}</span>' for c in a["category"] if c not in ("公式", "リーク"))
    points = "".join(f"<li>{escape(p)}</li>" for p in a["points"])
    leak_note = '<p class="leak-note">※非公式のリーク情報です。内容は変更・中止される可能性があります。</p>' if a["kind"] == "leak" else ""
    return f"""
<article class="card {size} k-{escape(a['kind'])}" id="a-{escape(a['id'])}" data-cats="{escape(' '.join(a['category']))}">
  <div class="meta"><span class="badge {cls}">{label}</span>{cats}<time>{escape(fmt_jst(a['fetched_at']))}</time></div>
  <h3><a href="{escape(a['url'])}" target="_blank" rel="noopener">{escape(a['title'])}</a></h3>
  <ul class="points">{points}</ul>
  {leak_note}
  <p class="src">出典：<a href="{escape(a['url'])}" target="_blank" rel="noopener">{escape(a['site_name'])}</a></p>
</article>"""


def render_site(db: dict, site_url: str = "") -> str:
    editions = db.get("editions", [])
    articles = db.get("articles", {})
    latest = editions[-1] if editions else None

    if latest:
        latest_ids = [i for i in latest["article_ids"] if i in articles]
        latest_arts = sorted((articles[i] for i in latest_ids), key=lambda a: -a["importance"])
        lead, rest = latest_arts[0], latest_arts[1:]
        top3 = "".join(f"<li>{escape(t)}</li>" for t in latest["top3"])
        front = f"""
<section class="front">
  <h2 class="headline">{escape(latest['headline'])}</h2>
  <div class="summary"><h4>3行でわかる今号</h4><ol>{top3}</ol></div>
  <div class="lead">{_card(lead, 'lead-card')}</div>
  <div class="grid">{''.join(_card(a) for a in rest)}</div>
</section>"""
        issue = f"第{latest['no']}号　{fmt_jst(latest['published_at'], True)} 発行"
    else:
        front = '<section class="front"><p class="empty">まだ記事がありません。次回の配信をお待ちください。</p></section>'
        issue = "創刊準備号"
        latest_ids = []

    # 過去の記事（直近号以外）
    past = [a for a in sorted(articles.values(), key=lambda a: a["fetched_at"], reverse=True)
            if a["id"] not in latest_ids][:80]
    past_html = "".join(
        f'<li class="k-{escape(a["kind"])}" data-cats="{escape(" ".join(a["category"]))}">'
        f'<span class="badge {KIND_BADGE.get(a["kind"], ("", "b-news"))[1]}">{KIND_BADGE.get(a["kind"], ("ニュース",))[0]}</span>'
        f'<time>{escape(fmt_jst(a["fetched_at"]))}</time>'
        f'<a href="{escape(a["url"])}" target="_blank" rel="noopener">{escape(a["title"])}</a></li>'
        for a in past
    )
    chips = "".join(
        f'<button class="chip{" on" if f == "すべて" else ""}" data-f="{f}">{f}</button>' for f in FILTERS
    )
    updated = fmt_jst(datetime.now(JST).isoformat(), True)
    canonical = f'<link rel="canonical" href="{escape(site_url)}">' if site_url else ""

    return f"""<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>APEX DAILY NEWS｜Apex Legends ニュース新聞</title>
<meta name="description" content="Apex Legendsの公式情報・パッチ・イベント・リーク情報を自動でまとめるニュース新聞">
{canonical}
<style>
:root{{--paper:#f5f0e6;--ink:#1b1a17;--sub:#5d574c;--rule:#1b1a17;--red:#c8202a;--blue:#1f4e8c;--amber:#a15c00;--card:#fbf8f1}}
@media (prefers-color-scheme:dark){{:root{{--paper:#17161a;--ink:#ece7dc;--sub:#a59f93;--rule:#ece7dc;--red:#ff5a5f;--blue:#7fb0ff;--amber:#ffb547;--card:#1f1e23}}}}
*{{box-sizing:border-box}}
body{{margin:0;background:var(--paper);color:var(--ink);font-family:"Hiragino Mincho ProN","Yu Mincho","Noto Serif JP",serif;line-height:1.7}}
a{{color:inherit}}
.wrap{{max-width:1120px;margin:0 auto;padding:16px 18px 48px}}
.mast{{text-align:center;border-bottom:4px double var(--rule);padding-bottom:10px}}
.mast .over{{font:600 12px/1.4 system-ui,sans-serif;letter-spacing:.3em;color:var(--red)}}
.mast h1{{margin:4px 0;font-size:clamp(36px,8vw,78px);line-height:1;letter-spacing:.04em;font-family:"Didot","Bodoni 72","Times New Roman",serif;font-weight:900}}
.mast h1 span{{color:var(--red)}}
.issue{{display:flex;justify-content:space-between;flex-wrap:wrap;gap:6px;border-top:1px solid var(--rule);border-bottom:1px solid var(--rule);margin-top:8px;padding:4px 2px;font:13px/1.6 system-ui,sans-serif;color:var(--sub)}}
.legend{{font:12px/1.6 system-ui,sans-serif;color:var(--sub);margin:10px 0 0;text-align:center}}
.chips{{display:flex;gap:6px;flex-wrap:wrap;justify-content:center;margin:14px 0 4px}}
.chip{{font:600 13px system-ui,sans-serif;border:1px solid var(--ink);background:transparent;color:var(--ink);padding:4px 12px;border-radius:999px;cursor:pointer}}
.chip.on{{background:var(--ink);color:var(--paper)}}
.headline{{font-size:clamp(24px,4.6vw,42px);line-height:1.3;margin:18px 0 10px;text-align:center;font-weight:900}}
.summary{{border:2px solid var(--rule);padding:10px 16px;margin:0 auto 18px;max-width:820px;background:var(--card)}}
.summary h4{{margin:0 0 4px;font:700 13px system-ui,sans-serif;color:var(--red);letter-spacing:.15em}}
.summary ol{{margin:0;padding-left:1.4em;font-size:17px;font-weight:600}}
.card{{background:var(--card);border-top:3px solid var(--rule);padding:12px 14px 10px;break-inside:avoid}}
.card.k-leak{{border-top-color:var(--amber);background-image:repeating-linear-gradient(135deg,transparent 0 14px,rgba(161,92,0,.05) 14px 28px)}}
.card.k-official{{border-top-color:var(--blue)}}
.card h3{{margin:6px 0 6px;font-size:19px;line-height:1.45}}
.card h3 a{{text-decoration:none}}.card h3 a:hover{{text-decoration:underline}}
.lead-card h3{{font-size:clamp(22px,3.4vw,30px)}}
.lead-card .points{{font-size:17px}}
.meta{{display:flex;flex-wrap:wrap;gap:6px;align-items:center;font:12px system-ui,sans-serif}}
.meta time{{margin-left:auto;color:var(--sub)}}
.badge{{font:700 11px system-ui,sans-serif;padding:2px 8px;border-radius:3px;color:#fff;white-space:nowrap}}
.b-official{{background:var(--blue)}}.b-news{{background:#3c6e47}}.b-leak{{background:var(--amber)}}
.tag{{font:600 11px system-ui,sans-serif;border:1px solid var(--sub);color:var(--sub);padding:1px 7px;border-radius:3px}}
.points{{margin:0;padding-left:1.2em;font-size:15px}}
.points li{{margin:2px 0}}
.leak-note{{margin:6px 0 0;font:12px system-ui,sans-serif;color:var(--amber)}}
.src{{margin:8px 0 0;font:12px system-ui,sans-serif;color:var(--sub)}}
.lead{{margin-bottom:16px}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:16px}}
.past{{margin-top:36px;border-top:4px double var(--rule);padding-top:8px}}
.past h2{{font-size:20px;margin:6px 0 10px}}
.past ul{{list-style:none;margin:0;padding:0;columns:2 420px;column-gap:28px}}
.past li{{display:flex;gap:8px;align-items:baseline;padding:6px 0;border-bottom:1px dotted var(--sub);break-inside:avoid;font-size:15px}}
.past li time{{font:12px system-ui,sans-serif;color:var(--sub);white-space:nowrap}}
.past li a{{text-decoration:none}}.past li a:hover{{text-decoration:underline}}
.hide{{display:none!important}}
.empty{{text-align:center;color:var(--sub);padding:40px 0}}
footer{{margin-top:36px;font:12px/1.7 system-ui,sans-serif;color:var(--sub);text-align:center;border-top:1px solid var(--rule);padding-top:10px}}
@media (max-width:600px){{.wrap{{padding:10px 12px 40px}}.issue{{justify-content:center;text-align:center}}.card h3{{font-size:17px}}.meta time{{margin-left:0;width:100%}}}}
</style>
</head>
<body>
<div class="wrap">
<header class="mast">
  <div class="over">APEX LEGENDS PLAYERS' NEWSPAPER</div>
  <h1>APEX <span>DAILY</span> NEWS</h1>
  <div class="issue"><span>{escape(issue)}</span><span>最終更新：{escape(updated)}</span></div>
  <p class="legend"><span class="badge b-official">公式</span> EA公式発表　<span class="badge b-news">ニュース</span> まとめ・解説サイト　<span class="badge b-leak">リーク・未確定</span> 非公式情報（変更の可能性あり）</p>
</header>
<nav class="chips" aria-label="カテゴリ絞り込み">{chips}</nav>
{front}
<section class="past"><h2>これまでの記事</h2><ul>{past_html or '<li>まだありません</li>'}</ul></section>
<footer>本紙は各サイトの新着記事をAIで自動要約したものです。正確な内容は必ず元記事でご確認ください。<br>要約の著作権は各記事の権利者に帰属します。Apex Legends は Electronic Arts Inc. の商標です。</footer>
</div>
<script>
document.querySelectorAll('.chip').forEach(function(b){{b.addEventListener('click',function(){{
  document.querySelectorAll('.chip').forEach(function(x){{x.classList.toggle('on',x===b)}});
  var f=b.dataset.f;
  document.querySelectorAll('[data-cats]').forEach(function(el){{
    el.classList.toggle('hide', f!=='すべて' && el.dataset.cats.split(' ').indexOf(f)<0);
  }});
}})}});
</script>
</body>
</html>
"""
