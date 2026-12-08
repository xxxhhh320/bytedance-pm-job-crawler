# ByteDance Job Crawler

字节跳动产品经理相关招聘信息采集工具（实习、校招、社招）。使用 Python 和 Playwright 监听招聘网页产生的网络响应，保存原始数据并进行质量自检。

## 安装

建议使用 Python 3.10 或以上版本（尚未进行跨版本测试）。在项目目录打开终端：

```bash
python -m pip install -r requirements.txt
python -m playwright install chromium
```

## 运行

按需分别运行以下脚本，不建议并行运行：

```bash
python bytedance_collector_intern.py
python bytedance_collector_campus.py
python bytedance_collector_social.py
```

脚本会打开 Chromium 浏览器，每页采集10条记录，分页间隔为2.5秒。

## 输出

每次运行在 `bytedance_collection/<batch_id>/` 创建独立批次目录：

- `raw_responses/`：原始响应
- `jobs_txt/`：单岗位文本
- `all_jobs.json`：结构化岗位记录
- `00_全部岗位汇总.txt`：岗位文本汇总
- `quality_report.json`、`quality_report.txt`：质量报告
- `run.log`：运行日志

## 数据质量

检查岗位ID唯一性、分页连续性、数量一致性、关键字段非空、文件读写一致性、原始响应SHA-256及岗位记录与原始响应的一致性。采集中止后尝试保留已采集数据。请查看质量报告中的 `passed` 字段判断是否通过自检。

## 已知限制

- 依赖招聘网站当前页面、接口及筛选参数，实习和校招项目ID为固定值，可能随招聘周期变化。
- 未逐条访问官网详情页；自检通过不代表详情页完整性已经独立验证。
- 招聘信息实时变化，分页数量一致也不能完全排除漏采；岗位记录数量不等于招聘人数。
- 实习和校招脚本导入时会执行采集，自检失败也未显式返回非零退出码。
- 当前发布准备仅进行了静态语法检查，未重新联网验证或锁定依赖版本。

## 使用声明

本项目为独立学习与研究工具，与字节跳动无官方关联。使用前请确认网站条款及自动化访问权限，遵守适用法律、访问限制与合理频率；遇到访问限制应停止，不应绕过。仓库不包含完整招聘数据，代码许可证不授予第三方招聘内容的再分发权利。
