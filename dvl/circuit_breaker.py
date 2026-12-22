"""反循环熔断。

决策：同一报错指纹连续失败 2 次，说明再改也是在同一根因上打转；
总轮次到 3 则无论指纹是否变化都停手。状态落盘后，即使进程重启也能继续执行同一闸门。
"""

from __future__ import annotations


def check_circuit_breaker(
    error_hash: str | None,
    previous_hashes: list[str],
    round_count: int,
    *,
    max_rounds: int = 3,
    same_hash_limit: int = 2,
) -> dict:
    reasons: list[str] = []
    tripped = False
    if round_count >= max_rounds:
        tripped = True
        reasons.append(f"总轮次达到 {max_rounds}，停止自动循环")
    if error_hash:
        tail = list(previous_hashes) + [error_hash]
        consecutive = 0
        for item in reversed(tail):
            if item == error_hash:
                consecutive += 1
            else:
                break
        if consecutive >= same_hash_limit:
            tripped = True
            reasons.append(f"同一 error_signature_hash 连续失败 {consecutive} 次")
    return {
        "tripped": tripped,
        "reasons": reasons,
        "round_count": round_count,
        "error_hash": error_hash,
    }
