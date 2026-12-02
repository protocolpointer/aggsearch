# aggsearch

零成本的多源聚合网络搜索，为大模型提供 `search` / `read_url` 两个工具。

聚合 **Bing / 搜狗 / 360** 等免费搜索源，去重融合后输出结构化结果；无 API key、无付费依赖。
服务器上部署 SearXNG 后，加一个环境变量即可把聚合交给 SearXNG。

> 状态：v0.1 原理验证完成（本地无 Docker 环境跑通）。PRD 见 [docs/PRD.md](docs/PRD.md)。

## 为什么自己聚合

- 免费商业 API 有额度和计费，长期不可控；
- 单源被限流或改版即整体失效，多源可互为备份；
- 本机实测：Google（需 JS）、百度（安全验证）、DDG/Brave/Wikipedia/Jina（网络不可达）均不可用，可解析的免费源只有 Bing / 搜狗 / 360。

## 快速开始

```bash
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
```

> 本机 PATH 上同时有 msys64 的 Python 3.14，务必用 `.venv` 里的解释器。

## 用法

### CLI

```bash
# 聚合搜索
python -m aggsearch search "RAG 检索增强生成 原理" -n 8

# 时效过滤（day/week/month/year）
python -m aggsearch search "AI 新闻" --recency day

# 输出给大模型的结构化块（带引用编号 + 防注入包装）
python -m aggsearch search "python asyncio" -n 3 --format-for-llm

# 抓取正文（自动转 Markdown、GBK 自动识别）
python -m aggsearch read "https://docs.python.org/3/library/asyncio.html" --max-chars 4000

# 查看源状态
python -m aggsearch sources
```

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

```bash
export AGGSEARCH_SEARXNG_URL=http://127.0.0.1:8080
```

SearXNG 需在 `settings.yml` 打开 JSON 输出：

```yaml
search:
  formats:
    - html
    - json
```

## 架构

```
search(query)
   ├─ 并发调用各 Provider（Bing / 搜狗 / 360 / SearXNG）
   ├─ 单源失败 → 记录错误 + 熔断计数，不影响整体
   ├─ 解包中转链接（sogou.com/link、so.com/link、bing.com/ck）
   ├─ 过滤杂质（搜索引擎自家聚合页、CSS/JS 残片摘要）
   ├─ URL 归一化去重 + 同日域标题相似合并
   ├─ RRF 融合排序 + 单源占比上限（默认 70%）
   └─ 分配引用编号 [1..N]

read_url(url)
   ├─ SSRF 校验（拒绝内网/保留地址、非 http(s)）
   ├─ 抓取（限速、5MB 上限、编码自动识别）
   └─ trafilatura 提取正文 → Markdown，失败降级 lxml
```

## 已实现

| 能力 | 说明 |
|---|---|
| 多源并发 | 三源并跑，总耗时约 2s；单源超时不阻塞 |
| 融合排序 | RRF（k=60）+ 单源占比上限，避免退化成单源 |
| 去重 | 归一化 URL（去追踪参数/排序 query）+ 同域标题相似合并 |
| 中转解包 | 支持 302、body 内 JS 跳转、meta refresh |
| 反爬识别 | 小页面 + 特征词判定拦截页，**报错而非静默返回空** |
| 熔断 | 连续失败 3 次冷却 5 分钟 |
| 正文提取 | trafilatura + lxml 兜底，GBK 站点正常 |
| 两级缓存 | 查询 1 小时 / 页面 7 天，SQLite |
| SSRF 防护 | DNS 解析后校验所有地址，拒绝私有段 |
| SearXNG 通道 | 本地无 Docker，用假 SearXNG 服务验证了 JSON 协议与报错路径 |
| 离线测试 | 48 个用例，解析器用真实 SERP 快照作 fixture |

## 与 PRD 的差异（实现时新增）

1. **单源占比上限**：实测发现 Bing 第 8 名的 RRF 分压过 360 第 1 名，结果全是 Bing。加了 `max_per_source_ratio=0.7` 强制多样性。
2. **反爬拦截必须报错**：搜狗被拦时返回 4KB 验证码页，最初被当成"0 条结果"静默吞掉，且不触发熔断。改为抛 `ProviderBlocked`。
3. **结果过滤**：360 会返回自家视频聚合页（`tv.360kan.com/s?q=`）和 CSS 残片摘要，增加 `filters.py` 剔除。

## 已知限制

- **本机实际只有 2 个可用源**：Bing + 360。搜狗在连续调试后触发了 IP 级封禁（返回 4KB `antispider` 验证码页，cookie 预热无效，数十分钟未恢复）。封禁前实测可正常返回 7~8 条结果。
- **没有找到可补位的第三个免 key 源**：已实测搜狗微信（返回空）、Yandex（人机挑战）、Mojeek（验证码）、Ecosia（JS 页面无结果块）、Startpage / 公共 SearXNG 实例（连接失败）。
- **360 无时效参数**：`--recency` 目前只对 Bing 和搜狗生效。
- **Google / 百度不可用**：Google 需 JS 渲染，百度直接返回安全验证页；接入需 Playwright，成本大于收益。
- **Bing 部分结果为 `/ck/a` 中转**：这类多为广告位，直接跳过而非解包。

## 测试

```bash
.venv\Scripts\python -m pytest
```

解析器测试使用 `tests/fixtures/` 下的真实 SERP 快照，**不需要网络**。

## 配置

见 [config.example.toml](config.example.toml)。所有项都有默认值，复制为 `config.toml` 后按需修改。
