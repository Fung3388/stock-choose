import os
import re
from datetime import datetime, timedelta, timezone
import pandas as pd
import requests

# 設定台灣時間 (UTC+8)
TW_TZ = timezone(timedelta(hours=8))
NOW_TW = datetime.now(TW_TZ)
TODAY_STR = NOW_TW.strftime("%Y-%m-%d")

HISTORY_FILE = "market_history.csv"
REPORT_FILE = "README.md"  # 直接輸出到首頁方便手機/網頁檢視

TWSE_URL = "https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL"
TPEX_URL = "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes"


def clean_num(val):
    if val is None:
        return None
    s = str(val).replace(",", "").strip()
    if s in ("", "--", "---", "N/A", "除息", "除權"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def fetch_twse():
    resp = requests.get(TWSE_URL, timeout=30)
    resp.raise_for_status()
    rows = []
    excluded = 0
    for item in resp.json():
        code = str(item.get("Code", "")).strip()
        name = str(item.get("Name", "")).strip()
        # 僅保留上市普通股（4碼純數字，排除00開頭ETF、權證、特別股等）
        if not re.match(r"^[1-9]\d{3}$", code):
            excluded += 1
            continue
        close_p = clean_num(item.get("ClosingPrice"))
        change_p = clean_num(item.get("Change"))
        vol_shares = clean_num(item.get("TradeVolume"))  # TWSE 單位為「股」
        if close_p is None or vol_shares is None or vol_shares <= 0:
            excluded += 1
            continue
        rows.append({
            "market": "上市",
            "code": code,
            "name": name,
            "close": close_p,
            "change": change_p if change_p is not None else 0.0,
            "vol_lots": round(vol_shares / 1000.0, 2),  # 換算為「張」
        })
    return pd.DataFrame(rows), excluded


def fetch_tpex():
    resp = requests.get(TPEX_URL, timeout=30)
    resp.raise_for_status()
    rows = []
    excluded = 0
    for item in resp.json():
        code = str(item.get("SecuritiesCompanyCode", "")).strip()
        name = str(item.get("CompanyName", "")).strip()
        # 僅保留上櫃普通股（4碼純數字）
        if not re.match(r"^[1-9]\d{3}$", code):
            excluded += 1
            continue
        close_p = clean_num(item.get("Close"))
        change_p = clean_num(item.get("Change"))
        vol_shares = clean_num(item.get("TradingShares"))  # TPEx OpenAPI 單位為「股」
        if close_p is None or vol_shares is None or vol_shares <= 0:
            excluded += 1
            continue
        rows.append({
            "market": "上櫃",
            "code": code,
            "name": name,
            "close": close_p,
            "change": change_p if change_p is not None else 0.0,
            "vol_lots": round(vol_shares / 1000.0, 2),  # 換算為「張」
        })
    return pd.DataFrame(rows), excluded


def run():
    twse_df, twse_ex = fetch_twse()
    tpex_df, tpex_ex = fetch_tpex()
    today_df = pd.concat([twse_df, tpex_df], ignore_index=True)

    # 若為非交易日（API 無資料或與最後交易日重複），讀取舊資料處理
    if today_df.empty:
        print("今日無新交易資料（可能為休市日）。")
        return

    today_df["date"] = TODAY_STR

    # 讀取或初始化歷史資料庫
    if os.path.exists(HISTORY_FILE):
        hist_df = pd.read_csv(HISTORY_FILE, dtype={"code": str})
        # 移除同日重複資料（方便當日多次測試覆蓋）
        hist_df = hist_df[hist_df["date"] != TODAY_STR]
        hist_df = pd.concat([hist_df, today_df], ignore_index=True)
    else:
        hist_df = today_df.copy()

    # 僅保留最近 30 個交易日以控制檔案大小
    recent_dates = sorted(hist_df["date"].unique())[-30:]
    hist_df = hist_df[hist_df["date"].isin(recent_dates)]
    hist_df.to_csv(HISTORY_FILE, index=False, encoding="utf-8-sig")

    latest_date = recent_dates[-1]
    total_scanned = len(today_df)
    total_excluded = twse_ex + tpex_ex

    # 檢查是否已累積滿 20 個交易日
    if len(recent_dates) < 20:
        msg = (
            f"### {latest_date} 台股上市櫃量價初篩（歷史資料累積中）\n\n"
            f"- **資料擷取時間：** {NOW_TW.strftime('%Y-%m-%d %H:%M:%S')} (CST)\n"
            f"- **目前已累積交易日數：** {len(recent_dates)} / 20 天（需滿 20 個交易日方可精算 20MA）\n"
            f"- **今日有效普通股掃描檔數：** {total_scanned} 檔（排除非普通股/停牌共 {total_excluded} 檔）\n"
        )
        with open(REPORT_FILE, "w", encoding="utf-8") as f:
            f.write(msg)
        print(msg)
        return

    # 逐檔計算 20MA 與量增條件
    results = []
    insufficient_20d = 0
    for code, grp in hist_df.groupby("code"):
        grp = grp.sort_values("date")
        if grp.iloc[-1]["date"] != latest_date or len(grp) < 20:
            insufficient_20d += 1
            continue

        last_20 = grp.tail(20)
        today_row = last_20.iloc[-1]
        prev_row = last_20.iloc[-2]

        vol_today = today_row["vol_lots"]
        vol_prev = prev_row["vol_lots"]
        close_today = today_row["close"]
        ma20 = last_20["close"].mean()

        # 條件 1：當日量嚴格大於前一日量；條件 2：收盤價高於 20MA
        if vol_today > vol_prev and vol_prev > 0 and close_today > ma20:
            vol_inc_pct = (vol_today / vol_prev - 1) * 100
            above_ma20_pct = (close_today / ma20 - 1) * 100
            prev_close = close_today - today_row["change"]
            chg_pct = (today_row["change"] / prev_close * 100) if prev_close > 0 else 0.0

            results.append({
                "代號": code,
                "名稱": today_row["name"],
                "市場": today_row["market"],
                "收盤價": round(close_today, 2),
                "漲跌幅(%)": round(chg_pct, 2),
                "當日量(張)": int(round(vol_today)),
                "前日量(張)": int(round(vol_prev)),
                "量增幅(%)": round(vol_inc_pct, 2),
                "20MA": round(ma20, 2),
                "高於20MA(%)": round(above_ma20_pct, 2),
            })

    res_df = pd.DataFrame(results)
    matched_count = len(res_df)
    if not res_df.empty:
        res_df = res_df.sort_values(by="當日量(張)", ascending=False).head(50)

    # 輸出 Markdown 報告
    lines = [
        f"## {latest_date} 台股上市櫃全市場量價初篩報告（前 {len(res_df)} 檔）\n",
        f"- **交易日期：** {latest_date}",
        f"- **資料擷取時間：** {NOW_TW.strftime('%Y-%m-%d %H:%M:%S')} (CST)",
        f"- **上市資料來源：** [TWSE OpenAPI]({TWSE_URL})",
        f"- **上櫃資料來源：** [TPEx OpenAPI]({TPEX_URL})",
        f"- **實際有效掃描檔數：** {total_scanned - insufficient_20d} 檔（排除非普通股/停牌 {total_excluded} 檔，未滿20日資料 {insufficient_20d} 檔）",
        f"- **全市場符合條件總檔數：** {matched_count} 檔（以下按當日成交量由大到小列出前 50 檔）\n",
    ]

    if res_df.empty:
        lines.append("> 今日全市場符合條件標的為 0 檔。\n")
    else:
        lines.append(res_df.to_markdown(index=False))
        lines.append("")

    lines.append(
        "\n> **風險提示：** 本表為純技術面量價條件初篩（當日量 > 前日量且收盤價 > 20MA），"
        "不代表買進建議。操作前請另行檢查基本面、流動性與消息面風險，避免追高並嚴格遵守資金控管。"
    )

    with open(REPORT_FILE, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print("篩選完成，已更新 README.md")


if __name__ == "__main__":
    run()
