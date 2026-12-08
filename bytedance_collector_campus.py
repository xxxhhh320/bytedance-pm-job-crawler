import json
import math
import re
import time
import hashlib
from datetime import datetime, timezone, timedelta
from pathlib import Path
from uuid import uuid4
from urllib.parse import urlencode
from playwright.sync_api import sync_playwright

TZ = timezone(timedelta(hours=8))
def now():
    return datetime.now(TZ).isoformat(timespec='seconds')

BASE = Path(__file__).resolve().parent
BATCH = datetime.now(TZ).strftime('%Y%m%d_%H%M%S') + '_' + uuid4().hex[:8]
OUT = BASE / 'bytedance_collection' / BATCH
OUT.mkdir(parents=True, exist_ok=False)
RAW = OUT / 'raw_responses'
TXT = OUT / 'jobs_txt'
RAW.mkdir(); TXT.mkdir()
SIZE = 10
EXPECTED = 145
CATEGORY = '6704215864591255820'
PROJECTS = [
    '7621018151002507573',
    '7649336829398468869',
    '7624064258157889845',
]

def save(path, data):
    with path.open('xb') as f:
        f.write(data)
    if path.read_bytes() != data:
        raise RuntimeError(f'文件读写不一致: {path}')

def save_json(path, obj):
    save(path, json.dumps(obj, ensure_ascii=False, indent=2).encode('utf-8'))
    if json.loads(path.read_bytes()) != obj:
        raise RuntimeError(f'JSON核验失败: {path}')

def log(msg):
    line = f'{now()} {msg}'
    print(line, flush=True)
    with (OUT/'run.log').open('a', encoding='utf-8') as f:
        f.write(line+'\n')

def url_for(n):
    return 'https://jobs.bytedance.com/campus/position?' + urlencode(dict(keywords='',category=CATEGORY,location='',project=','.join(PROJECTS),type='',job_hot_flag='',current=n,limit=SIZE,functionCategory='',tag=''))

def name(v):
    if isinstance(v, dict):
        return name(v.get('zh_cn') or v.get('name'))
    return v if isinstance(v,str) else ''

def format_job(record):
    j = record['job']
    cities = [name(c) for c in j.get('city_list') or []]
    cities = [c for c in cities if c] or [name(j.get('city_info'))]
    cat = j.get('job_category') or {}
    published = j.get('publish_time')
    try:
        published = datetime.fromtimestamp(int(published)/1000,TZ).isoformat(timespec='seconds')
    except (ValueError,TypeError,OverflowError,OSError):
        published = '未提供或无法解析'
    return '\n'.join([
        '='*60, '企业名称：字节跳动', '岗位名称：'+name(j.get('title')),
        '岗位ID：'+j['id'], '职位编号：'+name(j.get('code')),
        '工作地点：'+'、'.join(cities),
        '岗位类别：'+' - '.join(filter(None,[name(cat.get('parent')),name(cat)])),
        '招聘类型：'+name(j.get('recruit_type')), '招聘项目：'+name(j.get('job_subject')),
        '发布时间：'+published, '采集时间：'+record['collected_at'],
        '来源页面：'+record['source_url'], '原始响应：'+record['raw_file'],
        '', '【职位描述】', '', j.get('description') or '', '',
        '【职位要求】', '', j.get('requirement') or '', ''])

records = []
pages = []
errors = []
seen = set()
total = None
started = now()
try:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        try:
            page = browser.new_page()
            n = 1
            while n == 1 or n <= math.ceil(total/SIZE):
                url = url_for(n)
                offset = (n-1)*SIZE
                log(f'采集第 {n} 页，offset={offset}')
                def matches(response):
                    if '/api/v1/search/job/posts' not in response.url or response.request.method != 'POST':
                        return False
                    try:
                        d = response.request.post_data_json
                        return (d.get('offset') == offset and d.get('limit') == SIZE
                                and d.get('job_category_id_list') == [CATEGORY]
                                and set(d.get('subject_id_list') or []) == set(PROJECTS)
                                and d.get('portal_type') == 3)
                    except Exception:
                        return False
                # 正常页面可能先出现非200响应；只接收匹配筛选条件的成功响应。
                with page.expect_response(lambda r: matches(r) and r.status == 200, timeout=45000) as event:
                    page.goto(url, wait_until='domcontentloaded', timeout=60000)
                response = event.value
                collected = now()
                body = response.body()
                raw_path = RAW / f'page_{n:03d}.json'
                save(raw_path, body)
                result = json.loads(body)
                if result.get('code') != 0:
                    raise RuntimeError(f'第{n}页接口业务状态异常')
                data = result['data']
                count = data['count']
                jobs = data['job_post_list']
                if type(count) is not int or count < 0 or not isinstance(jobs,list):
                    raise RuntimeError('接口数据结构异常')
                if total is None:
                    total = count
                    log(f'官网本次总数：{total}；预计基准：{EXPECTED}')
                if count != total:
                    errors.append(f'第{n}页总数变化：{total} -> {count}')
                expected_size = max(0,min(SIZE,total-offset))
                if len(jobs) != expected_size:
                    errors.append(f'第{n}页数量异常：实际{len(jobs)}，预期{expected_size}')
                for j in jobs:
                    jid = j.get('id')
                    if not isinstance(jid,str) or not jid:
                        errors.append(f'第{n}页存在无效ID，原始响应已保留')
                        continue
                    if jid in seen:
                        errors.append(f'重复岗位ID：{jid}（第{n}页）')
                        continue
                    seen.add(jid)
                    records.append(dict(job=j, collected_at=collected, source_url=url, source_page=n, raw_file=str(raw_path.relative_to(OUT))))
                pages.append(dict(page=n, offset=offset, count=count, received=len(jobs), collected_at=collected, raw_file=str(raw_path.relative_to(OUT)), sha256=hashlib.sha256(body).hexdigest()))
                log(f'第{n}页收到{len(jobs)}条，累计唯一岗位{len(records)}条')
                if errors:
                    raise RuntimeError('分页或ID异常，停止以免继续产生不可靠数据')
                n += 1
                if n <= math.ceil(total/SIZE):
                    page.wait_for_timeout(2500)
        finally:
            browser.close()
except (Exception, KeyboardInterrupt) as exc:
    errors.append(f'采集中止：{type(exc).__name__}: {exc}')
    log(errors[-1])

# 即使采集中途失败，也导出已获取的数据。
checks = {}
checks['官网总数非零'] = total is not None and total > 0
checks['唯一岗位数量与官网总数一致'] = total is not None and len(records) == total
checks['分页连续'] = total is not None and [p['page'] for p in pages] == list(range(1,max(1,math.ceil(total/SIZE))+1))
checks['各页总数一致'] = bool(pages) and all(p['count']==total for p in pages)
checks['各页数量正确'] = bool(pages) and all(p['received']==max(0,min(SIZE,total-p['offset'])) for p in pages)
checks['岗位ID非空且唯一'] = bool(records) and len(seen)==len(records)
for field in ['title','code','description','requirement']:
    bad = [r['job']['id'] for r in records if not isinstance(r['job'].get(field),str) or not r['job'][field].strip()]
    checks[field+'非空'] = bool(records) and not bad
    if bad: errors.append(f'{field}缺失：{bad}')
checks['采集时间及来源非空'] = bool(records) and all(r['collected_at'] and r['source_url'] and r['raw_file'] for r in records)
try:
    save_json(OUT/'all_jobs.json', records)
    checks['JSON读写一致'] = True
    texts = []
    for i,r in enumerate(records,1):
        content = format_job(r)
        filename = re.sub(r'[^a-zA-Z0-9_-]', '_',r['job']['id'])
        save(TXT/f'{i:03d}_{filename}.txt',content.encode('utf-8'))
        texts.append(content)
    save(OUT/'00_全部岗位汇总.txt','\n\n'.join(texts).encode('utf-8'))
    checks['TXT读写一致'] = True
    raw_map = {}
    raw_ok = True
    for pg in pages:
        b = (OUT/pg['raw_file']).read_bytes()
        raw_ok &= hashlib.sha256(b).hexdigest()==pg['sha256']
        raw_map[pg['raw_file']] = {j.get('id'):j for j in json.loads(b)['data']['job_post_list']}
    checks['原始响应哈希一致'] = bool(pages) and raw_ok
    saved = json.loads((OUT/'all_jobs.json').read_bytes())
    checks['全部岗位与对应原始响应一致'] = bool(saved) and all(raw_map[r['raw_file']].get(r['job']['id'])==r['job'] for r in saved)
except Exception as exc:
    errors.append(f'导出或核验失败：{exc}')
    checks['导出核验无异常'] = False
passed = all(checks.values()) and not errors
report = dict(batch_id=BATCH, started_at=started, finished_at=now(), expected_baseline=EXPECTED, website_total=total, collected_unique=len(records), pages=pages, checks=checks, errors=errors, passed=passed, independent_detail_verification='未执行；原始响应一致性不等于官网详情页完整性')
save_json(OUT/'quality_report.json',report)
lines = [f'批次：{BATCH}',f'开始：{started}',f'结束：{report["finished_at"]}',f'历史基准：{EXPECTED}',f'官网本次总数：{total}',f'唯一岗位数：{len(records)}',f'成功解析页数：{len(pages)}',f'自检结果：{"通过" if passed else "未通过"}', '', *[f'{"通过" if v else "失败"}：{k}' for k,v in checks.items()], '', '异常记录：', *(errors or ['无']), '', report['independent_detail_verification']]
save(OUT/'quality_report.txt','\n'.join(lines).encode('utf-8'))
log(f'自检：{"通过" if passed else "未通过"}；输出目录：{OUT}')
