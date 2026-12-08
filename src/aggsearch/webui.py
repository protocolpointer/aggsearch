"""本地测试台：在浏览器里试 aggsearch 的搜索与正文提取。

零额外依赖（只用标准库 http.server），直接复用 aggsearch 的检索层。

用法：
    python -m aggsearch.webui --port 8765
然后浏览器打开 http://127.0.0.1:8765/
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import format_for_llm, read_url, search, sources_health
from .types import AllSourcesFailedError, FetchError, SearchError

DEFAULT_PORT = 8765
MAX_RESULTS_CAP = 20
# 页面上同时进行的搜索上限：防止多开标签把请求放大成 N 倍，加速被上游封禁
_search_slots = threading.BoundedSemaphore(3)


class Handler(BaseHTTPRequestHandler):
    server_version = "aggsearch-webui/0.1"
    protocol_version = "HTTP/1.1"

    # --- 基础设施 ---

    def log_message(self, fmt: str, *args) -> None:  # noqa: A003
        sys.stderr.write("[webui] %s - %s\n" % (self.address_string(), fmt % args))

    def handle_one_request(self) -> None:
        """浏览器提前断开连接时不要打异常栈（keep-alive 下很常见）。"""
        try:
            super().handle_one_request()
        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
            self.close_connection = True

    def _send(self, status: int, body: bytes | str, content_type: str) -> None:
        payload = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(payload)
        except BrokenPipeError:  # 浏览器提前断开
            pass

    def _json(self, status: int, obj: dict) -> None:
        self._send(status, json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8")

    # --- 路由 ---

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)

        if parsed.path in ("/", "/index.html"):
            return self._send(200, HTML_PAGE, "text/html; charset=utf-8")
        if parsed.path == "/api/sources":
            return self._json(200, {"ok": True, "sources": sources_health()})
        if parsed.path == "/api/search":
            return self._handle_search(query)
        if parsed.path == "/api/read":
            return self._handle_read(query)
        return self._json(404, {"ok": False, "error": "未知路径"})

    # --- 业务 ---

    def _handle_search(self, query: dict) -> None:
        text = (query.get("q", [""])[0] or "").strip()
        if not text:
            return self._json(400, {"ok": False, "error": "查询词不能为空"})

        raw_sources = (query.get("sources", [""])[0] or "").strip()
        sources = [item for item in raw_sources.split(",") if item] or None
        recency = query.get("recency", ["any"])[0]
        if recency not in ("any", "day", "week", "month", "year"):
            recency = "any"

        try:
            limit = int(query.get("n", ["8"])[0])
        except (TypeError, ValueError):
            limit = 8
        limit = max(1, min(limit, MAX_RESULTS_CAP))

        no_cache = query.get("no_cache", ["0"])[0] in ("1", "true")
        expand = query.get("expand", ["0"])[0] in ("1", "true")
        use_rerank = query.get("rerank", ["0"])[0] in ("1", "true")

        if not _search_slots.acquire(timeout=0.5):
            return self._json(429, {"ok": False, "error": "并发搜索过多，请稍后重试"})

        try:
            response = search(
                text,
                max_results=limit,
                sources=sources,
                recency=recency,
                no_cache=no_cache,
                expand=expand,
                rerank=use_rerank,
            )
        except AllSourcesFailedError as exc:
            return self._json(
                502,
                {
                    "ok": False,
                    "error": str(exc),
                    "failures": [item.to_dict() for item in exc.errors],
                },
            )
        except SearchError as exc:
            return self._json(400, {"ok": False, "error": str(exc)})
        except Exception as exc:  # noqa: BLE001 - 兜底，避免页面挂掉
            return self._json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
        finally:
            _search_slots.release()

        payload = response.to_dict()
        payload["ok"] = True
        payload["llm_block"] = format_for_llm(response)
        return self._json(200, payload)

    def _handle_read(self, query: dict) -> None:
        url = (query.get("url", [""])[0] or "").strip()
        if not url:
            return self._json(400, {"ok": False, "error": "缺少 url 参数"})

        try:
            limit = int(query.get("max_chars", ["8000"])[0])
        except (TypeError, ValueError):
            limit = 8000
        limit = max(200, min(limit, 30000))

        try:
            page = read_url(url, max_chars=limit)
        except FetchError as exc:
            return self._json(502, {"ok": False, "error": str(exc)})
        except SearchError as exc:
            return self._json(400, {"ok": False, "error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            return self._json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})

        data = page.to_dict()
        data["ok"] = True
        return self._json(200, data)


HTML_PAGE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>aggsearch 测试台</title>
<style>
  :root {
    --bg: #f6f7f9; --panel: #fff; --border: #e3e6ea; --text: #1f2328;
    --muted: #6b7280; --accent: #2563eb; --ok: #16a34a; --warn: #d97706; --err: #dc2626;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; background: var(--bg); color: var(--text);
    font: 14px/1.6 -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei", sans-serif;
  }
  header {
    display: flex; align-items: center; gap: 12px;
    padding: 14px 20px; background: var(--panel); border-bottom: 1px solid var(--border);
  }
  header h1 { font-size: 15px; margin: 0; font-weight: 650; }
  header .hint { color: var(--muted); font-size: 12px; margin-left: auto; }
  .wrap { padding: 16px 20px; max-width: 1500px; margin: 0 auto; }
  .bar { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
  input[type=text] {
    flex: 1; min-width: 260px; padding: 9px 12px; font-size: 14px;
    border: 1px solid var(--border); border-radius: 8px; background: var(--panel); outline: none;
  }
  input[type=text]:focus { border-color: var(--accent); box-shadow: 0 0 0 3px rgba(37,99,235,.12); }
  select, input[type=number] {
    padding: 8px 10px; border: 1px solid var(--border); border-radius: 8px;
    background: var(--panel); font-size: 13px;
  }
  input[type=number] { width: 70px; }
  button {
    padding: 9px 18px; font-size: 14px; border: 0; border-radius: 8px;
    background: var(--accent); color: #fff; cursor: pointer; font-weight: 550;
  }
  button:hover { filter: brightness(1.06); }
  button.ghost { background: transparent; color: var(--muted); border: 1px solid var(--border); }
  button.small { padding: 4px 10px; font-size: 12px; border-radius: 6px; }
  .chips { display: flex; gap: 8px; flex-wrap: wrap; margin: 12px 0 4px; align-items: center; }
  .chips .label { color: var(--muted); font-size: 12px; margin-right: 4px; }
  .chip {
    display: inline-flex; align-items: center; gap: 6px; padding: 4px 10px;
    border: 1px solid var(--border); border-radius: 999px; background: var(--panel);
    font-size: 12.5px; cursor: pointer; user-select: none;
  }
  .chip.off { opacity: .45; cursor: not-allowed; }
  .meta {
    margin: 12px 0; padding: 10px 12px; background: var(--panel); border: 1px solid var(--border);
    border-radius: 8px; font-size: 12.5px; color: var(--muted); display: flex; gap: 16px; flex-wrap: wrap;
  }
  .meta b { color: var(--text); font-weight: 600; }
  .meta .bad { color: var(--err); }
  .layout { display: grid; grid-template-columns: minmax(0,1fr) minmax(0,480px); gap: 16px; align-items: start; }
  @media (max-width: 1100px) { .layout { grid-template-columns: 1fr; } }
  .panel {
    background: var(--panel); border: 1px solid var(--border); border-radius: 10px; overflow: hidden;
  }
  .panel-head {
    padding: 10px 14px; border-bottom: 1px solid var(--border); font-size: 12.5px;
    color: var(--muted); display: flex; align-items: center; gap: 10px;
  }
  .panel-head .spacer { margin-left: auto; }
  #list { max-height: calc(100vh - 300px); overflow: auto; }
  .item { padding: 12px 14px; border-bottom: 1px solid #f0f2f5; }
  .item:last-child { border-bottom: 0; }
  .item:hover { background: #fafbfc; }
  .item .title { font-size: 14.5px; font-weight: 600; color: var(--accent); text-decoration: none; }
  .item .title:hover { text-decoration: underline; }
  .item .url { color: var(--ok); font-size: 12px; margin: 2px 0 4px; word-break: break-all; }
  .item .snip { color: #374151; font-size: 13px; }
  .item .row { display: flex; gap: 8px; align-items: center; margin-top: 6px; flex-wrap: wrap; }
  .tag {
    font-size: 11px; padding: 1px 7px; border-radius: 999px;
    background: #eef2ff; color: #4338ca; border: 1px solid #e0e7ff;
  }
  .tag.src { background: #ecfdf5; color: #047857; border-color: #d1fae5; }
  .tag.score { background: #f8fafc; color: var(--muted); border-color: var(--border); }
  #article { max-height: calc(100vh - 300px); overflow: auto; padding: 14px; }
  #article h2 { font-size: 15px; margin: 0 0 6px; }
  #article .a-url { font-size: 12px; color: var(--muted); word-break: break-all; margin-bottom: 8px; }
  #article pre {
    white-space: pre-wrap; word-wrap: break-word; font: inherit; font-size: 13px;
    margin: 0; color: #1f2328;
  }
  .loading, .empty, .error { padding: 24px 14px; text-align: center; color: var(--muted); font-size: 13px; }
  .error { color: var(--err); }
  .dot { width: 8px; height: 8px; border-radius: 50%; display: inline-block; margin-right: 5px; }
  .dot.ok { background: var(--ok); } .dot.bad { background: var(--err); }
</style>
</head>
<body>
<header>
  <h1>aggsearch 测试台</h1>
  <span class="hint">本地调试用 · 数据来自真实搜索</span>
</header>

<div class="wrap">
  <div class="bar">
    <input id="q" type="text" placeholder="输入查询，回车开始（例如：RAG 检索增强生成 原理）" autofocus>
    <select id="recency">
      <option value="any">不限时间</option>
      <option value="day">一天内</option>
      <option value="week">一周内</option>
      <option value="month">一月内</option>
      <option value="year">一年内</option>
    </select>
    <input id="n" type="number" value="8" min="1" max="20" title="返回条数">
    <label class="chip"><input type="checkbox" id="expand"> 多查询</label>
    <label class="chip"><input type="checkbox" id="rerank" checked> 重排</label>
    <button id="go">搜索</button>
  </div>

  <div class="chips" id="sources"><span class="label">加载源…</span></div>

  <div class="meta" id="meta">输入查询并回车开始测试</div>

  <div class="layout">
    <div class="panel">
      <div class="panel-head">
        <span>搜索结果</span>
        <span class="spacer"></span>
        <button class="ghost small" id="copy-llm" title="复制成给大模型的引用块">复制模型输入</button>
      </div>
      <div id="list"><div class="empty">还没有结果</div></div>
    </div>
    <div class="panel">
      <div class="panel-head"><span>正文</span><span class="spacer"></span><span id="art-hint">点击结果上的「读正文」</span></div>
      <div id="article"><div class="empty">这里会显示提取到的正文</div></div>
    </div>
  </div>
</div>

<script>
const $ = (sel) => document.querySelector(sel);
let lastLLM = "";

function esc(s) {
  return String(s === null || s === undefined ? "" : s).replace(/[&<>"']/g, c => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
  ));
}

async function loadSources() {
  try {
    const res = await fetch("/api/sources");
    const data = await res.json();
    const box = $("#sources");
    if (!data.sources.length) { box.innerHTML = '<span class="label">没有可用源</span>'; return; }
    box.innerHTML = '<span class="label">搜索源</span>' + data.sources.map(s => `
      <label class="chip ${s.available ? "" : "off"}" title="${s.available ? "" : "当前不可用"}">
        <input type="checkbox" value="${esc(s.name)}" ${s.available ? "checked" : "disabled"}>
        <span class="dot ${s.available ? "ok" : "bad"}"></span>${esc(s.name)}
      </label>`).join("");
  } catch (e) {
    $("#sources").innerHTML = '<span class="label">源状态加载失败</span>';
  }
}

function selectedSources() {
  return Array.from(document.querySelectorAll("#sources input[type=checkbox]:checked")).map(i => i.value);
}

function renderMeta(meta, query) {
  const failed = (meta.sources_failed || []).map(f => `${esc(f.source)}（${esc(f.error)}）`).join("；");
  const empty = (meta.empty_sources || []).join("、");
  const parts = [
    `查询 <b>${esc(query)}</b>`,
    `结果 <b>${meta.results_count}</b> / 原始 ${meta.raw_count}`,
    `耗时 <b>${meta.elapsed_ms}ms</b>`,
    `来源 <b>${(meta.sources_used || []).join(", ") || "-"}</b>`,
  ];
  if ((meta.queries || []).length > 1) parts.push(`派生查询 ${meta.queries.length - 1} 条`);
  if (meta.rerank) parts.push("已重排");
  if (meta.cache_hits) parts.push(`缓存命中 ${meta.cache_hits}`);
  if (failed) parts.push(`<span class="bad">失败：${failed}</span>`);
  if (empty) parts.push(`<span class="bad">${esc(empty)} 返回 0 条</span>`);
  $("#meta").innerHTML = parts.join(" · ");
}

function renderResults(data) {
  const list = $("#list");
  if (!data.results.length) {
    list.innerHTML = '<div class="empty">没有找到结果</div>';
    return;
  }
  list.innerHTML = data.results.map((r, idx) => `
    <div class="item">
      <a class="title" href="${esc(r.url)}" target="_blank" rel="noreferrer">${idx + 1}. ${esc(r.title)}</a>
      <div class="url">${esc(r.url)}</div>
      <div class="snip">${esc(r.snippet || "（无摘要）")}</div>
      <div class="row">
        ${(r.sources || [r.source]).map(s => `<span class="tag src">${esc(s)}</span>`).join("")}
        <span class="tag score">score ${r.score}</span>
        ${r.published ? `<span class="tag">${esc(r.published)}</span>` : ""}
        <button class="ghost small" data-url="${esc(r.url)}">读正文</button>
      </div>
    </div>`).join("");

  list.querySelectorAll("button[data-url]").forEach(btn => {
    btn.addEventListener("click", () => openArticle(btn.dataset.url));
  });
}

async function doSearch() {
  const q = $("#q").value.trim();
  if (!q) { $("#q").focus(); return; }
  const params = new URLSearchParams({ q, n: $("#n").value, recency: $("#recency").value });
  if ($("#expand").checked) params.set("expand", "1");
  params.set("rerank", $("#rerank").checked ? "1" : "0");
  const srcs = selectedSources();
  if (srcs.length) params.set("sources", srcs.join(","));

  $("#list").innerHTML = '<div class="loading">搜索中…</div>';
  $("#meta").textContent = "搜索中…";

  try {
    const res = await fetch("/api/search?" + params.toString());
    const data = await res.json();
    if (!res.ok || data.ok === false) {
      const detail = (data.failures || []).map(f => `${f.source}: ${f.error}`).join("；");
      $("#meta").innerHTML = `<span class="bad">搜索失败：${esc(data.error || "未知错误")}</span>`;
      $("#list").innerHTML = `<div class="error">${esc(detail || data.error || "未知错误")}</div>`;
      return;
    }
    lastLLM = data.llm_block || "";
    renderMeta(data.meta, data.query);
    renderResults(data);
  } catch (e) {
    $("#meta").innerHTML = '<span class="bad">请求异常</span>';
    $("#list").innerHTML = `<div class="error">${esc(e)}</div>`;
  }
}

async function openArticle(url) {
  $("#art-hint").textContent = "抓取中…";
  $("#article").innerHTML = '<div class="loading">抓取并提取正文…</div>';
  try {
    const res = await fetch("/api/read?url=" + encodeURIComponent(url));
    const data = await res.json();
    if (!res.ok || data.ok === false) {
      $("#art-hint").textContent = "失败";
      $("#article").innerHTML = `<div class="error">${esc(data.error || "抓取失败")}</div>`;
      return;
    }
    const metaLine = [
      `${data.chars} 字`,
      data.truncated ? "已截断" : "",
      data.from_cache ? "缓存" : "",
      data.published ? esc(data.published) : "",
    ].filter(Boolean).join(" · ");
    $("#art-hint").textContent = metaLine;
    $("#article").innerHTML = `
      <h2>${esc(data.title || "（无标题）")}</h2>
      <div class="a-url">${esc(data.final_url || data.url)}</div>
      <pre>${esc(data.text)}</pre>`;
  } catch (e) {
    $("#art-hint").textContent = "异常";
    $("#article").innerHTML = `<div class="error">${esc(e)}</div>`;
  }
}

$("#go").addEventListener("click", doSearch);
$("#q").addEventListener("keydown", (e) => { if (e.key === "Enter") doSearch(); });
$("#copy-llm").addEventListener("click", async () => {
  if (!lastLLM) { $("#copy-llm").textContent = "先搜索一次"; setTimeout(() => $("#copy-llm").textContent = "复制模型输入", 1500); return; }
  try {
    await navigator.clipboard.writeText(lastLLM);
    $("#copy-llm").textContent = "已复制";
  } catch (e) {
    $("#copy-llm").textContent = "复制失败";
  }
  setTimeout(() => $("#copy-llm").textContent = "复制模型输入", 1500);
});

loadSources();
</script>
</body>
</html>
"""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="aggsearch 本地测试台")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="监听端口")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址，默认仅本机")
    parser.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    args = parser.parse_args(argv)

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    url = f"http://{args.host}:{args.port}/"
    print(f"aggsearch 测试台已启动: {url}")
    print("按 Ctrl+C 停止")

    if not args.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
