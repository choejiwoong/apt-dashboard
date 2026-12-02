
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
