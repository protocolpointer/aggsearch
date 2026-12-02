# aggsearch

零成本的多源聚合网络搜索能力，为大模型提供 `search` / `read_url` 两个工具。

聚合 **Bing / Sogou / 360** 等多个免费搜索源，去重融合后输出结构化结果，无 API key、无付费依赖。

## 状态

📋 **PRD 评审中** — 尚未开始编码，见 [docs/PRD.md](docs/PRD.md)。

## 为什么自己聚合

- 免费商业 API 有额度和计费，长期不可控；
- 单源被限流或改版即整体失效，多源可互为备份；
- 本机实测：Google/百度/DDG/Brave/Wikipedia/Jina 均不可用（详见 PRD 第 3 节），可解析的免费源只有 Bing/Sogou/360。

## 环境要求

| 项 | 版本 |
|---|---|
| Python | 3.12+（本机 3.12.8） |
| Docker | 不需要 |
| API Key | 不需要 |

> 本机 PATH 上同时存在 msys64 的 Python 3.14，建议固定解释器：
> `py -3.12 -m venv .venv`

## 规划中的用法

```bash
python -m aggsearch search "python asyncio 教程" --max-results 10 --recency month --json
python -m aggsearch read "https://example.com/post"
python -m aggsearch sources
```

```python
from aggsearch import search, read_url

resp = search("python asyncio 教程", max_results=10, recency="month")
for r in resp.results:
    print(r.id, r.title, r.url)

page = read_url("https://example.com/post", max_chars=8000)
```

## 许可证

待定。
