# OSINT Spider Tool

一个面向公开网页的多源 OSINT 数据采集原型工具，当前支持百度新闻搜索结果与微博网页搜索结果采集，并提供基础清洗、去重和打包流程。

本项目适合用于学习 Playwright 自动化采集、公开信息检索、数据清洗流程设计和合规 OSINT 教学场景。它不是生产级大规模爬虫框架，实际采集效果会受到目标网站页面结构、登录状态、风控策略、关键词质量和网络环境影响。

## Disclaimer

本项目仅用于公开页面数据采集、学习研究和合规 OSINT 教学。使用者应自行遵守目标网站 robots、服务条款、平台规则、当地法律法规及数据保护要求。

严禁将本项目用于侵犯隐私、绕过访问控制、批量滥用平台服务、商业骚扰、非法情报收集或任何违法违规用途。因使用本项目产生的风险和责任由使用者自行承担。

## Features

- 百度新闻搜索结果采集，输出 `news_data.csv`
- 微博网页搜索结果采集，输出 `weibo_data.csv`
- Playwright 可视化浏览器运行，便于手动登录或处理验证
- 微博登录态持久化复用，降低重复登录成本
- CSV 追加写入与链接去重，支持中断后继续运行
- 基础文本清洗、去重、空值检查和最终数据打包

## Requirements

- Python 3.10+
- Chromium browser installed by Playwright

Install dependencies:

```powershell
pip install -r requirements.txt
playwright install chromium
```

## Usage

### Crawl News

```powershell
python spider_news.py --target 1000 --headless true
```

Common options:

- `--target`: expected number of records to collect
- `--output`: output CSV path
- `--headless`: `true` or `false`
- `--start-page`: page number to start from, useful for resuming
- `--max-pages-per-keyword`: maximum pages for each keyword

### Crawl Weibo

For the first run, visual mode is recommended:

```powershell
python spider_weibo.py --target 1000 --headless false --pause-on-block true
```

If Weibo asks for login or verification, finish it in the opened browser window, then return to the terminal and press Enter. The browser profile is saved in `.playwright_weibo_profile` and can be reused in later runs.

After the login state is ready, you may run in headless mode:

```powershell
python spider_weibo.py --target 1000 --headless true
```

You can also provide cookies manually:

```powershell
$env:WEIBO_COOKIE="SUB=...; SINAGLOBAL=...;"
python spider_weibo.py --target 1000 --headless false
```

`--target` is an expected collection size, not a guarantee. The final count depends on search results, duplicate filtering, account state, verification frequency and platform rate limits.

### Clean And Pack

```powershell
python clean_and_pack.py --team-name your_team_name
```

Generated files:

- `news_data_clean.csv`
- `weibo_data_clean.csv`
- `final_multi_source_data.csv`
- `your_team_name_网络黑灰产犯罪情报分析_多源数据集合.zip`

These generated data files are ignored by Git by default.

## Project Structure

```text
.
├── spider_news.py       # Baidu News search crawler
├── spider_weibo.py      # Weibo web search crawler
├── clean_and_pack.py    # CSV cleaning, validation and packaging
├── requirements.txt
├── README.md
├── LICENSE
└── .gitignore
```

## Safety Notes

The repository intentionally ignores:

- CSV and ZIP output files
- Playwright browser profiles
- Debug pages and screenshots
- Python cache files
- `.env`

Do not commit cookies, browser profiles, personal account data, raw collected datasets or other sensitive files.

## License

MIT License
