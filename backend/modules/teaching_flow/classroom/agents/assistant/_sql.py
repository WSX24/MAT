"""sqlite 小工具（只在 agents 层内部用）。

为什么单独一个文件：`kp_graph` 与 `analysis` 都需要「单事务包住读→算→写」，
而 sqlite 是单写者（接口设计 §12.4）。复制两份 `_txn` 迟早会漂移。
"""

from __future__ import annotations

import sqlite3


class transaction:
    """`with transaction(conn):` —— 正常提交，异常回滚。

    不嵌套：sqlite 的 `BEGIN` 不可重入，嵌套调用会抛 "cannot start a transaction
    within a transaction"。调用方自己保证不在事务里再开事务。
    """

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._own = False

    def __enter__(self) -> sqlite3.Connection:
        # 已经在事务里就不再 BEGIN（sqlite3 的 isolation_level 可能是默认值）
        if not self.conn.in_transaction:
            self.conn.execute("BEGIN")
            self._own = True
        return self.conn

    def __exit__(self, exc_type, exc, tb) -> bool:
        if self._own:
            if exc_type is None:
                self.conn.commit()
            else:
                self.conn.rollback()
        return False
