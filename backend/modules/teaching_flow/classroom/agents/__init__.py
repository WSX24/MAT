"""Agent 层：教师（出题）与助教（判分/答疑）。

依赖方向是单向的：`app/routes` → `agents/*` → `store/repo` + 引擎。
**这一层不 import `app/`**（那是上层），也尽量不 import `llm.py`：
需要模型的函数一律收一个 `llm` 参数（注入），这样单测不需要联网。
"""
