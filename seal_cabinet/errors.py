"""本包统一的错误基类。"""


class CabinetDomainError(Exception):
    """所有域错误的公共基类，便于上层一次性捕获。"""
