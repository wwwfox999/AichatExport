"""AI 对话全量导出与知识汇总。

分层：
- harvest   采集层（CDP / 凭证重放 / 本地缓存 / 网页会话）
- normalize 归一化层（统一 JSONL）
- knowledge 汇总层（逐会话摘要 + 主题合并）
- mindmap   渲染层（脑图）
- export    导出层（Markdown）
"""
