from __future__ import annotations


def format_seconds(seconds: int | None) -> str:
    total = max(0, int(seconds or 0))
    hours, rem = divmod(total, 3600)
    minutes, sec = divmod(rem, 60)
    if hours:
        return f"{hours}小时 {minutes:02d}分 {sec:02d}秒"
    if minutes:
        return f"{minutes}分 {sec:02d}秒"
    return f"{sec}秒"


def compact_seconds(seconds: int | None) -> str:
    total = max(0, int(seconds or 0))
    hours, rem = divmod(total, 3600)
    minutes, sec = divmod(rem, 60)
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m {sec}s"
    return f"{sec}s"
