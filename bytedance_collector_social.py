import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from uuid import uuid4

from playwright.sync_api import sync_playwright


TZ = timezone(timedelta(hours=8))
BASE_URL = 'https://jobs.bytedance.com/experienced/position'
SIZE = 10
CATEGORY = '6704215864591255820'
PORTAL_TYPE = 2


def now():
    return datetime.now(TZ).isoformat(timespec='seconds')


def url_for(page_number):
    query = urlencode({
        'keywords': '',
        'category': CATEGORY,
        'location': '',
        'project': '',
        'type': '',
        'job_hot_flag': '',
        'current': page_number,
        'limit': SIZE,
        'functionCategory': '',
        'tag': '',
    })
    return f'{BASE_URL}?{query}'


def matches(response, offset):
    if (
        response.status != 200
        or response.request.method != 'POST'
        or urlsplit(response.url).path.rstrip('/') != '/api/v1/search/job/posts'
    ):
        return False

    try:
        data = response.request.post_data_json
    except (ValueError, TypeError):
        return False

    return (
        isinstance(data, dict)
        and data.get('offset') == offset
        and data.get('limit') == SIZE
        and data.get('job_category_id_list') == [CATEGORY]
        and not data.get('subject_id_list')
        and data.get('portal_type') == PORTAL_TYPE
    )


def save(path, data):
    with path.open('xb') as file:
        file.write(data)
    if path.read_bytes() != data:
        raise RuntimeError(f'文件读写不一致：{path}')


def save_text(path, text):
    save(path, text.encode('utf-8'))


def save_json(path, data):
    save_text(path, json.dumps(data, ensure_ascii=False, indent=2))


def name(value):
    if isinstance(value, dict):
        return name(value.get('zh_cn') or value.get('name'))
    return value if isinstance(value, str) else ''


def format_job(record):
    job = record['job']
    cities = [name(city) for city in job.get('city_list') or []]
    cities = list(filter(None, cities)) or [name(job.get('city_info'))]
    category = job.get('job_category') or {}
    category_name = ' - '.join(filter(None, [
        name(category.get('parent')) if isinstance(category, dict) else '',
        name(category),
    ]))

    try:
        published = datetime.fromtimestamp(
            int(job.get('publish_time')) / 1000, TZ
        ).isoformat(timespec='seconds')
    except (ValueError, TypeError, OverflowError, OSError):
        published = '未提供或无法解析'

    return '\n'.join([
        '=' * 60,
        '企业名称：字节跳动',
        f'岗位名称：{name(job.get("title"))}',
        f'岗位ID：{job["id"]}',
        f'职位编号：{name(job.get("code"))}',
        f'工作地点：{"、".join(cities)}',
        f'岗位类别：{category_name}',
        f'招聘类型：{name(job.get("recruit_type"))}',
        f'招聘项目：{name(job.get("job_subject"))}',
        f'发布时间：{published}',
        f'采集时间：{record["collected_at"]}',
        f'来源页面：{record["source_url"]}',
        f'原始响应：{record["raw_file"]}',
        '',
        '【职位描述】',
        name(job.get('description')),
        '',
        '【职位要求】',
        name(job.get('requirement')),
        '',
    ])


def main():
    started = now()
    batch = f'{datetime.now(TZ):%Y%m%d_%H%M%S}_{uuid4().hex[:8]}'
    out = Path(__file__).resolve().parent / 'bytedance_collection' / batch
    raw_dir = out / 'raw_responses'
    txt_dir = out / 'jobs_txt'
    raw_dir.mkdir(parents=True)
    txt_dir.mkdir()

    def log(message):
        line = f'{now()} {message}'
        print(line, flush=True)
        with (out / 'run.log').open('a', encoding='utf-8') as file:
            file.write(line + '\n')

    records = []
    pages = []
    errors = []
    seen = set()
    total = None

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=False)
            try:
                page = browser.new_page()
                page_number = 1
                while True:
                    url = url_for(page_number)
                    offset = (page_number - 1) * SIZE
                    log(f'采集第 {page_number} 页，offset={offset}')

                    with page.expect_response(
                        lambda response: matches(response, offset),
                        timeout=45_000,
                    ) as event:
                        page.goto(url, wait_until='domcontentloaded', timeout=60_000)

                    body = event.value.body()
                    collected_at = now()
                    raw_path = raw_dir / f'page_{page_number:03d}.json'
                    save(raw_path, body)
                    raw_file = raw_path.relative_to(out).as_posix()

                    result = json.loads(body)
                    if result.get('code') != 0:
                        raise RuntimeError(f'第 {page_number} 页接口业务状态异常')

                    data = result['data']
                    count = data['count']
                    jobs = data['job_post_list']
                    if type(count) is not int or count < 0 or not isinstance(jobs, list):
                        raise RuntimeError(f'第 {page_number} 页接口数据结构异常')

                    if total is None:
                        total = count
                        log(f'官网本次总数：{total}')

                    pages.append({
                        'page': page_number,
                        'offset': offset,
                        'count': count,
                        'received': len(jobs),
                        'collected_at': collected_at,
                        'raw_file': raw_file,
                        'sha256': hashlib.sha256(body).hexdigest(),
                    })

                    if count != total:
                        raise RuntimeError(f'第 {page_number} 页官网总数变化：{total} → {count}')

                    expected_size = max(0, min(SIZE, total - offset))
                    if len(jobs) != expected_size:
                        raise RuntimeError(
                            f'第 {page_number} 页收到 {len(jobs)} 条，预期 {expected_size} 条'
                        )

                    page_ids = set()
                    for job in jobs:
                        job_id = job.get('id') if isinstance(job, dict) else None
                        if not isinstance(job_id, str) or not job_id.strip():
                            raise RuntimeError(f'第 {page_number} 页存在无效岗位 ID')
                        if job_id in seen or job_id in page_ids:
                            raise RuntimeError(f'第 {page_number} 页发现重复岗位 ID：{job_id}')
                        page_ids.add(job_id)

                    for job in jobs:
                        records.append({
                            'job': job,
                            'collected_at': collected_at,
                            'source_url': url,
                            'source_page': page_number,
                            'raw_file': raw_file,
                        })
                    seen.update(page_ids)
                    log(f'第 {page_number} 页收到 {len(jobs)} 条，累计 {len(records)} 条')

                    if offset + SIZE >= total:
                        break
                    page_number += 1
                    page.wait_for_timeout(2500)
            finally:
                browser.close()
    except (Exception, KeyboardInterrupt) as exc:
        errors.append(f'采集中止：{type(exc).__name__}：{exc}')
        log(errors[-1])

    expected_pages = max(1, (total + SIZE - 1) // SIZE) if total is not None else 0
    checks = {
        '官网总数非零': total is not None and total > 0,
        '唯一岗位数量与官网总数一致': total is not None and len(records) == total,
        '分页连续': bool(pages) and [p['page'] for p in pages] == list(
            range(1, expected_pages + 1)
        ),
        '各页数量正确': total is not None and bool(pages) and all(
            p['count'] == total
            and p['received'] == max(0, min(SIZE, total - p['offset']))
            for p in pages
        ),
        '岗位ID非空且唯一': bool(records) and len(seen) == len(records),
    }

    for field in ('title', 'code', 'description', 'requirement'):
        missing = [
            record['job']['id'] for record in records
            if not name(record['job'].get(field)).strip()
        ]
        checks[f'{field}非空'] = bool(records) and not missing
        if missing:
            errors.append(f'{field} 缺失的岗位 ID：{", ".join(missing)}')

    try:
        save_json(out / 'all_jobs.json', records)
        saved_records = json.loads((out / 'all_jobs.json').read_bytes())
        checks['JSON读写一致'] = saved_records == records

        texts = []
        for index, record in enumerate(records, 1):
            text = format_job(record)
            job_id = re.sub(r'[^a-zA-Z0-9_-]', '_', record['job']['id'])
            save_text(txt_dir / f'{index:03d}_{job_id}.txt', text)
            texts.append(text)
        save_text(out / '00_全部岗位汇总.txt', '\n\n'.join(texts))
        checks['TXT读写一致'] = True

        raw_jobs = {}
        raw_hashes_match = True
        for page_info in pages:
            raw_file = page_info['raw_file']
            body = (out / raw_file).read_bytes()
            raw_hashes_match &= hashlib.sha256(body).hexdigest() == page_info['sha256']
            raw_jobs[raw_file] = {
                job.get('id'): job
                for job in json.loads(body)['data']['job_post_list']
                if isinstance(job, dict)
            }
        checks['原始响应哈希一致'] = bool(pages) and raw_hashes_match
        checks['全部岗位与对应原始响应一致'] = bool(saved_records) and all(
            raw_jobs[record['raw_file']].get(record['job']['id']) == record['job']
            for record in saved_records
        )
    except Exception as exc:
        errors.append(f'导出或核验失败：{exc}')
        checks['导出核验无异常'] = False

    passed = all(checks.values()) and not errors
    finished = now()
    save_json(out / 'quality_report.json', {
        'batch_id': batch,
        'started_at': started,
        'finished_at': finished,
        'website_total': total,
        'collected_unique': len(records),
        'pages': pages,
        'checks': checks,
        'errors': errors,
        'passed': passed,
        'independent_detail_verification': '未逐条访问官网详情页',
    })
    save_text(out / 'quality_report.txt', '\n'.join([
        f'批次：{batch}',
        f'开始：{started}',
        f'结束：{finished}',
        f'官网本次总数：{total if total is not None else "未获取"}',
        f'唯一岗位数：{len(records)}',
        f'已解析页数：{len(pages)}',
        f'自检结果：{"通过" if passed else "未通过"}',
        '详情页核验：未逐条访问',
        '',
        *(f'{"通过" if ok else "失败"}：{key}' for key, ok in checks.items()),
        '',
        '异常记录：',
        *(errors or ['无']),
    ]))
    log(f'自检：{"通过" if passed else "未通过"}。输出目录：{out}')
    return 0 if passed else 1


if __name__ == '__main__':
    raise SystemExit(main())