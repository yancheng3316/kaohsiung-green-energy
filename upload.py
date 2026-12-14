import urllib.request
import urllib.error
import urllib.parse
import json
import time
import os
import sys
import traceback
from datetime import datetime, timezone, timedelta

# --- 1. 從環境變數 (GitHub Secrets) 讀取金鑰與設定 ---
required_vars = [
    "SOLAREDGE_SITE_ID",
    "SOLAREDGE_CLIENT_ID",
    "SOLAREDGE_CLIENT_SECRET",
    "KEMS_API_KEY",
    "UBID",
]
missing_vars = [name for name in required_vars if not os.environ.get(name)]

if missing_vars:
    print(f"❌ 錯誤：缺少以下 GitHub Secrets 設定：{', '.join(missing_vars)}")
    sys.exit(1)

SOLAREDGE_SITE_ID = os.environ["SOLAREDGE_SITE_ID"].strip()
SOLAREDGE_CLIENT_ID = os.environ["SOLAREDGE_CLIENT_ID"].strip()
SOLAREDGE_CLIENT_SECRET = os.environ["SOLAREDGE_CLIENT_SECRET"].strip()
KEMS_API_KEY = os.environ["KEMS_API_KEY"].strip()
UBID = os.environ["UBID"].strip()

# 若有指定不同的 V2 Token 網址或站點端點，可在 Secrets 或環境變數設定覆蓋
TOKEN_URL = os.environ.get(
    "SOLAREDGE_TOKEN_URL",
    "https://monitoringapi.solaredge.com/v2/oauth2/token",
).strip()
SITE_OVERVIEW_URL = os.environ.get(
    "SOLAREDGE_SITE_URL",
    f"https://monitoringapi.solaredge.com/v2/sites/{SOLAREDGE_SITE_ID}/overview",
).strip()

FCID = "1"
TYPE_D = "FS1"

base_headers = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "application/json",
}


def extract_kw_kwh(data: dict):
    """嘗試擷取目前功率 (kW) 與當日發電量 (kWh)，若欄位不同會提示原始內容。"""
    overview = data.get("overview") if isinstance(data.get("overview"), dict) else data
    if isinstance(overview, dict):
        cur_w = (overview.get("currentPower") or {}).get("power")
        day_wh = (overview.get("lastDayData") or {}).get("energy")
        if cur_w is not None or day_wh is not None:
            kw = round(float(cur_w or 0.0) / 1000.0, 2)
            kwh = round(float(day_wh or 0.0) / 1000.0, 2)
            return kw, kwh
    raise KeyError("回傳 JSON 欄位與預設結構不同，請查看上方印出的原始內容。")


# --- 2. 取得 V2 Access Token 並抓取站點資料 ---
print("正在取得 SolarEdge V2 存取權杖...")
try:
    token_data = urllib.parse.urlencode({
        "grant_type": "client_credentials",
        "client_id": SOLAREDGE_CLIENT_ID,
        "client_secret": SOLAREDGE_CLIENT_SECRET,
        "scope": "SITE_DATA",
    }).encode("utf-8")

    token_req = urllib.request.Request(
        TOKEN_URL,
        data=token_data,
        headers={
            **base_headers,
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )
    with urllib.request.urlopen(token_req, timeout=30) as resp:
        raw_token = resp.read().decode("utf-8", errors="replace")

    token_json = json.loads(raw_token)
    access_token = token_json.get("access_token")
    if not access_token:
        print(f"❌ 無法取得 access_token，原始回應前 500 字：{raw_token[:500]}")
        sys.exit(1)

    print("正在從 SolarEdge V2 讀取發電數據...")
    site_req = urllib.request.Request(
        SITE_OVERVIEW_URL,
        headers={
            **base_headers,
            "Authorization": f"Bearer {access_token}",
        },
    )
    with urllib.request.urlopen(site_req, timeout=30) as resp:
        raw_se = resp.read().decode("utf-8", errors="replace")

    print(f"V2 原始回應前 500 字：{raw_se[:500]}")
    se_data = json.loads(raw_se)
    gen_max_kw, gen_kwh = extract_kw_kwh(se_data)

    tz_taiwan = timezone(timedelta(hours=8))
    now_str = datetime.now(tz_taiwan).strftime("%Y-%m-%d %H:%M:%S")
    print(f"成功取得數據！台灣時間: {now_str}, 當前功率: {gen_max_kw} kW, 當日發電: {gen_kwh} kWh")

except urllib.error.HTTPError as e:
    body = e.read().decode("utf-8", errors="replace")[:500]
    print(f"❌ SolarEdge HTTP 錯誤：狀態碼 {e.code}，原因：{e.reason}，回應內容：{body}")
    sys.exit(1)
except Exception:
    print("❌ 抓取 SolarEdge V2 資料時發生例外：")
    traceback.print_exc()
    sys.exit(1)

# --- 3. 打包資料並傳送至高雄綠能平台 ---
payload = {
    "UBID": UBID,
    "FCID": FCID,
    "DT": now_str,
    "Status": "N",
    "DataType": {
        "Name": "TypeD",
        "Value": TYPE_D,
    },
    "GenkWh": str(gen_kwh),
    "GenMaxkW": str(gen_max_kw),
}

kems_url = f"http://125.227.111.239/KEMSAPI/?Key={KEMS_API_KEY}"
json_data = json.dumps(payload).encode("utf-8")

print("正在傳送數據至高雄綠能平台...")
post_req = urllib.request.Request(
    kems_url,
    data=json_data,
    headers={
        **base_headers,
        "Content-Type": "application/json",
    },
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
