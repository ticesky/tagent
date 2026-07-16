from uuid6 import uuid7 as _uuid7


def uuid7() -> str:
    """返回可按生成时间排序、跨语言可传输的 UUIDv7 字符串。"""
    return str(_uuid7())
