# 服务器部署：SearXNG 作为 aggsearch 的上游

> ⚠️ **验证状态**：本文档与 `docker-compose.yml` 在编写时**未在本机实机运行**（开发机没有 Docker）。
> 文件已通过静态校验（YAML 可解析、必需字段齐全，见 `tests/test_deploy.py`），
> 但首次在服务器上部署时请按第 4 节的检查点逐条确认。

## 1. 为什么需要它

本地直连 Bing / 搜狗 / 360 有两个问题：

- 只有一个出口 IP，搜狗这类源在调试期就会触发 IP 级封禁；
- 可用的免 key 源太少（本机实测只有 2 个稳定可用）。

SearXNG 在服务器上聚合几十个上游引擎，对内暴露一个 JSON 接口，aggsearch 只需一个环境变量即可切换。

## 2. 前置条件

| 项 | 要求 |
|---|---|
| Docker | 20.10+（含 compose 插件） |
| 端口 | 8080 未被占用 |
| 磁盘 | 约 500MB（镜像 + 缓存） |

## 3. 部署步骤

```bash
# 1) 拷贝部署目录到服务器
scp -r deploy/ user@server:/opt/aggsearch/

# 2) 生成随机密钥并写入配置
cd /opt/aggsearch/deploy
SECRET=$(openssl rand -hex 32)
sed -i "s/CHANGE_ME_openssl_rand_hex_32/$SECRET/" searxng/settings.yml

# 3) 启动
docker compose up -d

# 4) 确认容器健康
docker compose ps
docker compose logs -f --tail=50 searxng
```

## 4. 检查点（首次部署务必逐条确认）

```bash
# ① 服务起来了
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8080/
# 期望 200

# ② JSON 输出已开启（关键！）
curl -s 'http://127.0.0.1:8080/search?q=python&format=json' | head -c 200
# 期望是 {"query": ..., "results": [...]}
# 若返回 HTML，说明 settings.yml 的 search.formats 没生效

# ③ aggsearch 侧联通性自检
python scripts/check_searxng.py --url http://127.0.0.1:8080

# ④ 端到端：让 aggsearch 走 SearXNG
export AGGSEARCH_SEARXNG_URL=http://127.0.0.1:8080
python -m aggsearch search "python asyncio" -n 5 --sources searxng
```

## 5. 关于端口暴露

`docker-compose.yml` 默认绑定 `127.0.0.1`，只有本机能访问。

- **模型服务和 SearXNG 同机**：保持默认，不要改。
- **跨机访问**：改成 `0.0.0.0:8080:8080`，并在防火墙上只放行模型服务的 IP。SearXNG 默认没有认证，直接暴露到公网等于开放一个免费代理。

## 6. 常见问题

| 现象 | 原因 | 处理 |
|---|---|---|
| `aggsearch` 报「未返回 JSON」 | `search.formats` 缺 `json` | 改 `searxng/settings.yml`，`docker compose restart` |
| 搜索很慢（>10s） | 某个上游引擎超时 | 日志里看哪个引擎慢，在 `engines` 段禁用它 |
| 大量引擎报 403/429 | 服务器 IP 被上游限流 | 减少引擎数量，或改用付费 API |
| 容器反复重启 | `secret_key` 没改 / 目录权限 | 检查 `docker compose logs`，确认 `./searxng` 可写 |

## 7. 回滚

```bash
docker compose down          # 停止并删除容器（保留 ./searxng 数据）
rm -rf /opt/aggsearch/deploy # 彻底清理
```

## 8. 与本地直连模式的关系

两种模式可以共存：

- `sources` 里包含 `searxng` 且设置了 `AGGSEARCH_SEARXNG_URL` → 走 SearXNG；
- 没设置 → `searxng` 源自动标记为不可用，不影响 bing/sogou/so360 直连。

推荐服务器上**同时保留直连源**，SearXNG 挂了还有兜底。
