import argparse
import zipfile
from pathlib import Path

import pandas as pd


NEWS_FIELDS = ["关键字", "标题", "原文链接", "发布时间", "正文"]
WEIBO_FIELDS = ["关键字", "发帖链接", "发帖人", "发布时间", "正文", "评论数", "点赞数"]


def read_csv_safely(path: Path, fields: list[str]) -> pd.DataFrame:
    if not path.exists():
        print(f"[WARN] missing input file: {path}")
        return pd.DataFrame(columns=fields)
    df = pd.read_csv(path, dtype=str, encoding="utf-8-sig").fillna("")
    for field in fields:
        if field not in df.columns:
            df[field] = ""
    return df[fields]


def strip_text_columns(df: pd.DataFrame) -> pd.DataFrame:
    for col in df.columns:
        df[col] = df[col].astype(str).str.replace(r"\s+", " ", regex=True).str.strip()
    return df


def duplicate_rate(df: pd.DataFrame, unique_col: str) -> float:
    if df.empty or unique_col not in df.columns:
        return 0.0
    duplicated = df.duplicated(subset=[unique_col], keep=False).sum()
    return duplicated / len(df)


def null_rate(df: pd.DataFrame) -> float:
    if df.empty:
        return 0.0
    empty_cells = df.replace("", pd.NA).isna().sum().sum()
    return float(empty_cells) / float(df.shape[0] * df.shape[1])


def clean_news(path: Path) -> tuple[pd.DataFrame, float]:
    raw = strip_text_columns(read_csv_safely(path, NEWS_FIELDS))
    before_dup_rate = duplicate_rate(raw, "原文链接")
    cleaned = raw.drop_duplicates(subset=["原文链接"], keep="first")
    cleaned = cleaned[
        (cleaned["原文链接"] != "")
        & (cleaned["标题"] != "")
        & (cleaned["正文"] != "")
    ].copy()
    cleaned["发布时间"] = cleaned["发布时间"].replace("", "未知")
    return cleaned, before_dup_rate


def clean_weibo(path: Path) -> tuple[pd.DataFrame, float]:
    raw = strip_text_columns(read_csv_safely(path, WEIBO_FIELDS))
    for col in ["评论数", "点赞数"]:
        raw[col] = raw[col].replace("", "0")
    before_dup_rate = duplicate_rate(raw, "发帖链接")
    cleaned = raw.drop_duplicates(subset=["发帖链接"], keep="first")
    cleaned = cleaned[
        (cleaned["发帖链接"] != "")
        & (cleaned["正文"] != "")
    ].copy()
    cleaned["发帖人"] = cleaned["发帖人"].replace("", "未知")
    cleaned["发布时间"] = cleaned["发布时间"].replace("", "未知")
    for col in ["评论数", "点赞数"]:
        cleaned[col] = cleaned[col].replace("", "0")
    return cleaned, before_dup_rate


def pack_files(zip_path: Path, files: list[Path]) -> None:
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for file_path in files:
            if file_path.exists():
                zf.write(file_path, arcname=file_path.name)


def main() -> None:
    parser = argparse.ArgumentParser(description="Clean CSV files and pack final dataset.")
    parser.add_argument("--news", default="news_data.csv")
    parser.add_argument("--weibo", default="weibo_data.csv")
    parser.add_argument("--team-name", default="参赛队名")
    parser.add_argument("--min-total", type=int, default=60000)
    args = parser.parse_args()

    news_path = Path(args.news)
    weibo_path = Path(args.weibo)

    news_df, news_dup_before = clean_news(news_path)
    weibo_df, weibo_dup_before = clean_weibo(weibo_path)

    news_out = Path("news_data_clean.csv")
    weibo_out = Path("weibo_data_clean.csv")
    final_out = Path("final_multi_source_data.csv")
    zip_out = Path(f"{args.team_name}_网络黑灰产犯罪情报分析_多源数据集合.zip")

    news_df.to_csv(news_out, index=False, encoding="utf-8-sig")
    weibo_df.to_csv(weibo_out, index=False, encoding="utf-8-sig")

    final_news = news_df.rename(columns={"原文链接": "链接", "标题": "标题或发帖人"})
    final_news["来源类型"] = "新闻"
    final_news["评论数"] = "0"
    final_news["点赞数"] = "0"
    final_news = final_news[["来源类型", "关键字", "标题或发帖人", "链接", "发布时间", "正文", "评论数", "点赞数"]]

    final_weibo = weibo_df.rename(columns={"发帖链接": "链接", "发帖人": "标题或发帖人"})
    final_weibo["来源类型"] = "微博"
    final_weibo = final_weibo[["来源类型", "关键字", "标题或发帖人", "链接", "发布时间", "正文", "评论数", "点赞数"]]

    final_df = pd.concat([final_news, final_weibo], ignore_index=True)
    final_df = strip_text_columns(final_df)
    final_df = final_df.drop_duplicates(subset=["链接"], keep="first")
    final_df = final_df[
        (final_df["链接"] != "")
        & (final_df["正文"] != "")
        & (final_df["关键字"] != "")
    ].copy()
    final_df[["评论数", "点赞数"]] = final_df[["评论数", "点赞数"]].replace("", "0")
    final_df.to_csv(final_out, index=False, encoding="utf-8-sig")

    final_dup_rate = duplicate_rate(final_df, "链接")
    final_null_rate = null_rate(final_df)
    total = len(final_df)

    print("=" * 60)
    print(f"新闻清洗后数量: {len(news_df)}")
    print(f"微博清洗后数量: {len(weibo_df)}")
    print(f"清洗后总量: {total} / 要求 >= {args.min_total}")
    print(f"原始新闻重复率: {news_dup_before:.4%}")
    print(f"原始微博重复率: {weibo_dup_before:.4%}")
    print(f"最终重复率: {final_dup_rate:.4%}")
    print(f"最终空值率: {final_null_rate:.4%}")
    print(f"数量是否达标: {'YES' if total >= args.min_total else 'NO'}")
    print(f"重复率是否 < 1%: {'YES' if final_dup_rate < 0.01 else 'NO'}")
    print(f"空值率是否 < 1%: {'YES' if final_null_rate < 0.01 else 'NO'}")
    print("=" * 60)

    pack_files(zip_out, [news_out, weibo_out, final_out])
    print(f"ZIP written: {zip_out}")


if __name__ == "__main__":
    main()
