import urllib.request
import urllib.error
import json
import time
import os
import sys
import traceback
from datetime import datetime, timezone, timedelta

# --- 1. 從環境變數 (GitHub Secrets) 讀取金鑰與設定 ---
required_vars = ["SOLAREDGE_SITE_ID", "SOLAREDGE_API_KEY", "KEMS_API_KEY", "UBID"]
missing_vars = [name for name in required_vars if not os.environ.get(name)]

if missing_vars:
    print(f"❌ 錯誤：缺少以下 GitHub Secrets 設定：{', '.join(missing_vars)}")
    sys.exit(1)

SOLAREDGE_SITE_ID = os.environ.get("SOLAREDGE_SITE_ID").strip()
SOLAREDGE_API_KEY = os.environ.get("SOLAREDGE_API_KEY").strip()
KEMS_API_KEY = os.environ.get("KEMS_API_KEY").strip()
UBID = os.environ.get("UBID").strip()
FCID = "1"
TYPE_D = "FS1"

headers = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
}

# --- 2. 從 SolarEdge 抓取最新資料 ---
print("正在從 SolarEdge 讀取發電數據...")
se_url = f"https://monitoringapi.solaredge.com/site/{SOLAREDGE_SITE_ID}/overview?api_key={SOLAREDGE_API_KEY}"

try:
    req = urllib.request.Request(se_url, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as response:
        raw_se = response.read().decode("utf-8", errors="replace")

    se_data = json.loads(raw_se)
    overview = se_data.get("overview")
    if not isinstance(overview, dict):
        print(f"❌ SolarEdge 回傳格式異常，缺少 overview 欄位。原始內容前 500 字：{raw_se[:500]}")
        sys.exit(1)

    current_power_w = (overview.get("currentPower") or {}).get("power", 0.0)
    last_day_data = (overview.get("lastDayData") or {}).get("energy", 0.0)

    gen_max_kw = round(float(current_power_w) / 1000.0, 2)
    gen_kwh = round(float(last_day_data) / 1000.0, 2)

    tz_taiwan = timezone(timedelta(hours=8))
    now_str = datetime.now(tz_taiwan).strftime("%Y-%m-%d %H:%M:%S")
    print(f"成功取得數據！台灣時間: {now_str}, 當前功率: {gen_max_kw} kW, 當日發電: {gen_kwh} kWh")

except urllib.error.HTTPError as e:
    body = e.read().decode("utf-8", errors="replace")[:500]
    print(f"❌ SolarEdge HTTP 錯誤：狀態碼 {e.code}，原因：{e.reason}，回應內容：{body}")
    sys.exit(1)
except Exception as e:
    print("❌ 抓取 SolarEdge 資料時發生例外：")
    traceback.print_exc()
    sys.exit(1)

# --- 3. 打包資料準備傳送到高雄綠能平台 ---
payload = {
    "UBID": UBID,
    "FCID": FCID,
    "DT": now_str,
    "Status": "N",
    "DataType": {
        "Name": "TypeD",
        "Value": TYPE_D
    },
    "GenkWh": str(gen_kwh),
    "GenMaxkW": str(gen_max_kw)
}

kems_url = f"http://125.227.111.239/KEMSAPI/?Key={KEMS_API_KEY}"
json_data = json.dumps(payload).encode("utf-8")

print("正在傳送數據至高雄綠能平台...")
post_headers = headers.copy()
post_headers["Content-Type"] = "application/json"

post_req = urllib.request.Request(
    kems_url,
    data=json_data,
    headers=post_headers
)

# --- 4. 傳送資料（含 3 次自動重試機制） ---
MAX_RETRIES = 3
RETRY_DELAY = 5
sent_ok = False

for attempt in range(1, MAX_RETRIES + 1):
    try:
        with urllib.request.urlopen(post_req, timeout=30) as post_response:
            res_code = post_response.getcode()
            res_body = post_response.read().decode("utf-8", errors="replace")
            print(f"綠能平台回應狀態碼: {res_code}")
            print(f"綠能平台回應內容: {res_body}")
            print("\n=== 傳送完成！ ===")
            sent_ok = True
            break
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")[:300]
        print(f"⚠️ 第 {attempt} 次傳送失敗 (HTTP {e.code} {e.reason}: {body})")
    except Exception as e:
        print(f"⚠️ 第 {attempt} 次傳送失敗 (原因: {type(e).__name__}: {e})")

    if attempt < MAX_RETRIES:
        print(f"等待 {RETRY_DELAY} 秒後進行第 {attempt + 1} 次重試...")
        time.sleep(RETRY_DELAY)

if not sent_ok:
    print("❌ 已達到最大重試次數 (3次)，高雄綠能平台傳送失敗。")
    sys.exit(1)
