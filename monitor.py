import os
import re
import csv
import time
import json
import requests
import statistics
import datetime as dt
import xml.etree.ElementTree as ET

from urllib.parse import unquote
from zoneinfo import ZoneInfo
from collections import defaultdict, Counter
from pathlib import Path
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


# ==========================================
# 1. 기본 설정
# ==========================================

BASE_URL = "https://apis.data.go.kr/1613000/"

SALE_URL = (
    BASE_URL
    + "RTMSDataSvcAptTradeDev/getRTMSDataSvcAptTradeDev"
)

PRESALE_URL = (
    BASE_URL
    + "RTMSDataSvcSilvTrade/getRTMSDataSvcSilvTrade"
)

API_KEY = unquote(os.environ["MOLIT_KEY"].strip()).strip()

PRESALE_KEY = unquote(
    os.environ.get("MOLIT_PRESALE_KEY", "").strip()
).strip() or API_KEY

LOOKBACK_MONTHS = 12
PAGE_SIZE = 1000
REQUEST_INTERVAL = 0.5
HIGH_FLOOR = 20
PURCHASE_PRICE = 52700

BUSAN_CODES = {
    "26110": "중구",
    "26140": "서구",
    "26170": "동구",
    "26200": "영도구",
    "26230": "부산진구",
    "26260": "동래구",
    "26290": "남구",
    "26320": "북구",
    "26350": "해운대구",
    "26380": "사하구",
    "26410": "금정구",
    "26440": "강서구",
    "26470": "연제구",
    "26500": "수영구",
    "26530": "사상구",
    "26710": "기장군"
}

now = dt.datetime.now(ZoneInfo("Asia/Seoul")).date()

with open("apartments.json", encoding="utf-8") as f:
    config = json.load(f)

months = [
    f"{(now.year * 12 + now.month - 1 - i) // 12:04d}"
    f"{(now.year * 12 + now.month - 1 - i) % 12 + 1:02d}"
    for i in range(LOOKBACK_MONTHS)
]

data_dir = Path("data")
data_dir.mkdir(exist_ok=True)


# ==========================================
# 2. API 재시도 설정
# ==========================================

session = requests.Session()

retry = Retry(
    total=5,
    connect=5,
    read=5,
    backoff_factor=3,
    status_forcelist=[429, 500, 502, 503, 504],
    allowed_methods=["GET"],
    respect_retry_after_header=True
)
