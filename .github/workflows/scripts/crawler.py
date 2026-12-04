"""2段階クロール: (1) 一覧/フィードから個別記事URLを抽出 (2) 個別記事ページから本文を抽出。"""
from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit, urlunsplit

import requests
from bs4 import BeautifulSoup

log = logging.getLogger("crawler")

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)
HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ja,en-US;q=0.8,en;q=0.6",
}
TIMEOUT = 25
POLITE_DELAY = 1.5      # 同一実行内のリクエスト間隔（秒）
MAX_BODY_CHARS = 6000   # Claudeに渡す本文の上限
MIN_BODY_CHARS = 80     # これ未満なら「本文取得失敗」とみなしブラウザ描画を試す

TRACKING_PARAMS = re.compile(r"^(utm_|fbclid|gclid|ref$)")

_session = requests.Session()
_session.headers.update(HEADERS)


@dataclass
class ListedItem:
    url: str
    title: str = ""
    published: str = ""


@dataclass
class Article:
    url: str
    site_id: str
    site_name: str
    kind: str
    title: str = ""
    published: str = ""
    image: str = ""
    body: str = ""
    fetch_error: str = ""
    extra: dict = field(default_factory=dict)


# ---------------------------------------------------------------- utilities
def normalize_url(url: str) -> str:
    """フラグメント・トラッキング用クエリを除去し、比較用に正規化する。"""
    parts = urlsplit(url.strip())
    query = "&".join(
        q for q in parts.query.split("&") if q and not TRACKING_PARAMS.match(q.split("=")[0])
    )
    scheme = "https" if parts.scheme in ("http", "https") else parts.scheme
    return urlunsplit((scheme, parts.netloc.lower(), parts.path, query, ""))


def http_get(url: str, retries: int = 2) -> requests.Response:
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        try:
            resp = _session.get(url, timeout=TIMEOUT, allow_redirects=True)
            if resp.status_code in (429, 500, 502, 503, 504) and attempt < retries:
                wait = 5 * (attempt + 1)
                log.warning("HTTP %s for %s, retry in %ss", resp.status_code, url, wait)
                time.sleep(wait)
                continue
            resp.raise_for_status()
            if not resp.encoding or resp.encoding.lower() == "iso-8859-1":
                resp.encoding = resp.apparent_encoding
            return resp
        except requests.RequestException as exc:
            last_exc = exc
            if attempt < retries:
                time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"GET failed: {url}: {last_exc}")


def render_with_browser(url: str) -> str:
    """JavaScript描画が必要なページ用。Playwright未導入なら例外。"""
    from playwright.sync_api import sync_playwright  # 遅延import

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page(user_agent=USER_AGENT, locale="ja-JP")
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
            try:
                page.wait_for_load_state("networkidle", timeout=15000)
            except Exception:  # networkidle にならないサイトもある
                pass
            return page.content()
        finally:
            browser.close()


# ---------------------------------------------------------------- stage 1
def _is_candidate(url: str, pattern: re.Pattern, excludes: list[str], list_url: str) -> bool:
    if normalize_url(url) == normalize_url(list_url):
        return False
    if any(re.search(ex, url) if ex.startswith("\\") else ex in url for ex in excludes):
        return False
    return bool(pattern.match(url))


def parse_feed(xml: str) -> list[ListedItem]:
    soup = BeautifulSoup(xml, "xml")
    items: list[ListedItem] = []
    for it in soup.find_all(["item", "entry"]):
        link_tag = it.find("link")
        link = ""
        if link_tag is not None:
            link = (link_tag.get("href") or link_tag.get_text() or "").strip()
        title = it.find("title").get_text(strip=True) if it.find("title") else ""
        date_tag = it.find(["pubDate", "published", "updated"])
        items.append(ListedItem(link, title, date_tag.get_text(strip=True) if date_tag else ""))
    return [i for i in items if i.url]


def parse_list_html(html: str, base_url: str) -> list[ListedItem]:
    soup = BeautifulSoup(html, "lxml")
    for bad in soup.select("header, footer, nav, aside, script, style, noscript"):
        bad.decompose()
    items: list[ListedItem] = []
    for a in soup.find_all("a", href=True):
        url = urljoin(base_url, a["href"])
        title = a.get("title") or a.get_text(" ", strip=True)
        items.append(ListedItem(url, title))
    return items


def list_articles(target: dict, defaults: dict) -> list[ListedItem]:
    """一覧ページ（＋フィード）から個別記事URLを新しい順で返す。"""
    pattern = re.compile(target["article_url_pattern"])
    excludes = target.get("exclude_patterns", defaults.get("exclude_patterns", []))
    list_url = target["list_url"]
    render = target.get("render", defaults.get("render", "auto"))

    def finalize(items: list[ListedItem]) -> list[ListedItem]:
        seen: dict[str, ListedItem] = {}
        for it in items:
            u = normalize_url(it.url)
            if not _is_candidate(u, pattern, excludes, list_url):
                continue
            if u in seen:
                if not seen[u].title and it.title:
                    seen[u].title = it.title
                continue
            seen[u] = ListedItem(u, it.title.strip(), it.published)
        return list(seen.values())

    # (a) フィード（あれば最優先：順序と日付が確実で、サイドバー等のノイズも入らない）
    result: list[ListedItem] = []
    if target.get("feed_url"):
        try:
            result = finalize(parse_feed(http_get(target["feed_url"]).text))
            log.info("[%s] feed: %d article URLs", target["id"], len(result))
        except Exception as exc:
            log.warning("[%s] feed failed (%s) -> list page", target["id"], exc)

    # (b) フィードが使えなければ一覧ページ（静的HTML）
    if not result and render != "browser":
        try:
            time.sleep(POLITE_DELAY)
            result = finalize(parse_list_html(http_get(list_url).text, list_url))
        except Exception as exc:
            log.warning("[%s] list page failed: %s", target["id"], exc)

    # (c) 何も取れなければブラウザ描画（JS描画サイト対策）
    if not result and render in ("auto", "browser"):
        try:
            log.info("[%s] trying headless browser for list page", target["id"])
            result = finalize(parse_list_html(render_with_browser(list_url), list_url))
        except Exception as exc:
            log.warning("[%s] browser render failed: %s", target["id"], exc)

    log.info("[%s] %d article URLs found", target["id"], len(result))
    return result


# ---------------------------------------------------------------- stage 2
NOISE_SELECTORS = (
    "script, style, noscript, iframe, form, nav, header, footer, aside, button, svg, "
    ".sns, .share, .sharedaddy, .related, .yarpp-related, .post-navigation, .comments, "
    "#comments, .ad, .ads, .adsbygoogle, .widget, .toc, #toc_container, .breadcrumb"
)


def _meta(soup: BeautifulSoup, *names: str) -> str:
    for n in names:
        tag = soup.find("meta", attrs={"property": n}) or soup.find("meta", attrs={"name": n})
        if tag and tag.get("content"):
            return tag["content"].strip()
    return ""


def extract_article(html: str, url: str, selectors: list[str]) -> dict:
    soup = BeautifulSoup(html, "lxml")
    title = _meta(soup, "og:title", "twitter:title") or (
        soup.title.get_text(strip=True) if soup.title else ""
    )
    published = _meta(soup, "article:published_time", "og:updated_time", "date")
    if not published:
        t = soup.find("time", attrs={"datetime": True})
        published = t["datetime"] if t else ""
    image = _meta(soup, "og:image", "twitter:image")
    description = _meta(soup, "og:description", "description")

    for bad in soup.select(NOISE_SELECTORS):
        bad.decompose()

    node = None
    for sel in selectors + ["article", "main", "body"]:
        cands = soup.select(sel)
        if cands:
            node = max(cands, key=lambda n: len(n.get_text(strip=True)))
            if len(node.get_text(strip=True)) >= MIN_BODY_CHARS:
                break
    text = node.get_text("\n", strip=True) if node else ""
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in text.splitlines()]
    body = "\n".join(ln for ln in lines if ln)
    if len(body) < MIN_BODY_CHARS and description:
        body = (description + "\n" + body).strip()
    return {
        "title": title,
        "published": published,
        "image": urljoin(url, image) if image else "",
        "body": body[:MAX_BODY_CHARS],
    }


def fetch_article(item: ListedItem, target: dict, defaults: dict) -> Article:
    art = Article(
        url=item.url, site_id=target["id"], site_name=target["name"], kind=target["kind"],
        title=item.title, published=item.published,
    )
    selectors = target.get("body_selectors", [])
    render = target.get("render", defaults.get("render", "auto"))
    html = ""
    try:
        time.sleep(POLITE_DELAY)
        if render != "browser":
            html = http_get(item.url).text
        data = extract_article(html, item.url, selectors) if html else {"body": ""}
        if len(data.get("body", "")) < MIN_BODY_CHARS and render in ("auto", "browser"):
            log.info("[%s] body too short, rendering with browser: %s", target["id"], item.url)
            data = extract_article(render_with_browser(item.url), item.url, selectors)
        art.title = data.get("title") or art.title
        art.published = data.get("published") or art.published
        art.image = data.get("image", "")
        art.body = data.get("body", "")
        if not art.body:
            art.fetch_error = "本文を抽出できませんでした"
    except Exception as exc:
        art.fetch_error = str(exc)[:300]
        log.warning("[%s] article fetch failed %s: %s", target["id"], item.url, exc)
    return art
