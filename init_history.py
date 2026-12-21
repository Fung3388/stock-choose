import re
import time
from datetime import datetime, timedelta, timezone
import pandas as pd
import requests

TW_TZ = timezone(timedelta(hours=8))
HISTORY_FILE = "market_history.csv"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    )
}


def clean_num(val):
  if val is None:
    return None
  s = str(val).replace(",", "").strip()
  if s in ("", "--", "---", "N/A", "除息", "除權", "X"):
    return None
  try:
    return float(s)
  except ValueError:
    return None


def fetch_twse_by_date(date_obj):
  """抓取單日上市全市場收盤行情 (TWSE MI_INDEX)"""
  date_str = date_obj.strftime("%Y%m%d")
  url = (
      "https://www.twse.com.tw/exchangeReport/MI_INDEX"
      f"?response=json&date={date_str}&type=ALLBUT0999"
  )
  try:
    resp = requests.get(url, headers=HEADERS, timeout=20)
    data = resp.json()
    if data.get("stat") != "OK":
      return []
  except Exception:
    return []

  target_table = None
  for table in data.get("tables", []):
    if "每日收盤行情" in table.get("title", ""):
      target_table = table
      break
  if not target_table:
    return []

  rows = []
  iso_date = date_obj.strftime("%Y-%m-%d")
  for item in target_table.get("data", []):
    if len(item) < 11:
      continue
    code = str(item[0]).strip()
    name = str(item[1]).strip()
    # 僅保留上市普通股（4碼純數字）
    if not re.match(r"^[1-9]\d{3}$", code):
      continue
    vol_shares = clean_num(item[2])  # 單位：股
    close_p = clean_num(item[8])  # 收盤價
    sign = -1.0 if "-" in str(item[9]) else 1.0
    chg_val = clean_num(item[10])  # 漲跌價差
    if close_p is None or vol_shares is None or vol_shares <= 0:
      continue
    rows.append({
        "date": iso_date,
        "market": "上市",
        "code": code,
        "name": name,
        "close": close_p,
        "change": (chg_val * sign) if chg_val is not None else 0.0,
        "vol_lots": round(vol_shares / 1000.0, 2),
    })
  return rows


def fetch_tpex_by_date(date_obj):
  """抓取單日上櫃全市場收盤行情 (TPEx)"""
  roc_year = date_obj.year - 1911
  roc_date = f"{roc_year}/{date_obj.strftime('%m/%d')}"
  url = (
      "https://www.tpex.org.tw/web/stock/aftertrading/daily_close_quotes/"
      f"stk_quote_result.php?l=zh-tw&d={roc_date}&o=json"
  )
  try:
    resp = requests.get(url, headers=HEADERS, timeout=20)
    data = resp.json()
    aa_data = data.get("tables", [{}])[0].get("data", [])
    if not aa_data:
      aa_data = data.get("aaData", [])
    if not aa_data:
      return []
  except Exception:
    return []

  rows = []
  iso_date = date_obj.strftime("%Y-%m-%d")
  for item in aa_data:
    if len(item) < 9:
      continue
    code = str(item[0]).strip()
    name = str(item[1]).strip()
    # 僅保留上櫃普通股（4碼純數字）
    if not re.match(r"^[1-9]\d{3}$", code):
      continue
    close_p = clean_num(item[2])  # 收盤價
    chg_val = clean_num(item[3])  # 漲跌
    vol_shares = clean_num(item[8])  # 單位：股
    if close_p is None or vol_shares is None or vol_shares <= 0:
      continue
    rows.append({
        "date": iso_date,
        "market": "上櫃",
        "code": code,
        "name": name,
        "close": close_p,
        "change": chg_val if chg_val is not None else 0.0,
        "vol_lots": round(vol_shares / 1000.0, 2),
    })
  return rows


def main():
  now_tw = datetime.now(TW_TZ)
  all_rows = []
  valid_days = 0
  target_days = 22  # 抓滿 22 個有效交易日，確保超過 20MA 需求

  print(f"開始回溯抓取最近 {target_days} 個交易日之上市櫃全市場行情...")

  for i in range(45):
    if valid_days >= target_days:
      break
    d = now_tw - timedelta(days=i)
    if d.weekday() >= 5:  # 跳過六日
      continue

    twse_rows = fetch_twse_by_date(d)
    if not twse_rows:
      print(f"[{d.strftime('%Y-%m-%d')}] 休市或無資料，略過。")
      time.sleep(1.5)
      continue

    tpex_rows = fetch_tpex_by_date(d)
    all_rows.extend(twse_rows)
    all_rows.extend(tpex_rows)
    valid_days += 1
    print(
        f"[{d.strftime('%Y-%m-%d')}] 抓取成功！上市 {len(twse_rows)} 檔 / "
        f"上櫃 {len(tpex_rows)} 檔（進度：{valid_days}/{target_days}）"
    )
    time.sleep(3)  # 避免對官方伺服器造成過大負擔

  if not all_rows:
    print("未取得任何歷史資料，請稍後再試。")
    return

  df = pd.DataFrame(all_rows)
  df = df.sort_values(["date", "code"]).reset_index(drop=True)
  df.to_csv(HISTORY_FILE, index=False, encoding="utf-8-sig")
  print(
      f"\n完成！已寫入 {HISTORY_FILE}，共 {valid_days} 個交易日、{len(df)}"
      " 筆紀錄。"
  )


if __name__ == "__main__":
  main()
