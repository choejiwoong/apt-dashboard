from urllib.parse import unquote
import os, requests, datetime as dt, statistics, json
from zoneinfo import ZoneInfo
from collections import defaultdict
from pathlib import Path
now=dt.datetime.now(ZoneInfo('Asia/Seoul')).date()
config=json.load(open('apartments.json',encoding='utf-8'))
months=[f'{(now.year*12+now.month-1-i)//12:04d}{(now.year*12+now.month-1-i)%12+1:02d}' for i in range(12)]
rows=defaultdict(list)
for code in sorted({a['code'] for a in config}):
 for month in months:
  page=1
  while True:
   r=requests.get('https://apis.data.go.kr/1613000/RTMSDataSvcAptTradeDev/getRTMSDataSvcAptTradeDev',params={'serviceKey':unquote(os.environ['MOLIT_KEY'].strip()),'LAWD_CD':code,'DEAL_YMD':month,'pageNo':page,'numOfRows':1000},timeout=60); r.raise_for_status()
   import xml.etree.ElementTree as ET
   root=ET.fromstring(r.content)
   if root.findtext('.//resultCode') not in ('00','000','0'): raise RuntimeError('API error: '+str(root.findtext('.//resultMsg')))
   for item in root.findall('.//item'):
    d={c.tag:(c.text or '').strip() for c in item}; d['code']=code; rows[code].append(d)
   if page*1000>=int(root.findtext('.//totalCount') or 0): break
   page+=1

catalog = defaultdict(set)

for code, items in rows.items():
    for d in items:
        identity = (
            code,
            d.get('umdNm', ''),
            d.get('aptNm', ''),
            d.get('aptSeq', ''),
            d.get('jibun', '')
        )
        catalog[identity].add(d.get('excluUseAr', ''))

lines = []

for identity, areas in sorted(catalog.items()):
    lines.append(
        ' | '.join(identity)
        + ' | ' + ', '.join(sorted(areas))
    )

Path("data").mkdir(exist_ok=True)

Path("data/catalog.txt").write_text(
    "\n".join(lines), encoding="utf-8"
)

out=[f'국토교통부 API 조회일: {now}; 조회월: {months[-1]}~{months[0]}; 금액 단위 만원']
for a in config:
 for size in a['sizes']:
  matched=[]; cancelled=[]
  for d in rows[a['code']]:
   if d.get('aptNm','').replace(' ','') not in [n.replace(' ','') for n in a['names']]: continue
   if not size<=float(d['excluUseAr'])<size+1: continue
   date=dt.date(int(d['dealYear']),int(d['dealMonth']),int(d['dealDay']))
   record=(date,int(d['dealAmount'].replace(',','')),int(d['floor']),d.get('aptDong',''),d.get('cdealDay',''))
   (cancelled if d.get('cdealDay','') not in ('','-') or d.get('cdealType','')=='O' else matched).append(record)
  recent=[x for x in matched if (now-x[0]).days<=90]
  out.append(f'\n{a["label"]} {size}㎡: 12개월 {len(matched)}건, 90일 {len(recent)}건, 90일 중위가격 {statistics.median([x[1] for x in recent]) if recent else "없음"}, 12개월 최고가 {max([x[1] for x in matched],default="없음")}, 해제 {len(cancelled)}건')
  for x in sorted(matched,reverse=True): out.append(f'{x[0]} | {x[1]} | {x[2]}층 | {x[3]}동')
  for x in sorted(cancelled,reverse=True): out.append(f'해제 | {x[0]} | {x[1]} | {x[2]}층 | 해제일 {x[4]}')

from pathlib import Path
Path("data").mkdir(exist_ok=True)
Path("data/latest.txt").write_text("\n".join(out), encoding="utf-8")
