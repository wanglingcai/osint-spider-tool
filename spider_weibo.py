import argparse
import csv
import os
import random
import re
import time
from pathlib import Path
from urllib.parse import quote_plus, urlparse

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright


KEYWORDS = [
    "黑产 辅助",
    "游戏外挂",
    "外挂卡密",
    "接码平台",
    "代抢 黄牛",
    "刷量 水军",
    "涨粉 刷粉",
    "代练 外挂",
    "防封 账号",
]
FIELDS = ["关键字", "发帖链接", "发帖人", "发布时间", "正文", "评论数", "点赞数"]
DEFAULT_OUTPUT = "weibo_data.csv"
BATCH_SIZE = 10
EMPTY_PAGE_LIMIT = 3
BLOCK_PAGE_LIMIT = 2
DEBUG_DIR = Path("debug_weibo_pages")
BLOCK_PAGE_MARKERS = [
    "验证码",
    "安全验证",
    "访问异常",
    "请先登录",
    "登录后查看更多",
    "登录名",
    "verify",
    "passport.weibo.com",
    "security",
]
CYBER_CONTEXT_TERMS = {
    "黑产", "灰产", "黑灰产", "诈骗", "网络犯罪", "犯罪", "帮信", "非法", "接码", "跑分",
    "刷单", "刷量", "水军", "控评", "涨粉", "刷粉", "代抢", "黄牛", "代练", "外挂",
    "脚本", "辅助", "卡密", "账号", "防封", "封号", "引流", "洗钱", "盗号", "解封",
    "个人信息", "信息泄露", "倒卖", "判刑", "拘留", "抓获", "团伙", "窝点", "破获",
}

# 可手动粘贴浏览器 Cookie，例如：MANUAL_COOKIE = "SUB=...; SINAGLOBAL=...;"
MANUAL_COOKIE = ""


def normalize_text(value: str) -> str:
    if not value:
        return ""
    value = re.sub(r"\s+", " ", value)
    return value.strip()


def parse_count(text: str) -> str:
    text = normalize_text(text)
    match = re.search(r"(\d+(?:\.\d+)?)(万)?", text)
    if not match:
        return "0"
    number = float(match.group(1))
    if match.group(2):
        number *= 10000
    return str(int(number))


def is_block_page(text: str, url: str = "") -> bool:
    haystack = f"{text} {url}".lower()
    return any(marker.lower() in haystack for marker in BLOCK_PAGE_MARKERS)


def has_result_cards(page) -> bool:
    try:
        return page.locator("div.card-wrap[action-type='feed_list_item'], div.card-wrap").count() > 0
    except Exception:
        return False


def is_relevant(keyword: str, body: str) -> bool:
    haystack = f"{keyword} {body}"
    return any(term in haystack for term in CYBER_CONTEXT_TERMS)


def wait_for_manual_verification(page, label: str) -> bool:
    try:
        page_text = normalize_text(page.locator("body").inner_text(timeout=3000))
    except Exception:
        page_text = ""
    if not is_block_page(page_text, page.url):
        return False

    print(f"[WEIBO] login or verification page detected at {label}.")
    print("[WEIBO] Please finish login/verification in the opened browser, then press Enter here.")
    input()
    try:
        page.reload(wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(2500)
    except Exception as exc:
        print(f"[WEIBO] reload after manual verification failed: {exc}")
    return True


def append_rows(csv_path: Path, rows: list[dict]) -> None:
    if not rows:
        return
    file_exists = csv_path.exists() and csv_path.stat().st_size > 0
    with csv_path.open("a", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        if not file_exists:
            writer.writeheader()
        writer.writerows(rows)


def load_seen_links(csv_path: Path) -> set[str]:
    seen = set()
    if not csv_path.exists():
        return seen
    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            link = normalize_text(row.get("发帖链接", ""))
            if link:
                seen.add(link)
    return seen


def cookie_string_to_playwright(cookie_string: str, domain: str = ".weibo.com") -> list[dict]:
    cookies = []
    for part in cookie_string.split(";"):
        if "=" not in part:
            continue
        name, value = part.strip().split("=", 1)
        if not name:
            continue
        cookies.append(
            {
                "name": name,
                "value": value,
                "domain": domain,
                "path": "/",
                "httpOnly": False,
                "secure": True,
                "sameSite": "Lax",
            }
        )
    return cookies


def build_search_url(keyword: str, page: int) -> str:
    return f"https://s.weibo.com/weibo?q={quote_plus(keyword)}&page={page}"


def best_text(locator, timeout: int = 1500) -> str:
    try:
        return normalize_text(locator.inner_text(timeout=timeout))
    except Exception:
        return ""


def first_attr(locator, attr_name: str, timeout: int = 1500) -> str:
    try:
        return normalize_text(locator.get_attribute(attr_name, timeout=timeout) or "")
    except Exception:
        return ""


def absolutize_weibo_url(href: str) -> str:
    if not href:
        return ""
    if href.startswith("//"):
        return "https:" + href
    if href.startswith("/"):
        return "https://weibo.com" + href
    return href


def looks_like_post_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
    except Exception:
        return False
    host = parsed.netloc.lower()
    if "weibo.com" not in host:
        return False
    path = parsed.path.strip("/")
    if not path:
        return False
    parts = path.split("/")
    return len(parts) >= 2 and bool(re.search(r"[A-Za-z0-9]{5,}", parts[-1]))


def first_post_href(card) -> str:
    try:
        links = card.locator("a")
        for i in range(links.count()):
            href = absolutize_weibo_url(first_attr(links.nth(i), "href", timeout=500))
            if looks_like_post_url(href):
                return href
    except Exception:
        return ""
    return ""


def clean_card_body(text: str) -> str:
    text = normalize_text(text)
    if not text:
        return ""
    noise_patterns = [
        r"^(热门|广告)\s*",
        r"\s*展开\s*$",
        r"\s*收起\s*$",
        r"\s*转发\s*\d*.*$",
        r"\s*评论\s*\d*.*$",
        r"\s*赞\s*\d*.*$",
    ]
    for pattern in noise_patterns:
        text = re.sub(pattern, " ", text)
    return normalize_text(text)


def extract_card(card) -> dict | None:
    try:
        text_node = card.locator("p.txt, .content p, [node-type='feed_list_content'], .txt").last
        body = best_text(text_node, timeout=2000)
        if not body:
            body = best_text(card, timeout=2000)
        body = clean_card_body(body)

        user_node = card.locator("a.name, .name, a[nick-name], a[usercard]").first
        author = best_text(user_node)

        time_node = card.locator("p.from a, .from a, a[action-type='feed_list_item_date']").first
        publish_time = best_text(time_node)
        post_href = absolutize_weibo_url(first_attr(time_node, "href"))

        if not post_href:
            post_href = absolutize_weibo_url(first_attr(card.locator("a[action-type='fl_forward'], p.from a").first, "href"))
        if not looks_like_post_url(post_href):
            post_href = first_post_href(card)

        toolbar_text = best_text(card.locator(".card-act, .woo-box-flex, footer").first)
        comment_count = "0"
        like_count = "0"
        comment_match = re.search(r"评论\s*(\d+(?:\.\d+)?万?)?", toolbar_text)
        like_match = re.search(r"赞\s*(\d+(?:\.\d+)?万?)?", toolbar_text)
        if comment_match and comment_match.group(1):
            comment_count = parse_count(comment_match.group(1))
        if like_match and like_match.group(1):
            like_count = parse_count(like_match.group(1))

        if not post_href or not body or len(body) < 6:
            return None

        return {
            "发帖链接": post_href,
            "发帖人": author,
            "发布时间": publish_time,
            "正文": body,
            "评论数": comment_count,
            "点赞数": like_count,
        }
    except Exception:
        return None


def extract_cards(page) -> list[dict]:
    cards = []
    locators = page.locator("div.card-wrap[action-type='feed_list_item'], div.card-wrap")
    count = locators.count()
    for i in range(count):
        item = extract_card(locators.nth(i))
        if item:
            cards.append(item)
    return cards


def save_debug_page(page, keyword: str, page_no: int) -> None:
    try:
        DEBUG_DIR.mkdir(parents=True, exist_ok=True)
        safe_keyword = re.sub(r"[^\w\u4e00-\u9fff-]+", "_", keyword)
        base = DEBUG_DIR / f"{safe_keyword}_page_{page_no}"
        base.with_suffix(".html").write_text(page.content(), encoding="utf-8")
        page.screenshot(path=str(base.with_suffix(".png")), full_page=True)
        print(f"[WEIBO] debug page saved: {base.with_suffix('.html')}")
    except Exception as exc:
        print(f"[WEIBO] failed to save debug page: {exc}")


def crawl_weibo(
    target: int,
    output: Path,
    headless: bool,
    start_page: int,
    max_pages_per_keyword: int,
    user_data_dir: Path,
    pause_on_block: bool,
) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    user_data_dir.mkdir(parents=True, exist_ok=True)
    seen_links = load_seen_links(output)
    total_saved = len(seen_links)
    buffer: list[dict] = []
    cookie_string = os.getenv("WEIBO_COOKIE", "").strip() or MANUAL_COOKIE.strip()

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=str(user_data_dir),
            headless=headless,
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            locale="zh-CN",
            viewport={"width": 1366, "height": 900},
        )
        if cookie_string:
            context.add_cookies(cookie_string_to_playwright(cookie_string, ".weibo.com"))
            context.add_cookies(cookie_string_to_playwright(cookie_string, ".s.weibo.com"))
            print("[WEIBO] cookie loaded from MANUAL_COOKIE or WEIBO_COOKIE.")

        page = context.new_page()
        try:
            for keyword in KEYWORDS:
                consecutive_no_result_pages = 0
                consecutive_block_pages = 0
                for page_no in range(start_page, max_pages_per_keyword + 1):
                    if total_saved >= target:
                        break
                    page_saved = 0
                    url = build_search_url(keyword, page_no)
                    print(f"[WEIBO] keyword={keyword} page={page_no} saved={total_saved} url={url}")
                    try:
                        page.goto(url, wait_until="domcontentloaded", timeout=25000)
                        page.wait_for_timeout(random.randint(1500, 2600))
                        for _ in range(random.randint(3, 6)):
                            page.mouse.wheel(0, random.randint(700, 1200))
                            page.wait_for_timeout(random.randint(700, 1300))
                        if (
                            pause_on_block
                            and not has_result_cards(page)
                            and wait_for_manual_verification(page, f"keyword={keyword} page={page_no}")
                        ):
                            consecutive_block_pages = 0
                            page.wait_for_timeout(random.randint(1500, 2600))
                        items = extract_cards(page)
                    except PlaywrightTimeoutError:
                        consecutive_no_result_pages += 1
                        print(f"[WEIBO] timeout, skipped: {url}")
                        if consecutive_no_result_pages >= EMPTY_PAGE_LIMIT:
                            print(
                                f"[WEIBO] {EMPTY_PAGE_LIMIT} consecutive skipped pages for "
                                f"keyword={keyword}; switching to next keyword."
                            )
                            break
                        continue
                    except Exception as exc:
                        consecutive_no_result_pages += 1
                        print(f"[WEIBO] page failed, skipped: {url} reason={exc}")
                        if consecutive_no_result_pages >= EMPTY_PAGE_LIMIT:
                            print(
                                f"[WEIBO] {EMPTY_PAGE_LIMIT} consecutive skipped pages for "
                                f"keyword={keyword}; switching to next keyword."
                            )
                            break
                        continue

                    if not items:
                        page_text = normalize_text(best_text(page.locator("body").first, timeout=2000))
                        if not has_result_cards(page) and is_block_page(page_text, page.url):
                            consecutive_block_pages += 1
                            print(
                                "[WEIBO] likely login or verification wall. "
                                "Run with --headless false --pause-on-block true and finish it manually."
                            )
                            if consecutive_block_pages >= BLOCK_PAGE_LIMIT:
                                print(
                                    f"[WEIBO] {BLOCK_PAGE_LIMIT} consecutive blocked pages for "
                                    f"keyword={keyword}; switching to next keyword."
                                )
                                break
                        else:
                            consecutive_no_result_pages += 1
                            print(f"[WEIBO] no result parsed, skipped: keyword={keyword} page={page_no}")
                            if page_no == start_page:
                                save_debug_page(page, keyword, page_no)
                            if consecutive_no_result_pages >= EMPTY_PAGE_LIMIT:
                                print(
                                    f"[WEIBO] {EMPTY_PAGE_LIMIT} consecutive empty pages for "
                                    f"keyword={keyword}; switching to next keyword."
                                )
                                break
                        continue

                    for item in items:
                        if total_saved >= target:
                            break
                        link = item["发帖链接"]
                        if link in seen_links:
                            continue
                        if not is_relevant(keyword, item["正文"]):
                            continue
                        row = {"关键字": keyword, **item}
                        buffer.append(row)
                        seen_links.add(link)
                        total_saved += 1
                        page_saved += 1
                        if len(buffer) >= BATCH_SIZE:
                            append_rows(output, buffer)
                            print(f"[WEIBO] flushed {len(buffer)} rows, total_saved={total_saved}")
                            buffer.clear()

                    if page_saved == 0:
                        consecutive_no_result_pages += 1
                        print(
                            f"[WEIBO] no relevant new rows on page, skipped: "
                            f"keyword={keyword} page={page_no}"
                        )
                        if consecutive_no_result_pages >= EMPTY_PAGE_LIMIT:
                            print(
                                f"[WEIBO] {EMPTY_PAGE_LIMIT} consecutive pages without new data for "
                                f"keyword={keyword}; switching to next keyword."
                            )
                            break
                    else:
                        consecutive_no_result_pages = 0
                        consecutive_block_pages = 0

                    time.sleep(random.uniform(1.2, 2.8))

                if total_saved >= target:
                    break
        except KeyboardInterrupt:
            print("[WEIBO] interrupted by Ctrl+C, flushing buffered rows before exit.")
        finally:
            append_rows(output, buffer)
            print(f"[WEIBO] done, total_saved={total_saved}, output={output}")
            context.close()


def parse_bool(value: str) -> bool:
    return str(value).lower() in {"1", "true", "yes", "y", "on"}


def main() -> None:
    parser = argparse.ArgumentParser(description="Weibo search crawler powered by Playwright.")
    parser.add_argument("--target", type=int, default=25000)
    parser.add_argument("--output", default=DEFAULT_OUTPUT)
    parser.add_argument("--headless", default="true")
    parser.add_argument("--start-page", type=int, default=1)
    parser.add_argument("--max-pages-per-keyword", type=int, default=500)
    parser.add_argument("--user-data-dir", default=".playwright_weibo_profile")
    parser.add_argument("--pause-on-block", default="true")
    args = parser.parse_args()

    crawl_weibo(
        target=args.target,
        output=Path(args.output),
        headless=parse_bool(args.headless),
        start_page=max(args.start_page, 1),
        max_pages_per_keyword=max(args.max_pages_per_keyword, 1),
        user_data_dir=Path(args.user_data_dir),
        pause_on_block=parse_bool(args.pause_on_block),
    )


if __name__ == "__main__":
    main()
