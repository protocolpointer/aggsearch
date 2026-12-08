"""查询改写。

真正的改写需要 LLM（把"怎么用 asyncio 做并发"拆成多个检索意图），
这里提供的是**无依赖兜底**：把疑问词/标点去掉，得到更适合倒排索引的关键词串。

想要更强效果，把 `keyword_variants` 换成调用模型的实现即可——
engine 只要求传入一组查询字符串。
"""

from __future__ import annotations

import re

_QUESTION_WORDS = (
    "怎么样",
    "怎么",
    "如何",
    "是什么",
    "为什么",
    "有哪些",
    "哪个好",
    "怎样",
    "是否",
    "能不能",
    "求推荐",
    "请问",
)

_PUNCT = re.compile(r"[?？!！。，,；;：:、~～]+")


def keyword_variants(query: str, *, limit: int = 2) -> list[str]:
    """从原始 query 派生关键词变体（不含原查询本身）。"""
    text = (query or "").strip()
    if not text:
        return []

    stripped = text
    for word in _QUESTION_WORDS:
        stripped = stripped.replace(word, " ")
    stripped = _PUNCT.sub(" ", stripped)
    stripped = " ".join(stripped.split())

    variants: list[str] = []
    # 变体必须有实际检索价值：长度 >= 2 且与原查询不同
    if stripped and stripped != text and len(stripped) >= 2:
        variants.append(stripped)
    return variants[:limit]
