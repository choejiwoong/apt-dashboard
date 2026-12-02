import os
import re
import time
import json
import requests
import statistics
import datetime as dt
import xml.etree.ElementTree as ET

from urllib.parse import unquote
from zoneinfo import ZoneInfo
from collections import defaultdict
from pathlib import Path
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


# ==========================================
# 1. 기본 설정
# ==========================================

API_URL = (
    "https://apis.data.go.kr/1613000/"
    "RTMSDataSvcAptTradeDev/"
    "getRTMSDataSvcAptTradeDev"
)

API_KEY = unquote(
    os.environ["MOLIT_KEY"].strip()
).strip()

if not API_KEY:
    raise RuntimeError("MOLIT_KEY가 비어 있습니다.")

LOOKBACK_MONTHS = 12
REQUEST_INTERVAL = 0.5
PAGE_SIZE = 1000

now = dt.datetime.now(
    ZoneInfo("Asia/Seoul")
).date()

with open("apartments.json", encoding="utf-8") as f:
    config = json.load(f)

months = [
    f"{(now.year * 12 + now.month - 1 - i) // 12:04d}"
    f"{(now.year * 12 + now.month - 1 - i) % 12 + 1:02d}"
    for i in range(LOOKBACK_MONTHS)
]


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
# 3. 국토교통부 실거래가 수집
# ==========================================

rows = defaultdict(list)

# codes = sorted({
#     str(a["code"]) for a in config
# })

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

codes = sorted(BUSAN_CODES.keys())

total_tasks = len(codes) * len(months)
completed = 0

print(f"조회 시작: {now}", flush=True)
print(f"조회 지역: {codes}", flush=True)
print(f"조회 기간: {months[-1]} ~ {months[0]}", flush=True)

for code in codes:

    for month in months:

        page = 1

        while True:

            print(
                f"조회 중: 지역 {code}, "
                f"계약월 {month}, 페이지 {page}",
                flush=True
            )

            try:
                r = session.get(
                    API_URL,
                    params={
                        "serviceKey": API_KEY,
                        "LAWD_CD": code,
                        "DEAL_YMD": month,
                        "pageNo": page,
                        "numOfRows": PAGE_SIZE
                    },
                    timeout=(30, 120)
                )

                r.raise_for_status()

            except requests.RequestException as e:

                status = (
                    e.response.status_code
                    if e.response is not None
                    else "응답 없음"
                )

                raise RuntimeError(
                    f"API 요청 실패: 지역={code}, "
                    f"계약월={month}, 페이지={page}, "
                    f"HTTP={status}, "
                    f"오류={type(e).__name__}"
                ) from None

            try:
                root = ET.fromstring(r.content)

            except ET.ParseError:
                raise RuntimeError(
                    f"XML 응답 해석 실패: {code}, {month}"
                ) from None

            result_code = root.findtext(".//resultCode")

            if result_code not in ("00", "000", "0"):
                raise RuntimeError(
                    f"API 응답 오류: {result_code}, "
                    f"지역={code}, 계약월={month}"
                )

            items = root.findall(".//item")

            for item in items:

                d = {
                    c.tag: (c.text or "").strip()
                    for c in item
                }

                d["code"] = code
                rows[code].append(d)

            total_count = int(
                root.findtext(".//totalCount") or 0
            )

            print(
                f"수집: {len(items)}건 / "
                f"전체 {total_count}건",
                flush=True
            )

            time.sleep(REQUEST_INTERVAL)

            if page * PAGE_SIZE >= total_count:
                break

            if not items:
                raise RuntimeError(
                    "페이지 데이터 누락: "
                    f"{code}, {month}, {page}"
                )

            page += 1

        completed += 1

        print(
            f"진행률: {completed}/{total_tasks} "
            f"({completed / total_tasks * 100:.1f}%)",
            flush=True
        )


# ==========================================
# 4. 공식 아파트 단지명 목록 생성
# ==========================================

catalog = defaultdict(set)

for code, items in rows.items():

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

catalog_lines = [
    f"조회일: {now}",
    f"조회 기간: {months[-1]} ~ {months[0]}",
    "지역코드 | 법정동 | 공식 단지명 | 단지번호 | 지번 | 전용면적"
]

for identity, areas in sorted(catalog.items()):

    catalog_lines.append(
        " | ".join(identity)
        + " | "
        + ", ".join(sorted(areas))
    )


# ==========================================
# 5. 단지명 및 전용면적 매칭
# ==========================================

def normalize_name(name):

    return re.sub(
        r"\s+", "", str(name)
    ).casefold()


def match_apartment(d, a):

    # 단지 고유번호가 설정되면 우선 사용
    apt_seq = str(a.get("aptSeq", "")).strip()

    if apt_seq:
        if d.get("aptSeq", "") != apt_seq:
            return False

    else:
        names = {
            normalize_name(n)
            for n in a["names"]
        }

        if normalize_name(
            d.get("aptNm", "")
        ) not in names:
            return False

    # 법정동 및 지번이 설정된 경우 추가 확인
    if a.get("umdNm"):
        if normalize_name(d.get("umdNm", "")) != normalize_name(a["umdNm"]):
            return False

    if a.get("jibun"):
        if d.get("jibun", "") != str(a["jibun"]):
            return False

    return True


def match_area(area, size):

    # 단지별 면적 검증 전 임시 범위
    return size - 1 <= area < size + 1


def format_dong(dong):

    dong = str(dong).strip()

    if dong in ("", "-"):
        return "동 미공개"

    if dong.endswith("동"):
        return dong

    return dong + "동"


# ==========================================
# 6. 관심 아파트 실거래 분석
# ==========================================

out = [
    f"국토교통부 API 조회일: {now}",
    f"조회월: {months[-1]} ~ {months[0]}",
    "금액 단위: 만원",
    "고층 기준: 20층 이상",
    "거래 유형: 아파트 매매",
    "전용면적: 목표 면적 ±1㎡ 미만",
    "최고가는 조회 기간 내 최고가"
]

for a in config:

    code = str(a["code"])

    name_matches = [
        d for d in rows[code]
        if match_apartment(d, a)
    ]

    for size in a["sizes"]:

        size = float(size)
        matched = []
        cancelled = []

        for d in name_matches:

            try:

                area = float(d["excluUseAr"])

                if not match_area(area, size):
                    continue

                date = dt.date(
                    int(d["dealYear"]),
                    int(d["dealMonth"]),
                    int(d["dealDay"])
                )

                amount = int(
                    d["dealAmount"].replace(",", "")
                )

                floor = int(d["floor"])

            except (ValueError, KeyError):

                raise RuntimeError(
                    f"거래 필드 해석 실패: "
                    f"{a['label']}, {size:g}㎡"
                ) from None

            record = (
                date,
                amount,
                floor,
                d.get("aptDong", ""),
                d.get("cdealDay", ""),
                area
            )

            is_cancelled = (
                d.get("cdealDay", "") not in ("", "-")
                or d.get("cdealType", "") == "O"
            )

            if is_cancelled:
                cancelled.append(record)
            else:
                matched.append(record)

        recent30 = [
            x for x in matched
            if 0 <= (now - x[0]).days < 30
        ]

        recent90 = [
            x for x in matched
            if 0 <= (now - x[0]).days < 90
        ]

        high_floor = [
            x for x in matched
            if x[2] >= 20
        ]

        median90 = (
            statistics.median(
                [x[1] for x in recent90]
            )
            if recent90 else "없음"
        )

        peak = max(
            [x[1] for x in matched],
            default="없음"
        )

        out.append("")
        out.append("=" * 50)
        out.append(f"{a['label']} {size:g}㎡")
        out.append("=" * 50)

        if not name_matches:

            out.append(
                "상태: 조회 기간 내 단지명 매칭 없음 "
                "(명칭 오류 또는 거래 없음)"
            )

        elif not matched and not cancelled:

            out.append(
                "상태: 단지명 일치, 해당 면적 거래 없음"
            )

        else:

            out.append("상태: 거래 데이터 확인")

        out.append(f"12개월 정상 거래: {len(matched)}건")
        out.append(f"30일 거래량: {len(recent30)}건")
        out.append(f"90일 거래량: {len(recent90)}건")
        out.append(f"90일 중위가격: {median90}")
        out.append(f"12개월 최고가: {peak}")
        out.append(f"20층 이상 거래: {len(high_floor)}건")
        out.append(f"계약 해제: {len(cancelled)}건")

        out.append("")
        out.append("[정상 실거래 내역]")

        for x in sorted(matched, reverse=True):

            out.append(
                f"{x[0]} | {x[1]:,} | "
                f"{x[2]}층 | "
                f"{format_dong(x[3])} | "
                f"{x[5]}㎡"
            )

        out.append("")
        out.append("[계약 해제 내역]")

        for x in sorted(cancelled, reverse=True):

            out.append(
                f"해제 | {x[0]} | {x[1]:,} | "
                f"{x[2]}층 | 해제일 {x[4]}"
            )


# ==========================================
# 7. 데이터 저장
# ==========================================

data_dir = Path("data")
data_dir.mkdir(exist_ok=True)

outputs = {
    "catalog.txt": "\n".join(catalog_lines),
    "latest.txt": "\n".join(out)
}

# 전체 수집 및 분석 성공 후 저장
for filename, content in outputs.items():

    target = data_dir / filename
    temporary = data_dir / (filename + ".tmp")

    temporary.write_text(
        content,
        encoding="utf-8"
    )

    temporary.replace(target)

print("=" * 50)
print("데이터 수집 및 저장 완료")
print(f"전체 수집 거래: {sum(map(len, rows.values()))}건")
print(f"공식 단지 목록: {len(catalog)}개")
print("저장 파일: data/latest.txt")
print("저장 파일: data/catalog.txt")
print("=" * 50)
