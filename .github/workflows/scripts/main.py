"""APEX DAILY NEWS: 監視 → 差分検知 → 本文取得 → Claude要約 → サイト生成 → Discord通知。

環境変数:
  ANTHROPIC_API_KEY     Claude API キー（未設定なら簡易要約で続行）
  DISCORD_WEBHOOK_URL   Discord Webhook URL（DRY_RUN でなければ必須）
  CLAUDE_MODEL          使用モデル（既定: claude-sonnet-5-5）
  SITE_URL              公開URL（未設定なら GITHUB_REPOSITORY から GitHub Pages のURLを推定）
  DRY_RUN               "true" なら Discord 送信・状態保存をせずログ出力のみ
  INITIAL_LIMIT         サイト初回監視時に配信する件数（targets.json の既定を上書き）
  MAX_TOTAL_PER_RUN     1回の実行で配信する最大件数（既定 12）
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import crawler  # noqa: E402
import notify  # noqa: E402
import render  # noqa: E402
import summarizer  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
TARGETS = ROOT / "targets.json"
STATE = ROOT / "state" / "seen.json"
DB = ROOT / "data" / "articles.json"
SITE = ROOT / "docs" / "index.html"

MAX_SEEN_PER_SITE = 1500
MAX_FETCH_FAILURES = 3   # 本文取得がこの回数失敗したらタイトルのみで配信
KEEP_ARTICLES = 200
KEEP_EDITIONS = 60

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s [%(name)s] %(message)s")
log = logging.getLogger("main")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default
    except json.JSONDecodeError as exc:
        log.error("%s が壊れています（%s）。初期値で続行します", path, exc)
        return default


def save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def site_url() -> str:
    if os.environ.get("SITE_URL"):
        return os.environ["SITE_URL"].rstrip("/") + "/"
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if "/" not in repo:
        return ""
    owner, name = repo.split("/", 1)
    if name.lower() == f"{owner.lower()}.github.io":
        return f"https://{owner.lower()}.github.io/"
    return f"https://{owner.lower()}.github.io/{name}/"


def gh_output(**kv) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            for k, v in kv.items():
                f.write(f"{k}={v}\n")


def gh_summary(lines: list[str]) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")


def main() -> int:
    dry_run = os.environ.get("DRY_RUN", "").lower() in ("1", "true", "yes")
    max_total = int(os.environ.get("MAX_TOTAL_PER_RUN") or 12)
    conf = load_json(TARGETS, None)
    if not conf:
        log.error("targets.json が読めません")
        return 1
    defaults = conf.get("defaults", {})
    initial_limit = int(os.environ.get("INITIAL_LIMIT") or defaults.get("initial_limit", 2))

    state = load_json(STATE, {"version": 1, "sites": {}})
    state.setdefault("sites", {})
    state.setdefault("fetch_failures", {})
    db = load_json(DB, {"edition_counter": 0, "editions": [], "articles": {}})

    to_fetch: list[tuple[crawler.ListedItem, dict]] = []
    report = ["## APEX DAILY NEWS 実行結果", "", "| サイト | 一覧取得 | 新着候補 | 今回配信 |", "|---|---|---|---|"]
    ok_sites = 0
    stamp = now_iso()

    # ---- Stage 1: 一覧取得 + 差分検知（サイトごとに独立、失敗しても継続）
    for t in conf["targets"]:
        if t.get("enabled") is False:
            continue
        try:
            listed = crawler.list_articles(t, defaults)
        except Exception as exc:  # 想定外エラーでも他サイトは継続
            log.exception("[%s] 一覧取得で想定外エラー: %s", t["id"], exc)
            listed = []
        if not listed:
            log.error("[%s] 記事URLを1件も取得できませんでした（構造変更・アクセス制限の可能性）", t["id"])
            print(f"::warning title=一覧取得失敗::{t['name']} から記事URLを取得できませんでした")
            report.append(f"| {t['name']} | ❌ 失敗 | - | - |")
            continue
        ok_sites += 1

        site_state = state["sites"].get(t["id"])
        first_time = site_state is None
        if first_time:
            site_state = {"initialized_at": stamp, "urls": {}}
            state["sites"][t["id"]] = site_state
        seen = site_state["urls"]
        new_items = [i for i in listed if i.url not in seen]

        if first_time:
            limit = initial_limit
            # 初回: 直近 initial_limit 件だけ配信し、残りは配信済み扱いにしてベースライン化
            for i in new_items[limit:]:
                seen[i.url] = stamp
            log.info("[%s] 初回監視: %d件をベースライン登録、%d件を配信対象に", t["id"], max(0, len(new_items) - limit), min(limit, len(new_items)))
        else:
            limit = int(t.get("max_new_per_run", defaults.get("max_new_per_run", 5)))
        picked = new_items[:limit]
        if len(new_items) > limit and not first_time:
            log.info("[%s] 新着 %d 件のうち %d 件を今回処理（残りは次回）", t["id"], len(new_items), limit)
        to_fetch += [(i, t) for i in picked]
        report.append(f"| {t['name']} | ✅ {len(listed)}件 | {len(new_items)} | {len(picked)} |")

    to_fetch = to_fetch[:max_total]

    # ---- Stage 2: 個別記事ページへ踏み込んで本文取得
    articles: list[crawler.Article] = []
    for item, t in to_fetch:
        art = crawler.fetch_article(item, t, defaults)
        if not art.body:
            n = state["fetch_failures"].get(item.url, 0) + 1
            state["fetch_failures"][item.url] = n
            if n < MAX_FETCH_FAILURES:
                log.warning("[%s] 本文取得失敗(%d/%d) 次回再試行: %s", t["id"], n, MAX_FETCH_FAILURES, item.url)
                continue
            log.warning("[%s] 本文取得を%d回失敗、タイトルのみで配信: %s", t["id"], n, item.url)
        if not art.title:
            art.title = item.url
        articles.append(art)

    report += ["", f"配信記事数: **{len(articles)}**"]

    if not articles:
        log.info("新着記事なし。Discordには通知しません。")
        if not dry_run:
            save_json(STATE, state)
            if not SITE.exists():
                SITE.parent.mkdir(parents=True, exist_ok=True)
                SITE.write_text(render.render_site(db, site_url()), encoding="utf-8")
        gh_output(has_new="false")
        gh_summary(report)
        return 0 if ok_sites else 1

    # ---- Claude で要約・分類
    paper = summarizer.summarize(articles)
    if paper["fallback"]:
        print("::warning title=簡易要約::Claude APIを使えなかったため簡易要約で配信します")

    db["edition_counter"] = db.get("edition_counter", 0) + 1
    edition = {
        "no": db["edition_counter"],
        "published_at": stamp,
        "headline": paper["headline"],
        "top3": paper["top3"],
        "article_ids": [],
    }
    records = []
    for art, s in zip(articles, paper["articles"]):
        aid = hashlib.sha1(art.url.encode()).hexdigest()[:10]
        rec = {
            "id": aid, "url": art.url, "site_id": art.site_id, "site_name": art.site_name,
            "kind": art.kind, "title": s["title"], "original_title": art.title,
            "category": s["category"], "points": s["points"], "importance": s["importance"],
            "published": art.published, "fetched_at": stamp, "edition": edition["no"],
        }
        db["articles"][aid] = rec
        edition["article_ids"].append(aid)
        records.append(rec)
    db["editions"] = (db.get("editions", []) + [edition])[-KEEP_EDITIONS:]
    keep = sorted(db["articles"].values(), key=lambda a: a["fetched_at"], reverse=True)[:KEEP_ARTICLES]
    db["articles"] = {a["id"]: a for a in keep}

    url = site_url()
    html = render.render_site(db, url)
    ordered = sorted(records, key=lambda a: -a["importance"])
    payloads = notify.build_payloads(edition, ordered, url)

    if dry_run:
        out = ROOT / "dry-run"
        out.mkdir(exist_ok=True)
        (out / "index.html").write_text(html, encoding="utf-8")
        save_json(out / "discord_payloads.json", payloads)
        log.info("DRY_RUN: dry-run/ に index.html と discord_payloads.json を出力（送信・状態保存なし）")
        gh_output(has_new="false")
        gh_summary(report + ["", "_DRY RUN: Discord送信・状態保存はしていません_"])
        return 0

    webhook = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    if not webhook:
        log.error("DISCORD_WEBHOOK_URL が未設定です")
        return 1
    # Discord送信に成功してから状態を保存する（失敗時は次回に再配信される）
    notify.send(webhook, payloads)

    for art in articles:
        state["sites"][art.site_id]["urls"][art.url] = stamp
        state["fetch_failures"].pop(art.url, None)
    for sid, s in state["sites"].items():
        if len(s["urls"]) > MAX_SEEN_PER_SITE:
            s["urls"] = dict(sorted(s["urls"].items(), key=lambda kv: kv[1])[-MAX_SEEN_PER_SITE:])
    state["last_run"] = stamp
    save_json(STATE, state)
    save_json(DB, db)
    SITE.parent.mkdir(parents=True, exist_ok=True)
    SITE.write_text(html, encoding="utf-8")

    gh_output(has_new="true")
    gh_summary(report)
    log.info("完了: %d 本を配信しました", len(articles))
    return 0


if __name__ == "__main__":
    sys.exit(main())
