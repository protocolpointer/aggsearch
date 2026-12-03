# aggsearch

零成本的多源聚合网络搜索，为大模型提供 `search` / `read_url` 两个工具。

聚合 **Bing / 搜狗 / 360** 等免费搜索源，去重融合后输出结构化结果；无 API key、无付费依赖。
服务器上部署 SearXNG 后，一个环境变量即可把聚合交给它。

> 状态：v0.2，检索层 MVP + 验收补齐完成。PRD 见 [docs/PRD.md](docs/PRD.md)，服务器部署见 [deploy/README.md](deploy/README.md)。

## 为什么自己聚合

- 免费商业 API 有额度和计费，长期不可控；
- 单源被限流或改版即整体失效，多源可互为备份；
- 本机实测：Google（需 JS）、百度（安全验证）、DDG/Brave/Wikipedia/Jina（网络不可达）均不可用。

## 快速开始

```bash
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
```

> 本机 PATH 上同时有 msys64 的 Python 3.14，务必用 `.venv` 里的解释器。

## 用法

### CLI

```bash
python -m aggsearch search "RAG 检索增强生成 原理" -n 8
python -m aggsearch search "AI 新闻" --recency day
python -m aggsearch search "python asyncio" -n 3 --format-for-llm   # 带引用编号的模型输入
python -m aggsearch read "https://docs.python.org/3/library/asyncio.html" --max-chars 4000
python -m aggsearch sources
```

### 本地测试台

```bash
python -m aggsearch.webui --port 8765
```

浏览器打开 <http://127.0.0.1:8765/>，可以：

- 勾选参与聚合的源、设置时效和返回条数；
- 查看每条结果的来源、RRF 分数、摘要；
- 点「读正文」在右侧直接看抓取与提取效果；
- 顶部显示耗时、缓存命中、失败源与返回 0 条的源；
- 「复制模型输入」拿到 `format_for_llm` 的完整引用块。

只监听 `127.0.0.1`，不对外暴露；`read` 接口同样走 SSRF 校验。

### Python API

```python
from aggsearch import search, read_url, format_for_llm

resp = search("python asyncio 教程", max_results=8, recency="month")
for r in resp.results:
    print(r.id, r.source, r.title, r.url)

prompt_block = format_for_llm(resp)          # 可直接拼进 prompt
page = read_url(resp.results[0].url, max_chars=4000)
```

### 服务器上接 SearXNG

见 [deploy/README.md](deploy/README.md)。最短路径：

```bash
cd deploy && docker compose up -d
export AGGSEARCH_SEARXNG_URL=http://127.0.0.1:8080
python scripts/check_searxng.py          # 联通性自检
```

## 架构

```
search(query)
   ├─ 并发调用各 Provider（Bing / 搜狗 / 360 / SearXNG）
   ├─ 单源失败 → 记录原因 + 熔断计数，不影响整体
   ├─ 反爬拦截页识别（小页面 + 特征词）→ 报错而非静默返回空
   ├─ 解包中转链接（302 / body 内 JS 跳转 / meta refresh）
   ├─ 过滤杂质（搜索引擎自家聚合页、CSS/JS 残片摘要）
   ├─ URL 归一化去重 + 同日域标题相似合并
   ├─ RRF 融合排序 + 单源占比上限（默认 70%）
   └─ 分配引用编号 [1..N]

read_url(url)
   ├─ SSRF 校验（拒绝内网/保留地址、非 http(s)）
   ├─ 抓取（限速、5MB 上限、编码自动识别、cookie 挑战重试）
   ├─ trafilatura 提取正文 → Markdown，失败降级 lxml
   └─ JS 渲染页显式报错（不尝试逆向）
```

## 验收结果

对应 PRD 第 10 节，2026-12-02 实测：

| 编号 | 标准 | 实测结果 | 结论 |
|---|---|---|---|
| A1 | 三源 fixture 解析 ≥5 条 | Bing 10 / 搜狗 7 / 360 7 | ✅ |
| A2 | 并发搜索 P95 < 4000ms | 20 次实测 **P95 = 1205ms**，P50 = 985ms | ✅ |
| A3 | 关掉部分源仍正常返回 | 搜狗、360 先后被封时，仅 Bing 仍返回 7~8 条，失败原因完整上报 | ✅ |
| A4 | 全源失败返回结构化错误 | 集成测试覆盖，错误含每个源的具体原因，10s 内返回 | ✅ |
| A5 | 缓存命中 < 50ms | 自动化测试断言，实测个位数毫秒 | ✅ |
| A6 | 20 个页面抓取成功率 ≥ 80% | **75%（15/20）**；排除必须执行 JS 的页面后为 **88%（15/17）** | ⚠️ 见下 |
| A7 | SSRF 拒绝内网/元数据地址 | `127.0.0.1`、`169.254.169.254` 均被拒，退出码 4 | ✅ |
| A8 | `--json` 可被 `json.loads` 解析 | 自动化测试覆盖 search / read 两个命令 | ✅ |
| A9 | 断网环境下单测全绿 | **85 个用例**，约 5s | ✅ |

### A6 未达标的明细

固定 20 个 URL（`scripts/acceptance-urls-20261202.txt`，可复现）：

| 失败类型 | 数量 | 说明 |
|---|---|---|
| 需要执行 JS | 3 | 今日头条 ×2、腾讯云开发者社区：正文不在 HTML 里 |
| HTTP 403 | 1 | 知乎专栏，反爬直接拒绝 |
| 抓取超时 | 1 | php.cn，反复请求后限流 |
| 提取失败 | 0 | — |

**结论：失败全部来自站点反爬（JS 渲染 / 403 / 限流），没有一个是解析器缺陷。** 沙箱内对可抓取的静态页面成功率 100%（15/15）；把必须执行 JS 的页面计入分母后为 75%。

两个可选的处理方向：

1. **维持 80% 门槛**：需要引入 Playwright 渲染，代价是 ~300MB 浏览器内核 + 明显变慢，且与"零成本、轻依赖"的定位冲突；
2. **调整度量口径**：把"必须执行 JS"单列为不支持能力（不计入失败），门槛适用于可抓取页面——当前 88% 达标。

## 已实现

| 能力 | 说明 |
|---|---|
| 多源并发 | 三源并跑，P95 约 1.2s；单源超时不阻塞 |
| 融合排序 | RRF（k=60）+ 单源占比上限，避免退化成单源 |
| 去重 | 归一化 URL（去追踪参数/排序 query）+ 同域标题相似合并 |
| 中转解包 | 302、body 内 JS 跳转、meta refresh |
| 反爬识别 | 小页面 + 特征词判定拦截页，报错而非静默返回空 |
| 空结果告警 | 源返回 200 但解析 0 条时，`empty_sources` 显式上报 |
| 熔断 | 连续失败 3 次冷却 5 分钟 |
| 正文提取 | trafilatura + lxml 兜底，GBK 站点正常，cookie 挑战自动重试 |
| 两级缓存 | 查询 1 小时 / 页面 7 天，SQLite |
| SSRF 防护 | DNS 解析后校验所有地址，拒绝私有段 |
| 部署产物 | docker-compose + SearXNG 配置 + 部署文档（静态校验，未实机验证） |
| 本地测试台 | `python -m aggsearch.webui`，网页里试搜索与正文提取 |
| 离线测试 | 85 个用例，解析器用真实 SERP 快照作 fixture |

## 已知限制

- **免费源会被 IP 限流**：本机连续测试后期，搜狗（antispider）和 360（验证码）先后被封，只剩 Bing 可用。换出口 IP 或改用 SearXNG 聚合可缓解。
- **不支持 JS 渲染的页面**：今日头条、腾讯云开发者社区这类 SPA 直接报错，不做逆向。
- **知乎等站点返回 403**：反爬策略严格，无 cookie 时抓不到。
- **360 无时效参数**：`--recency` 目前只对 Bing 和搜狗生效。
- **Bing 部分结果为 `/ck/a` 中转**：这类多为广告位，直接跳过而非解包。
- **部署产物未实机验证**：本机无 Docker，`deploy/` 下文件只做了 YAML 结构与字段校验。

## 测试与 CI

```bash
.venv\Scripts\python -m pytest          # 85 个离线用例
python scripts/acceptance.py            # 网络验收（A2 / A6），不进 CI
```

GitHub Actions 在每次 push 时跑 py3.11 / py3.12 两套离线测试，见 [.github/workflows/ci.yml](.github/workflows/ci.yml)。

## 配置

见 [config.example.toml](config.example.toml)。所有项都有默认值，复制为 `config.toml` 后按需修改。
