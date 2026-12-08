# aggsearch

零成本的多源聚合网络搜索，为大模型提供 `search` / `read_url` 两个工具。

聚合 **Bing / 搜狗 / 360** 等免费搜索源，去重融合后输出结构化结果；无 API key、无付费依赖。
服务器上部署 SearXNG 后，一个环境变量即可把聚合交给它。

> 状态：v0.2（检索层 + 质量优化 + 工程化）。PRD 见 [docs/PRD.md](docs/PRD.md)，服务器部署见 [deploy/README.md](deploy/README.md)。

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
python -m aggsearch search "python asyncio 怎么用" --expand      # 派生关键词变体并行检索
python -m aggsearch search "docker compose healthcheck" --no-rerank  # 关闭覆盖率重排
python -m aggsearch search "python asyncio" -n 3 --format-for-llm   # 带引用编号的模型输入
python -m aggsearch read "https://docs.python.org/3/library/asyncio.html" --max-chars 4000
python -m aggsearch sources
```

### 本地测试台

```bash
python -m aggsearch.webui --port 8765
```

浏览器打开 <http://127.0.0.1:8765/>：可勾选源、设置时效与条数、开启多查询/重排，
点「读正文」在右侧看提取效果，顶部显示耗时、缓存命中、失败源与 0 条源。

只监听 `127.0.0.1`，`read` 接口同样走 SSRF 校验，同时最多 3 个搜索。

### Python API

```python
from aggsearch import search, read_url, format_for_llm

resp = search("python asyncio 教程", max_results=8, recency="month", expand=True)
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
   ├─ 查询改写：keyword_variants 派生变体（--expand 时）
   ├─ 并发调用各 Provider × 各查询（Bing / 搜狗 / 360 / SearXNG）
   ├─ 候选池 = 2 × 目标条数，融合后再截断
   ├─ 单源失败 → 记录原因 + 熔断 + 60s 负缓存，不影响整体
   ├─ 反爬拦截页识别（小页面 + 特征词）→ 报错而非静默返回空
   ├─ 解包中转链接（限速 4rps）→ 过滤杂质（聚合页、CSS 残片）
   ├─ URL 归一化去重 + 同域标题相似 + 跨站同标题转载合并
   ├─ RRF 融合 + 单源占比上限（70%）
   ├─ 覆盖率重排（默认开启）
   └─ 分配引用编号 [1..N]，总时限 12s

read_url(url)
   ├─ SSRF 校验（入口 + 每一跳重定向）
   ├─ 抓取（限速、5MB 上限、编码识别、cookie 挑战重试、连接错误重试一次）
   ├─ trafilatura 提取正文 → Markdown，失败降级 lxml
   └─ JS 渲染页显式报错（不尝试逆向）
```

## 验收结果

对应 PRD 第 10 节，2026-12-08 复测：

| 编号 | 标准 | 实测结果 | 结论 |
|---|---|---|---|
| A1 | 三源 fixture 解析 ≥5 条 | Bing 10 / 搜狗 7 / 360 7 | ✅ |
| A2 | 并发搜索 P95 < 4000ms | 20 次实测 **P95 = 1348ms**，P50 = 951ms | ✅ |
| A3 | 关掉部分源仍正常返回 | 源被封时仅剩 Bing 也返回 7~8 条，失败原因完整上报 | ✅ |
| A4 | 全源失败返回结构化错误 | 集成测试覆盖，含每源原因，受总时限约束 | ✅ |
| A5 | 缓存命中 < 50ms | 自动化断言，实测个位数毫秒 | ✅ |
| A6 | 20 页抓取成功率 ≥ 80% | **75%（15/20）**；排除必须执行 JS 的页面后 **88%（15/17）** | ⚠️ 见下 |
| A7 | SSRF 拒绝内网/元数据地址 | 入口与重定向逐跳校验，均有测试 | ✅ |
| A8 | `--json` 可被 `json.loads` 解析 | search / read 两个命令都有测试 | ✅ |
| A9 | 断网环境下单测全绿 | **109 个用例**，覆盖率 **79%** | ✅ |

### A6 未达标的明细

固定 20 个 URL（`scripts/acceptance-urls-20261202.txt`，可复现）：

| 失败类型 | 数量 | 说明 |
|---|---|---|
| 需要执行 JS | 3 | 今日头条 ×2、腾讯云开发者社区：正文不在 HTML 里 |
| HTTP 403 | 1 | 知乎专栏，反爬直接拒绝 |
| 抓取超时 | 1 | php.cn，反复请求后限流 |

对能拿到 HTML 的页面是 **15/15 = 100%**，把必须执行 JS 的页面计入分母才是 75%。
两个方向待定：引入 Playwright（~300MB，与轻依赖定位冲突），或把"必须执行 JS"单列为不支持能力。

## v0.2 做了哪些优化

按 P0→P3 顺序，每档都有回归测试：

**P0 安全与正确性**

- **SSRF 重定向绕过**（真实漏洞）：入口校验后 302 跳到 `169.254.169.254` 可拿到云元数据。
  改为手动跟随重定向、逐跳校验。
- 未知源名从 `KeyError` 崩溃改为 `SearchError`，CLI 退出码 2。
- 熔断状态落盘 SQLite，CLI 跨进程也生效（之前只在常驻进程里有效）。
- 中转解包接入限速器（4 rps），不再无节流并发打同一站点。

**P1 检索质量**

- 候选池从 n 扩到 2n，RRF 不再只看每源前 10 名。
- 多查询：`keyword_variants` 派生关键词变体并并行检索（`--expand`）。
- 覆盖率重排：实测把"docker compose healthcheck 怎么写"的泛化 Docker 教程，
  纠正为 healthcheck 专项结果；现默认开启，可 `--no-rerank` 关闭。
- 跨站同标题转载合并（CSDN 这类转载不再占两个坑位）。
- 360 摘要去掉站点名与"反馈"等按钮文字。

**P2 健壮性**

- 失败负缓存：源挂掉后 60s 内直接跳过，不再每次都等满超时。
- 总时限 12s：到点收敛，不无限等待。
- 连接类错误重试一次并退避；读超时不重试以免延迟翻倍。
- 测试台限制并发 3，超出返回 429。

**P3 工程化**

- ruff + mypy 接入 CI，当前零告警。
- 覆盖率 79%，CI 设 75% 下限。
- `py.typed`、MIT LICENSE、版本号 0.2.0。

## 已实现

| 能力 | 说明 |
|---|---|
| 多源并发 | 三源并跑，P95 约 1.3s；单源超时不阻塞 |
| 融合排序 | RRF（k=60）+ 单源占比上限 + 覆盖率重排 |
| 去重 | 归一化 URL + 同域标题相似 + 跨域同标题转载 |
| 中转解包 | 302、body 内 JS 跳转、meta refresh，带限速 |
| 反爬识别 | 小页面 + 特征词判定拦截页，报错而非静默返回空 |
| 失败处理 | 熔断（持久化）+ 60s 负缓存 + 总时限 + 连接重试 |
| 正文提取 | trafilatura + lxml 兜底，GBK 兼容，cookie 挑战自动重试 |
| 两级缓存 | 查询 1 小时 / 页面 7 天，SQLite |
| SSRF 防护 | 入口 + 每一跳重定向都校验，拒绝私有段与元数据地址 |
| 部署产物 | docker-compose + SearXNG 配置 + 部署文档（静态校验，未实机验证） |
| 本地测试台 | `python -m aggsearch.webui`，网页里试搜索与正文提取 |
| 离线测试 | 109 个用例，覆盖率 79%，CI 跑 py3.11/3.12 + ruff + mypy |

## 已知限制

- **免费源会被 IP 限流**：连续测试时搜狗（antispider）和 360（验证码）先后被封。
  换出口 IP 或改用 SearXNG 聚合可缓解。
- **不支持 JS 渲染的页面**：今日头条、腾讯云开发者社区这类 SPA 直接报错，不做逆向。
- **知乎等站点返回 403**：反爬策略严格，无 cookie 时抓不到。
- **360 无时效参数**：`--recency` 只对 Bing 和搜狗生效。
- **Bing 部分结果为 `/ck/a` 中转**：这类多为广告位，直接跳过而非解包。
- **部署产物未实机验证**：本机无 Docker，`deploy/` 只做了 YAML 结构与字段校验。
- **重排是启发式的**：基于查询词 2-gram 覆盖率，语义相关但用词不同的结果可能被压低，
  评测集更大时应重新校准权重。

## 测试与 CI

```bash
python -m pytest --cov=aggsearch          # 109 个离线用例 + 覆盖率
ruff check src tests scripts              # 风格
mypy                                      # 类型
python scripts/acceptance.py              # 网络验收（A2 / A6），不进 CI
```

GitHub Actions 在每次 push 时对 py3.11 / py3.12 跑 lint + 类型 + 测试，见
[.github/workflows/ci.yml](.github/workflows/ci.yml)。

## 配置

见 [config.example.toml](config.example.toml)。所有项都有默认值，复制为 `config.toml` 后按需修改。
