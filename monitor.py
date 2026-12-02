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

session.mount(
    "https://",
    HTTPAdapter(max_retries=retry)
)


# ==========================================
# 3. 공통 API 수집 함수
# ==========================================

def fetch_month(url, key, code, month, kind):

    results = []
    page = 1

    while True:

        print(
            f"[{kind}] {code} / {month} / page {page}",
            flush=True
        )

        try:

            response = session.get(
                url,
                params={
                    "serviceKey": key,
                    "LAWD_CD": code,
                    "DEAL_YMD": month,
                    "pageNo": page,
                    "numOfRows": PAGE_SIZE
                },
                timeout=(30, 120)
            )

            response.raise_for_status()

        except requests.RequestException as e:

            status = (
                e.response.status_code
                if e.response is not None
                else "응답 없음"
            )

            raise RuntimeError(
                f"{kind} API 요청 실패: "
                f"{code} {month}, HTTP={status}, "
                f"{type(e).__name__}"
            ) from None

        try:
            root = ET.fromstring(response.content)

        except ET.ParseError:
            raise RuntimeError(
                f"{kind} XML 해석 실패: {code} {month}"
            ) from None

        result_code = root.findtext(".//resultCode")

        if result_code not in ("00", "000", "0"):

            raise RuntimeError(
                f"{kind} API 오류: "
                f"코드={result_code}, "
                f"지역={code}, 계약월={month}"
            )

        items = root.findall(".//item")
        total_raw = root.findtext(".//totalCount")

        if total_raw is None:
            raise RuntimeError("totalCount 필드 누락")

        total = int(total_raw)

        for item in items:

            d = {
                c.tag: (c.text or "").strip()
                for c in item
            }

            d["code"] = code
            d["kind"] = kind
            results.append(d)

        time.sleep(REQUEST_INTERVAL)

        if len(results) >= total:
            break

        if not items:
            raise RuntimeError(
                f"페이지 누락: {kind} {code} {month}"
            )

        page += 1

    return results


# ==========================================
# 4. 일반 매매 및 분양권 자료 수집
# ==========================================

sale_rows = defaultdict(list)
presale_rows = defaultdict(list)
cache = data_dir / "cache"
cache.mkdir(exist_ok=True)
changes = []

def save_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(path)

def signature(row):
    return tuple(str(row.get(k, "")) for k in ("code", "kind", "aptSeq", "aptNm", "umdNm", "jibun", "dealYear", "dealMonth", "dealDay", "dealAmount", "floor", "excluUseAr", "aptDong", "cdealType", "cdealDay"))

def collect(kind, code, month, refresh=False):
    path = cache / ("sale" if kind == "일반매매" else "presale") / code / (month + ".json")
    old = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    if old is not None and not refresh:
        return old["rows"]
    url, key = (SALE_URL, API_KEY) if kind == "일반매매" else (PRESALE_URL, PRESALE_KEY)
    rows = fetch_month(url, key, code, month, kind)
    previous = defaultdict(list)
    for row in (old or {}).get("rows", []):
        previous[signature(row)].append(row)
    for row in rows:
        matches = previous[signature(row)]
        row["first_seen"] = matches.pop()["first_seen"] if matches else now.isoformat()
        if not matches and old is not None and row["first_seen"] == now.isoformat():
            # Exact multiset comparison below determines changes, not date alone.
            pass
    if old is not None:
        before = Counter(signature(r) for r in old["rows"])
        after = Counter(signature(r) for r in rows)
        for action, diff in (("new_or_changed", after-before), ("removed_or_changed", before-after)):
            for sig, count in diff.items():
                changes.append({"action":action,"count":count,"observed":now.isoformat(),"fields":list(sig)})
    save_json(path, {"checked":now.isoformat(),"rows":rows})
    return rows

# Refresh 3 calendar months daily; refresh the other 9 on the first day.
for kind, source in (("일반매매",sale_rows),("분양권",presale_rows)):
    for code in sorted(BUSAN_CODES):
        for i, month in enumerate(months):
            source[code].extend(collect(kind, code, month, i < 3 or now.day == 1))

# Bounded historical backfill, oldest missing months first, all Busan sales.
# Each successful daily run commits its progress; no claim of complete history until coverage is full.
start = 2006 * 12
end = int(months[-1][:4])*12 + int(months[-1][4:])-1
budget = int(os.environ.get("HISTORY_BUDGET", "64"))
for index in range(start, end):
    month = f"{index//12:04d}{index%12+1:02d}"
    for code in sorted(BUSAN_CODES):
        path = cache / "sale" / code / (month + ".json")
        if not path.exists() and budget > 0:
            collect("일반매매", code, month)
            budget -= 1
    if budget <= 0:
        break

# Per-district compact historical peak index for arbitrary apartment/area selections.
for code in sorted(BUSAN_CODES):
    peaks = {}
    covered = []
    for path in sorted((cache / "sale" / code).glob("*.json")):
        covered.append(path.stem)
        for row in json.loads(path.read_text(encoding="utf-8"))["rows"]:
            if row.get("cdealDay", "") not in ("", "-") or row.get("cdealType", "").upper() in ("O", "Y"):
                continue
            try:
                area = int(float(row["excluUseAr"]))
                amount = int(re.sub(r"[\s,]", "", row["dealAmount"]))
            except (KeyError, ValueError):
                continue
            identity = (row.get("aptSeq", ""), row.get("aptNm", ""), row.get("umdNm", ""), row.get("jibun", ""), area)
            if identity not in peaks or amount > peaks[identity]["peak"]:
                peaks[identity] = {"aptSeq":identity[0],"name":identity[1],"dong":identity[2],"jibun":identity[3],"size":area,"peak":amount,"month":path.stem}
    expected = [f"{i//12:04d}{i%12+1:02d}" for i in range(start, now.year*12+now.month)]
    missing = sorted(set(expected)-set(covered))
    save_json(data_dir / "history" / (code+".json"), {"updated":now.isoformat(),"covered_months":covered,"missing_months":missing,"complete":not missing,"peaks":list(peaks.values())})

save_json(data_dir / "new_trades.json", {"updated":now.isoformat(),"note":"Snapshot multiset changes; initial collection is not a new report. Changes may be corrections, not unique contract IDs.","fields":["code","kind","aptSeq","aptNm","umdNm","jibun","dealYear","dealMonth","dealDay","dealAmount","floor","excluUseAr","aptDong","cdealType","cdealDay"],"changes":changes})

# Compact district snapshots for arbitrary watchlist queries, including all areas.
for kind, source in (("sale",sale_rows),("presale",presale_rows)):
    for code, rows in source.items():
        fields = ("aptSeq","aptNm","umdNm","jibun","dealYear","dealMonth","dealDay","dealAmount","floor","excluUseAr","aptDong","cdealType","cdealDay","first_seen")
        save_json(data_dir / "districts" / kind / (code+".json"), {"updated":now.isoformat(),"code":code,"kind":kind,"months":months,"fields":fields,"rows":[[r.get(k, "") for k in fields] for r in rows]})

# ==========================================
# 5. 공식 단지 목록 생성
# ==========================================

def make_catalog(source):

    catalog = defaultdict(set)

    for code, items in source.items():

        for d in items:

            identity = (
                code,
                d.get("umdNm", ""),
                d.get("aptNm", ""),
                d.get("aptSeq", ""),
                d.get("jibun", "")
            )

            catalog[identity].add(
                d.get("excluUseAr", "")
            )

    lines = [
        f"조회일: {now}",
        f"조회 기간: {months[-1]} ~ {months[0]}",
        "지역코드 | 법정동 | 공식 단지명 | 단지번호 | 지번 | 전용면적"
    ]

    for identity, areas in sorted(catalog.items()):

        lines.append(
            " | ".join(identity)
            + " | "
            + ", ".join(sorted(areas))
        )

    return "\n".join(lines)


# ==========================================
# 6. 거래 데이터 매칭
# ==========================================

def normalize_name(name):

    return re.sub(
        r"\s+", "", str(name)
    ).casefold()


def match_apartment(d, a, kind):

    if str(d.get("code")) != str(a["code"]):
        return False

    apt_seq = str(a.get("aptSeq", "")).strip()

    if kind == "일반매매" and apt_seq:

        if d.get("aptSeq", "") != apt_seq:
            return False

    else:

        names = {
            normalize_name(n)
            for n in a["names"]
        }

        if normalize_name(d.get("aptNm", "")) not in names:
            return False

    if a.get("umdNm"):

        if normalize_name(d.get("umdNm", "")) != normalize_name(a["umdNm"]):
            return False

    # 분양권의 지번은 준공 전후 달라질 수 있음
    if kind == "일반매매" and a.get("jibun"):

        if d.get("jibun", "") != str(a["jibun"]):
            return False

    return True


def match_area(area, size):

    return size <= area < size + 1


def parse_record(d):

    date = dt.date(
        int(d["dealYear"]),
        int(d["dealMonth"]),
        int(d["dealDay"])
    )

    amount = int(
        re.sub(r"[\s,]", "", d["dealAmount"])
    )

    cancelled = (
        d.get("cdealDay", "") not in ("", "-")
        or d.get("cdealType", "").upper() in ("O", "Y")
    )

    floor_text = d.get("floor", "").strip()

    return {
        "date": date.isoformat(),
        "amount": amount,
        "floor": int(floor_text) if floor_text else None,
        "dong": d.get("aptDong", ""),
        "area": float(d["excluUseAr"]),
        "cancelled": cancelled,
        "cancel_date": d.get("cdealDay", ""),
        "right_type": d.get("dealType", ""),
        "first_seen": d.get("first_seen", ""),
        "apt_name": d.get("aptNm", "")
    }


# ==========================================
# 7. 가격 및 거래량 분석
# ==========================================

def recent_records(records, days):

    return [
        r for r in records
        if 0 <= (
            now - dt.date.fromisoformat(r["date"])
        ).days < days
    ]


def median_price(records):

    if not records:
        return None

    return statistics.median(
        r["amount"] for r in records
    )


def analyze(a, size, source, kind):

    name_matches = [
        d for d in source[str(a["code"])]
        if match_apartment(d, a, kind)
    ]

    normal = []
    cancelled = []

    for d in name_matches:

        area = float(d["excluUseAr"])

        if not match_area(area, size):
            continue

        r = parse_record(d)

        if r["cancelled"]:
            cancelled.append(r)
        else:
            normal.append(r)

    normal.sort(
        key=lambda r: (r["date"], r["amount"]),
        reverse=True
    )

    cancelled.sort(
        key=lambda r: r["date"],
        reverse=True
    )

    recent30 = recent_records(normal, 30)
    recent90 = recent_records(normal, 90)

    high_floor = [
        r for r in normal
        if r["floor"] is not None
        and r["floor"] >= HIGH_FLOOR
    ]

    monthly = defaultdict(list)

    for r in normal:
        monthly[r["date"][:7]].append(r)

    if not name_matches:
        status = "단지명 매칭 없음 또는 거래 없음"

    elif not normal and not cancelled:
        status = "해당 면적 거래 없음"

    else:
        status = "거래 확인"

    return {
        "label": a["label"],
        "code": str(a["code"]),
        "size": size,
        "kind": kind,
        "status": status,
        "count_12m": len(normal),
        "count_30d": len(recent30),
        "count_90d": len(recent90),
        "median_30d": median_price(recent30),
        "median_90d": median_price(recent90),
        "peak_12m": max(
            (r["amount"] for r in normal),
            default=None
        ),
        "latest_trade": normal[0] if normal else None,
        "high_floor_count": len(high_floor),
        "high_floor_median_90d": median_price(
            recent_records(high_floor, 90)
        ),
        "monthly": {
            month: {
                "count": len(records),
                "median": median_price(records)
            }
            for month, records in sorted(monthly.items())
        },
        "cancelled_count": len(cancelled),
        "overlap_suspected_count": sum((r["date"],r["amount"],r["floor"],r["area"]) in {(c["date"],c["amount"],c["floor"],c["area"]) for c in cancelled} for r in normal),
        "transactions": normal,
        "cancelled_transactions": cancelled
    }


sale_stats = []
presale_stats = []

for a in config:

    for size in a["sizes"]:

        sale_stats.append(
            analyze(
                a, size,
                sale_rows, "일반매매"
            )
        )

        if a.get("presale"):

            presale_stats.append(
                analyze(
                    a, size,
                    presale_rows, "분양권"
                )
            )


# ==========================================
# 8. 수영SK뷰 기준 상대가격 분석
# ==========================================

base = next(
    (
        s for s in sale_stats
        if s["label"] == "수영SK뷰1단지"
        and s["size"] == 59
    ),
    None
)

base_price = base["median_90d"] if base else None

for s in sale_stats:

    price = s["median_90d"]
    peak = s["peak_12m"]

    s["price_gap"] = None
    s["base_price_ratio"] = None
    s["base_vs_target_ratio"] = None
    s["drawdown_from_peak"] = None

    if price is not None and base_price:

        s["price_gap"] = price - base_price

        s["base_price_ratio"] = round(
            price / base_price * 100, 2
        )

        s["base_vs_target_ratio"] = round(
            base_price / price * 100, 2
        )

    if price is not None and peak:

        s["drawdown_from_peak"] = round(
            (price / peak - 1) * 100, 2
        )

purchase_return = (
    round((base_price / PURCHASE_PRICE - 1) * 100, 2)
    if base_price is not None else None
)


# ==========================================
# 9. 텍스트 보고서 생성
# ==========================================

def fmt(value):

    if value is None:
        return "없음"

    return f"{value:,}"


def make_report(stats):

    lines = [
        f"국토교통부 API 조회일: {now}",
        f"조회 기간: {months[-1]} ~ {months[0]}",
        "금액 단위: 만원",
        f"고층 기준: {HIGH_FLOOR}층 이상",
        "최고가는 조회 기간 내 최고가",
        "59㎡ 기준: 59 이상 60 미만"
    ]

    for s in stats:

        lines.extend([
            "",
            "=" * 50,
            f"{s['label']} {s['size']}㎡",
            f"거래 구분: {s['kind']}",
            "=" * 50,
            f"상태: {s['status']}",
            f"12개월 거래: {s['count_12m']}건",
            f"30일 거래량: {s['count_30d']}건",
            f"90일 거래량: {s['count_90d']}건",
            f"30일 중위가격: {fmt(s['median_30d'])}",
            f"90일 중위가격: {fmt(s['median_90d'])}",
            f"12개월 최고가: {fmt(s['peak_12m'])}",
            f"고층 거래: {s['high_floor_count']}건",
            f"고층 90일 중위가격: {fmt(s['high_floor_median_90d'])}",
            f"계약 해제: {s['cancelled_count']}건"
        ])

        if s.get("price_gap") is not None:

            lines.append(
                f"수영SK뷰 대비 가격 격차: "
                f"{fmt(s['price_gap'])}만원"
            )

            lines.append(
                f"수영SK뷰/해당 단지 가격 비율: "
                f"{s['base_vs_target_ratio']}%"
            )

        lines.append("[월별 중위가격]")

        for month, m in s["monthly"].items():

            lines.append(
                f"{month} | "
                f"{fmt(m['median'])} | "
                f"{m['count']}건"
            )

        lines.append("[정상 거래]")

        for r in s["transactions"]:

            dong = r["dong"]

            if dong and dong != "-" and not dong.endswith("동"):
                dong += "동"

            lines.append(
                f"{r['date']} | {fmt(r['amount'])} | "
                f"{r['floor']}층 | {dong} | "
                f"{r['area']}㎡"
            )

        lines.append("[계약 해제]")

        for r in s["cancelled_transactions"]:

            lines.append(
                f"해제 | {r['date']} | "
                f"{fmt(r['amount'])} | "
                f"{r['floor']}층 | "
                f"해제일 {r['cancel_date']}"
            )

    return "\n".join(lines)


# ==========================================
# 10. 데이터 저장
# ==========================================

summary = {
    "updated": now.isoformat(),
    "period_start_month": months[-1],
    "period_end_month": months[0],
    "unit": "만원",
    "reference": {
        "label": "수영SK뷰1단지",
        "purchase_price": PURCHASE_PRICE,
        "median_90d": base_price,
        "estimated_purchase_return_pct": purchase_return
    },
    "sales": sale_stats,
    "presales": presale_stats
}

outputs = {
    "catalog.txt": make_catalog(sale_rows),
    "catalog_presale.txt": make_catalog(presale_rows),
    "latest.txt": make_report(sale_stats),
    "presale.txt": make_report(presale_stats),
    "summary.json": json.dumps(
        summary,
        ensure_ascii=False,
        indent=2
    )
}

# 모든 API 수집 및 분석 성공 이후 임시 파일 생성
for filename, content in outputs.items():

    (data_dir / (filename + ".tmp")).write_text(
        content,
        encoding="utf-8"
    )


# 부산 전체 실거래 원본 CSV 생성

all_rows = [
    d
    for source in (sale_rows, presale_rows)
    for items in source.values()
    for d in items
]

fieldnames = sorted({
    k
    for d in all_rows
    for k in d.keys()
})

csv_tmp = data_dir / "transactions.csv.tmp"

with open(
    csv_tmp,
    "w",
    encoding="utf-8-sig",
    newline=""
) as f:

    writer = csv.DictWriter(
        f,
        fieldnames=fieldnames or ["code", "kind"]
    )

    writer.writeheader()
    writer.writerows(all_rows)


# 모든 임시 파일 생성 성공 후 최종 파일 교체

for filename in outputs:

    (data_dir / (filename + ".tmp")).replace(
        data_dir / filename
    )

csv_tmp.replace(data_dir / "transactions.csv")

print("=" * 50)
print("데이터 수집 완료")
print(f"조회일: {now}")
print(f"일반매매: {sum(map(len, sale_rows.values()))}건")
print(f"분양권: {sum(map(len, presale_rows.values()))}건")
print(f"수영SK뷰 90일 중위가격: {base_price}")
print("모든 데이터 저장 완료")
print("=" * 50)
