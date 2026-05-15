import argparse
import csv
import os
import random
import re
import time
from html import unescape
from pathlib import Path
from urllib.parse import quote_plus, urlparse

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright


KEYWORDS = [
    "断卡行动",
    "净网行动",
    "帮助信息网络犯罪活动罪",
    "网络外挂团伙被抓",
    "有偿删帖犯罪",
    "网络水军拘留",
    "黑产引流诈骗",
    "倒卖个人信息",
    "非法代刷判刑",
    "解封账号诈骗",
    "GOIP窝点",
    "跑分洗钱团伙",
]
FIELDS = ["关键字", "标题", "原文链接", "发布时间", "正文"]
DEFAULT_OUTPUT = "news_data.csv"
BATCH_SIZE = 10
EMPTY_PAGE_LIMIT = 3
BLOCK_PAGE_KEYWORDS = ["百度安全验证"]
BANNED_RESULT_DOMAINS = {"top.baidu.com", "www.baidu.com", "news.baidu.com", "m.baidu.com", "www.hao123.com"}
AMBIGUOUS_KEYWORDS = {
    "辅助", "脚本", "破解", "点赞", "评论", "收藏", "流量", "推广", "引流", "变现", "副业", "项目",
    "赚钱", "日结", "无本", "暴利", "偏门", "技术", "方法", "渠道", "资源", "内部", "漏洞", "返利",
    "垫付", "实名", "解封", "定位", "轨迹", "征信", "数据", "名单", "手机号", "邮箱", "QQ号", "微信号",
    "账号", "密码", "找回", "黑号", "白号", "养号", "权重", "排名", "播放", "粉丝", "转发", "关注",
    "订阅", "VIP", "永久", "售后", "担保", "套现", "额度", "逾期", "代写", "论文", "查重", "降重",
    "毕设", "题库", "答案", "押题", "包过", "代考", "工作室",
}
CYBER_CONTEXT_TERMS = {
    "黑产", "灰产", "黑灰产", "诈骗", "电信网络诈骗", "网络犯罪", "犯罪", "帮信", "非法获取",
    "网络水军", "刷单", "跑分", "接码", "收卡", "解封", "盗号", "养号", "控评", "删帖",
    "引流", "套现", "虚开", "外挂", "防沉迷", "暗网", "洗钱", "公民个人信息", "账号交易",
}


def normalize_text(value: str) -> str:
    if not value:
        return ""
    value = re.sub(r"\s+", " ", value)
    return value.strip()


def is_block_page(text: str) -> bool:
    return any(marker in text for marker in BLOCK_PAGE_KEYWORDS)


def wait_for_manual_verification(page, label: str) -> bool:
    try:
        text = normalize_text(page.locator("body").inner_text(timeout=3000))
    except Exception:
        text = ""
    if not is_block_page(text):
        return False

    print(f"[NEWS] verification page detected at {label}.")
    print("[NEWS] Please finish the slider verification in the opened browser, then press Enter here.")
    input()
    try:
        page.reload(wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(2000)
    except Exception as exc:
        print(f"[NEWS] reload after manual verification failed: {exc}")
    return True


def is_banned_result_url(url: str) -> bool:
    try:
        host = urlparse(url).netloc.lower()
    except Exception:
        return True
    return host in BANNED_RESULT_DOMAINS


def is_relevant(keyword: str, title: str, body: str = "") -> bool:
    haystack = f"{title} {body}"
    if keyword in haystack and keyword not in AMBIGUOUS_KEYWORDS:
        return True
    if keyword in haystack and any(term in haystack for term in CYBER_CONTEXT_TERMS):
        return True
    return any(term in haystack for term in CYBER_CONTEXT_TERMS)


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
            link = normalize_text(row.get("原文链接", ""))
            if link:
                seen.add(link)
    return seen


def build_search_url(keyword: str, page: int) -> str:
    # 百度新闻搜索 pn 从 0 开始，每页通常约 10 条。
    pn = max(page - 1, 0) * 10
    return f"https://news.baidu.com/ns?word={quote_plus(keyword)}&tn=news&from=news&cl=2&rn=20&pn={pn}"


def extract_result_items(page) -> list[dict]:
    items = []
    result_locators = page.locator("div.result, div.result-op")
    count = result_locators.count()
    for i in range(count):
        box = result_locators.nth(i)
        try:
            link = box.locator("h3 a, a").first
            title = normalize_text(link.inner_text(timeout=2000))
            href = link.get_attribute("href", timeout=2000) or ""
            summary_text = normalize_text(box.inner_text(timeout=2000))
            publish_time = ""
            time_match = re.search(r"(\d{4}年\d{1,2}月\d{1,2}日\s*\d{0,2}:?\d{0,2}|(?:\d+小时前)|(?:\d+分钟前)|昨天\s*\d{0,2}:?\d{0,2})", summary_text)
            if time_match:
                publish_time = normalize_text(time_match.group(1))
            if title and href and not is_banned_result_url(href):
                items.append({"标题": title, "原文链接": href, "发布时间": publish_time})
        except Exception:
            continue
    return items


def html_to_text(html: str) -> str:
    html = re.sub(r"(?is)<script.*?>.*?</script>", " ", html)
    html = re.sub(r"(?is)<style.*?>.*?</style>", " ", html)
    html = re.sub(r"(?is)<noscript.*?>.*?</noscript>", " ", html)
    html = re.sub(r"(?is)<br\s*/?>", "\n", html)
    html = re.sub(r"(?is)</p>|</div>|</section>|</article>|</h\d>", "\n", html)
    html = re.sub(r"(?is)<[^>]+>", " ", html)
    return normalize_text(unescape(html))


def extract_article_text(context, url: str) -> str:
    try:
        response = context.request.get(
            url,
            timeout=20000,
            headers={
                "Referer": "https://news.baidu.com/",
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/124.0.0.0 Safari/537.36"
                ),
            },
        )
        if not response.ok:
            return ""
        text = html_to_text(response.text())
        if len(text) >= 120 and not is_block_page(text):
            return text
        return ""
    except Exception:
        return ""


def crawl_news(
    target: int,
    output: Path,
    headless: bool,
    start_page: int,
    max_pages_per_keyword: int,
    user_data_dir: Path,
) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    user_data_dir.mkdir(parents=True, exist_ok=True)
    seen_links = load_seen_links(output)
    total_saved = len(seen_links)
    buffer: list[dict] = []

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
        page = context.new_page()

        try:
            for keyword in KEYWORDS:
                consecutive_no_result_pages = 0
                for page_no in range(start_page, max_pages_per_keyword + 1):
                    if total_saved >= target:
                        break
                    page_saved = 0
                    url = build_search_url(keyword, page_no)
                    print(f"[NEWS] keyword={keyword} page={page_no} saved={total_saved} url={url}")
                    try:
                        page.goto(url, wait_until="domcontentloaded", timeout=20000)
                        page.wait_for_timeout(random.randint(1200, 2400))
                        page.mouse.wheel(0, random.randint(600, 1200))
                        page.wait_for_timeout(random.randint(500, 1000))
                        if wait_for_manual_verification(page, f"keyword={keyword} page={page_no}"):
                            page.wait_for_timeout(random.randint(1200, 2400))
                        items = extract_result_items(page)
                    except PlaywrightTimeoutError:
                        consecutive_no_result_pages += 1
                        print(f"[NEWS] timeout, skipped: {url}")
                        if consecutive_no_result_pages >= EMPTY_PAGE_LIMIT:
                            print(
                                f"[NEWS] {EMPTY_PAGE_LIMIT} consecutive skipped pages for "
                                f"keyword={keyword}; switching to next keyword."
                            )
                            break
                        continue
                    except Exception as exc:
                        consecutive_no_result_pages += 1
                        print(f"[NEWS] page failed, skipped: {url} reason={exc}")
                        if consecutive_no_result_pages >= EMPTY_PAGE_LIMIT:
                            print(
                                f"[NEWS] {EMPTY_PAGE_LIMIT} consecutive skipped pages for "
                                f"keyword={keyword}; switching to next keyword."
                            )
                            break
                        continue

                    if not items:
                        consecutive_no_result_pages += 1
                        print(f"[NEWS] no result parsed, skipped: keyword={keyword} page={page_no}")
                        if consecutive_no_result_pages >= EMPTY_PAGE_LIMIT:
                            print(
                                f"[NEWS] {EMPTY_PAGE_LIMIT} consecutive empty pages for "
                                f"keyword={keyword}; switching to next keyword."
                            )
                            break
                        continue

                    print(f"[NEWS] parsed {len(items)} candidate results.")
                    skip_stats = {
                        "duplicate": 0,
                        "title_not_relevant": 0,
                        "empty_body": 0,
                        "body_not_relevant": 0,
                    }
                    for item in items:
                        if total_saved >= target:
                            break
                        link = item["原文链接"]
                        if link in seen_links:
                            skip_stats["duplicate"] += 1
                            continue
                        if not is_relevant(keyword, item["标题"]):
                            skip_stats["title_not_relevant"] += 1
                            continue
                        body = extract_article_text(context, link)
                        if not body:
                            skip_stats["empty_body"] += 1
                            continue
                        if not is_relevant(keyword, item["标题"], body):
                            skip_stats["body_not_relevant"] += 1
                            continue
                        row = {
                            "关键字": keyword,
                            "标题": item["标题"],
                            "原文链接": link,
                            "发布时间": item["发布时间"],
                            "正文": body,
                        }
                        buffer.append(row)
                        seen_links.add(link)
                        total_saved += 1
                        page_saved += 1

                        if len(buffer) >= BATCH_SIZE:
                            append_rows(output, buffer)
                            print(f"[NEWS] flushed {len(buffer)} rows, total_saved={total_saved}")
                            buffer.clear()

                    if page_saved == 0:
                        consecutive_no_result_pages += 1
                        print(
                            f"[NEWS] no new rows on page, skipped: "
                            f"keyword={keyword} page={page_no} stats={skip_stats}"
                        )
                        if consecutive_no_result_pages >= EMPTY_PAGE_LIMIT:
                            print(
                                f"[NEWS] {EMPTY_PAGE_LIMIT} consecutive pages without new data for "
                                f"keyword={keyword}; switching to next keyword."
                            )
                            break
                    else:
                        consecutive_no_result_pages = 0

                    time.sleep(random.uniform(1.0, 2.5))

                if total_saved >= target:
                    break
        except KeyboardInterrupt:
            print("[NEWS] interrupted by Ctrl+C, flushing buffered rows before exit.")
        finally:
            append_rows(output, buffer)
            print(f"[NEWS] done, total_saved={total_saved}, output={output}")
            context.close()


def parse_bool(value: str) -> bool:
    return str(value).lower() in {"1", "true", "yes", "y", "on"}


def main() -> None:
    parser = argparse.ArgumentParser(description="News crawler powered by Playwright.")
    parser.add_argument("--target", type=int, default=40000)
    parser.add_argument("--output", default=DEFAULT_OUTPUT)
    parser.add_argument("--headless", default="false")
    parser.add_argument("--start-page", type=int, default=1)
    parser.add_argument("--max-pages-per-keyword", type=int, default=1000)
    parser.add_argument("--user-data-dir", default=".playwright_baidu_profile")
    args = parser.parse_args()

    crawl_news(
        target=args.target,
        output=Path(args.output),
        headless=parse_bool(args.headless),
        start_page=max(args.start_page, 1),
        max_pages_per_keyword=max(args.max_pages_per_keyword, 1),
        user_data_dir=Path(args.user_data_dir),
    )


if __name__ == "__main__":
    main()
