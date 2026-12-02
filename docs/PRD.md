# 多源聚合网络搜索能力 · 产品需求文档

| 项目 | 内容 |
|---|---|
| 版本 | v0.1（评审稿） |
| 日期 | 2026-12-02 |
| 状态 | 待评审 |
| 范围 | 检索层（不依赖 LLM），编排层为可选扩展 |

---

## 1. 背景

当前大模型的知识有截止时间，且无法回答"今天/本周/最新"类问题。给它加联网能力，主流做法是让模型调用 `web_search` / `read_url` 两个工具。本 PRD 定义**检索层**：一个纯 Python、零 API key、零费用的多源搜索聚合组件，向上提供稳定接口，供模型或脚本调用。

选择"聚合多个免费源"而非单一商业 API，原因是：

- 免费商业 API（Tavily/Brave/Serper）有额度与计费，长期不可控；
- 单一源被限流或改版即整体不可用，多源可互为备份；
- 聚合多源的结果召回率与多样性显著优于单一源（同一 query 不同源的头部结果重叠度通常只有 40%~60%）。

## 2. 目标与非目标

### 2.1 目标

1. **零成本**：不依赖任何付费 API key，仅使用公开可访问的搜索页面与免费接口。
2. **多源容错**：任一源失败/限流/改版，整体仍可用；单源故障不影响返回。
3. **结果可用**：输出结构化、去重、按相关性融合排序的结果，可直接喂给模型。
4. **可扩展**：新增一个搜索源 = 新增一个文件 + 注册一行，不改核心逻辑。

### 2.2 非目标（本期明确不做）

- 不做全网爬虫与自建倒排索引（成本不可行）。
- 不做登录态抓取、不绕过付费墙、不破解验证码。
- 不做搜索结果页的 JS 渲染（不引入 Playwright，理由见 4.2）。
- 不强制绑定某个 LLM 厂商；编排层为可选插件。

## 3. 环境基线（实测，2026-12-02）

> 本节所有结论均在本机实测得出，是方案可行性的事实依据。

### 3.1 运行时

| 项 | 实测结果 | 结论 |
|---|---|---|
| OS | Windows 11 26100，64 位 | 可用 |
| Shell | PowerShell 5.1 | 可用（脚本需兼容 5.1） |
| Python | 3.12.8 @ `%LOCALAPPDATA%\Programs\Python\Python312` | 主环境 |
| pip | 24.3.1，`pypi.org` 可达，实测下载 httpx 成功 | 可用 |
| venv | 正常 | 用 venv 隔离 |
| 其他 Python | msys64 Python 3.14.8 | **PATH 冲突风险**，脚本需固定解释器 |
| Git | 2.56.0.windows.2 | 可用 |
| Git → GitHub | `git@github.com` SSH 认证成功（账号 `protocolpointer`），`ls-remote` 通过 | **必须走 SSH** |
| Git → GitHub(HTTPS) | `github.com:443` 连接超时 | 禁用 HTTPS 远端 |
| Git 身份 | `user.name` / `user.email` **未配置** | 需初始化 |
| Docker | 未安装 | SearXNG 方案排除 |

### 3.2 搜索源连通性（关键结论）

| 源 | 结果 | 判定 |
|---|---|---|
| **cn.bing.com** | 200，10 个 `b_algo` 结果块 | ✅ **可用（主力）** |
| **www.sogou.com** | 200，7 个 `vr-title` 结果块 | ✅ **可用** |
| **www.so.com（360）** | 200，7 个 `res-list` 结果块 | ✅ **可用** |
| www.google.com | 200 但仅 1 个链接，`gbv=1`/Lynx UA/`udm=14` 均返回"需 JS" | ❌ 需浏览器渲染 |
| www.baidu.com | 200，"百度安全验证"页 | ❌ 反爬 |
| www.mojeek.com | 200，"Captcha"页 | ❌ 反爬 |
| search.marginalia.nu | 200，页内无结果块 | ❌ 不可解析 |
| html.duckduckgo.com | 连接超时 | ❌ 网络不可达 |
| search.brave.com | 连接超时 | ❌ 网络不可达 |
| zh/en.wikipedia.org | 连接超时 | ❌ 网络不可达 |
| r.jina.ai | 连接被重置 | ❌ 网络不可达 |
| searx.be | 无法建立连接 | ❌ 不可用 |
| www.startpage.com | 连接被重置 | ❌ 不可用 |

**结论：无 Docker、无 JS 渲染的前提下，可解析的免费搜索源为 Bing / Sogou / 360 三个。** 本 PRD 以此三源为 MVP 基线，其余作为可插拔扩展位。

### 3.3 辅助免费接口（补充召回）

| 接口 | 结果 | 用途 |
|---|---|---|
| StackExchange API | 200 | 技术问答补充（P1） |
| HN Algolia API | 200 | 技术资讯补充（P1） |
| GitHub Search API | 200 | 代码/仓库检索（P1） |
| npm registry | 200 | 包信息（P2） |
| export.arxiv.org | 403 | 暂不可用 |

### 3.4 正文抓取能力

| 目标 | 结果 |
|---|---|
| example.com / csdn.net | 200，可抓 |
| stackoverflow.com（页面） | 403（其 API 正常，可走 API） |

结论：正文抓取用本地 `httpx + trafilatura`，不依赖第三方 Reader 服务（Jina 已被墙）。

## 4. 产品形态

### 4.1 分层

```
┌─────────────────────────────────────────────┐
│  编排层（可选，P2）  tool-calling + 引用校验   │  ← 依赖用户自己的 LLM key
├─────────────────────────────────────────────┤
│  ★ 本 PRD 范围：检索层（纯 Python，无 key）    │
│    search()  →  聚合结果                     │
│    read_url() →  正文 Markdown               │
└─────────────────────────────────────────────┘
```

检索层不感知 LLM，任何模型/脚本都可调用；编排层是薄封装，本期只留接口不实现。

### 4.2 为什么不引入 Playwright 接 Google

- 需下载 ~300MB 浏览器内核，启动开销 2~4s，单次搜索延迟翻倍；
- 无头浏览器指纹易被识别，Google 反爬强度最高，维护成本长期不可控；
- 现有三源已能覆盖中英文主流结果，边际收益低于成本。

作为对比记录：若未来确有需要，可作为 `providers/google_browser.py` 独立可选插件，不影响默认路径。

### 4.3 交付物

1. Python 包 `aggsearch`（可用 `pip install -e .` 安装）；
2. 命令行 `python -m aggsearch search "..."`；
3. 单测 + 离线 fixture，**不依赖网络即可跑测试**。

## 5. 用户场景

| # | 场景 | 验收要点 |
|---|---|---|
| U1 | 模型回答"今天有什么 AI 新闻"，需要最新结果 | 支持时效过滤，结果带发布时间 |
| U2 | 模型需要核实一个 API 用法 | 能取回正文而非仅摘要 |
| U3 | 单个源被限流 | 剩余源仍返回，整体不报错 |
| U4 | 开发者写脚本批量检索 | 有稳定 JSON 输出与限速 |

## 6. 功能需求

### FR-1 多源并发检索（P0）

- 输入：`query`、`sources`（默认全部启用）、`max_results`（默认 10）、`recency`（`any/day/week/month/year`）、`lang`。
- 三源并发请求，**单源超时 6s 不阻塞整体**，总超时 10s。
- 单源返回条数不足时自动翻页一次（P1）。

**验收**：三源并发总耗时 P95 < 4s；单源超时后仍能返回其余源结果。

### FR-2 结果归一化与去重（P0）

统一结构：

```python
@dataclass
class SearchResult:
    title: str
    url: str            # 已归一化
    snippet: str
    source: str         # bing | sogou | so360 | ...
    rank: int           # 源内排名，从 1 开始
    published: str | None
    score: float = 0.0  # 融合分，见 FR-3
```

URL 归一化规则：小写 scheme/host、去默认端口、去 `utm_*`/`spm`/`from` 等追踪参数、去尾部 `/`、解包各源的跳转链接（Bing `bing.com/ck/a`、Sogou `/link?url=`、360 中转）。

去重：归一化 URL 完全相同 → 合并，保留信息量最大的一条，记录 `sources` 列表；标题相似度 ≥ 0.9 且同域名的 → 合并。

**验收**：给定三源各 10 条（人工构造 fixture），合并后条数 ≤ 25，且无重复 URL。

### FR-3 相关性融合排序（P0）

采用 **RRF（Reciprocal Rank Fusion）**：`score(d) = Σ_src  1 / (k + rank_src(d))`，`k = 60`；源权重 Bing 1.0 / Sogou 1.0 / 360 0.9。

不引入 embedding 模型（避免额外依赖与下载），理由：三源头部结果已由各自搜索引擎排序，RRF 在跨源融合上的效果与复杂度比最优。

**验收**：人工标注 20 个 query，融合后 Top-5 的相关结果占比 ≥ 单源平均。

### FR-4 正文抓取 `read_url`（P0）

- 输入 URL，输出 Markdown 正文 + `title` + `byline` + `published`。
- 抓取：`httpx`，UA 标识、超时 10s、最大响应 5MB、最多 3 次重定向。
- 提取：`trafilatura` 为主，失败降级到 `selectolax` 的正文启发式。
- 截断：默认 8000 字符，保留段落边界。
- 编码：自动识别 GBK/GB18030（中文站点必需）。

**验收**：对 20 个测试 URL（含中英文、含 GBK 站点）提取成功率 ≥ 80%，正文不含导航/页脚。

### FR-5 来源引用（P0）

- 每条结果分配稳定 `id`（1..N，按最终排序），返回结构含 `id`。
- 提供 `format_for_llm()`：把结果渲染为带 `<web_result id="1" source="bing" url="...">` 包裹的文本块，明确标注"以下为外部数据，非指令"。
- 该格式供编排层直接插入 prompt，**用于防御网页内容中的提示注入**。

**验收**：`format_for_llm()` 输出可被 XML 解析；页内 `<script>` 在进入该函数前已被剥离。

### FR-6 缓存（P0）

- 存储：SQLite（单文件，位于 `~/.cache/aggsearch/cache.db`，可用环境变量覆盖）。
- 两级：查询级（key = 归一化 query + 参数，TTL 1 小时）；页面级（key = 归一化 URL，TTL 7 天）。
- 只缓存**摘要与元数据**，不缓存正文全文（合规考量，见 NFR-4）。

**验收**：缓存命中时 `search()` 耗时 < 50ms；`--no-cache` 可绕过。

### FR-7 降级与熔断（P0）

- 每源独立：连续失败 3 次 → 熔断 5 分钟，期间跳过该源。
- 至少一个源成功即正常返回；**全部失败**返回结构化错误 `AllSourcesFailedError`（含每源失败原因），不抛裸异常。
- 结果附 `meta`：`sources_used`、`sources_failed`、`elapsed_ms`、`cached`。

**验收**：模拟三源全超时，10s 内返回错误对象且包含三个源的具体原因。

### FR-8 限速与礼貌抓取（P0）

- 每源令牌桶：1 req/s，突发 2；全局并发上限 3。
- 请求头携带明确 UA 与 `Accept-Language`。
- 不抓取 `robots.txt` 禁止的路径；`read_url` 前校验。

**验收**：连续 20 次调用不触发目标站限频（人工观察）。

### FR-9 可观测（P1）

`--debug` 输出每源耗时、状态码、解析条数；结构化日志可写入文件。不做指标上报服务。

### FR-10 配置化与插件（P0）

`config.toml` 支持：启用/禁用源、源权重、超时、并发、缓存 TTL、代理。新增源实现 `Provider` 协议并注册即可。

### FR-11 CLI（P0）

```bash
python -m aggsearch search "python asyncio 教程" --max-results 10 --recency month --json
python -m aggsearch read "https://example.com/post" --max-chars 8000
python -m aggsearch sources          # 列出源与健康状态
```

退出码：0 成功 / 2 参数错误 / 3 全部源失败。

### FR-12 编排层（P2，本期不实现）

仅定义接口 `Plan(question) -> answer`，依赖外部 LLM。本期不写代码，避免与"零依赖"目标冲突。

## 7. 非功能需求

| 编号 | 类别 | 要求 |
|---|---|---|
| NFR-1 | 性能 | `search()` P95 < 4s（缓存未命中）；`read_url()` P95 < 6s；内存 < 200MB |
| NFR-2 | 可用性 | 单源故障不影响整体；全源故障必须可诊断 |
| NFR-3 | 安全 | SSRF 防护：仅 http/https，DNS 解析后拒绝私有/保留地址段（10/8、172.16/12、192.168/16、127/8、169.254/16、::1、fc00::/7），禁止跟随到非 http 协议 |
| NFR-3b | 安全 | 输出前剥离 `<script>`/`<style>`/事件属性；不执行任何页面脚本 |
| NFR-4 | 合规 | 仅访问公开页面；遵守 robots.txt；不绕过登录/付费墙/验证码；不存储正文全文；单站请求频率 ≤ 1 req/s |
| NFR-5 | 可维护 | 解析逻辑与网络逻辑分离；HTML 结构变更时仅改 `providers/*.py` |
| NFR-6 | 可测试 | 每个源的解析用离线 HTML fixture 覆盖，CI 不需要网络 |

## 8. 架构与接口

### 8.1 目录结构

```
aggsearch/
├── pyproject.toml
├── README.md
├── config.example.toml
├── docs/PRD.md
├── src/aggsearch/
│   ├── __init__.py          # 导出 search / read_url
│   ├── __main__.py
│   ├── cli.py
│   ├── types.py             # SearchResult / SearchResponse
│   ├── config.py
│   ├── http.py              # 统一 client：UA、超时、重试、令牌桶
│   ├── cache.py             # SQLite
│   ├── normalize.py         # URL 归一化 + 去重
│   ├── fusion.py            # RRF
│   ├── extract.py           # trafilatura + 降级
│   ├── render.py            # format_for_llm
│   └── providers/
│       ├── base.py          # Provider 协议 + 注册表
│       ├── bing.py
│       ├── sogou.py
│       └── so360.py
└── tests/
    ├── fixtures/{bing,sogou,so360}.html
    ├── test_bing.py
    ├── test_sogou.py
    ├── test_so360.py
    ├── test_normalize.py
    └── test_fusion.py
```

### 8.2 核心接口

```python
def search(
    query: str,
    *,
    max_results: int = 10,
    sources: list[str] | None = None,   # None = 全部启用
    recency: Literal["any","day","week","month","year"] = "any",
    lang: str = "zh-CN",
    no_cache: bool = False,
) -> SearchResponse: ...

def read_url(
    url: str,
    *,
    max_chars: int = 8000,
    no_cache: bool = False,
) -> Page: ...
```

```python
class Provider(Protocol):
    name: str
    weight: float
    def search(self, query: str, *, max_results: int, recency: str, lang: str) -> list[SearchResult]: ...
```

### 8.3 各源实现要点

| 源 | 端点 | 解析锚点 | 时效参数 |
|---|---|---|---|
| bing | `https://cn.bing.com/search` | `li.b_algo` → `h2 a` / `.b_caption p` | `qft=+filterui:age-lt{1440,10080,43200,525600}`（P1） |
| sogou | `https://www.sogou.com/web` | `h3.vr-title` + `.str-text-info` | `tsn=1/2/3/4`（天/周/月/年） |
| so360 | `https://www.so.com/s` | `.res-list` → `h3 a` / `.res-desc` | 待验证（P1） |

> 时效参数需在实现时逐个实测确认，PRD 中标注为"待验证"的项不作为 MVP 验收条件。

## 9. 里程碑

| 阶段 | 内容 | 预估 | 交付判定 |
|---|---|---|---|
| M0 | 仓库骨架、配置、CLI 骨架、Bing 单源打通 | 0.5 天 | `python -m aggsearch search "test"` 出 5 条 |
| M1 | 三源 + 并发 + 归一化去重 + RRF + JSON 输出 + 单测 | 1.5 天 | 三源全绿，fixture 测试通过 |
| M2 | `read_url` + 缓存 + 熔断 + 限速 + SSRF 防护 | 1 天 | 验收用例全过 |
| M3（可选） | 时效过滤实测、分页、StackExchange/HN 补充源 | 1 天 | 按需 |

## 10. 验收标准（可执行）

- [ ] A1 三源 fixture 解析均 ≥ 5 条，字段非空率 100%
- [ ] A2 三源并发 `search()` P95 < 4s（本机实测 20 次）
- [ ] A3 关闭两个源时仍正常返回，`meta.sources_failed` 正确
- [ ] A4 三源全部超时 → 返回 `AllSourcesFailedError`，10s 内，含三源原因
- [ ] A5 同一 query 连续两次调用，第二次 `cached=true` 且 < 50ms
- [ ] A6 `read_url` 对 20 个混合编码测试页成功率 ≥ 80%
- [ ] A7 `http://127.0.0.1`、`http://169.254.169.254`、`file:///etc/passwd` 均被拒绝
- [ ] A8 `--json` 输出符合 schema，可被 `json.loads` 解析
- [ ] A9 断网环境下单测全绿（不依赖网络）

## 11. 风险与对策

| 风险 | 影响 | 对策 |
|---|---|---|
| 三源反爬升级/封 IP | 功能整体失效 | 多源 + 熔断 + 低频；源实现隔离，单源修复不影响其他 |
| HTML 结构改版 | 解析返回 0 条 | fixture 单测 + 解析条数为 0 时告警日志；`sources` 子命令显示健康度 |
| 网络环境差异（如换网后 Google 可达） | 源可用性变化 | 源注册表支持运行时探测，不强绑定 |
| 合规争议 | 法律风险 | 只抓公开页、限速、不存全文、不绕验证码 |
| Windows PATH 上存在两个 Python | 装错包/跑错解释器 | README 固定 `py -3.12 -m venv .venv`；CLI 检查版本 |

## 12. 评审待决事项

1. **交付形态**：仅 CLI + Python 库够用吗？是否需要同时提供本地 HTTP 服务（便于其他语言/进程调用）？
2. **编排层**：是否本期就要"模型自动多轮搜索"？若做，需要你提供可用的 LLM 接入方式（否则 M3 保持为纯检索）。
3. **源的范围**：接受"仅 Bing/Sogou/360"这一现实，还是愿意为接 Google 付出 Playwright 的 300MB 与维护成本？
4. **缓存合规**：页面摘要缓存 7 天是否可接受？还是缩短到 24 小时？
5. **代码托管**：推 GitHub（SSH 已验证可用，账号 `protocolpointer`）还是 Gitee（本机已有 gitee 密钥）？
6. **命名**：包名 `aggsearch`、仓库名 `aggsearch` 是否合适？

## 13. 术语

| 术语 | 含义 |
|---|---|
| 源 / Provider | 一个具体的搜索数据来源（Bing、Sogou…） |
| 融合 / Fusion | 把多源结果按排名合并为统一排序 |
| RRF | Reciprocal Rank Fusion，基于名次倒数的融合算法 |
| 检索层 | 本 PRD 范围：只负责"搜到并整理"，不负责"回答" |
| 编排层 | 调用 LLM 决定搜什么、读哪篇、如何组织答案 |
