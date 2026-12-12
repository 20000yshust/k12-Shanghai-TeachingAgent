"""上海的年级写法：五四制，六年级到九年级就是预备班到初三。"""

from __future__ import annotations

GRADES: tuple[int, ...] = (6, 7, 8, 9, 10, 11, 12)

_PRIMARY_NAMES = {6: "六年级", 7: "七年级", 8: "八年级", 9: "九年级"}
_SENIOR_NAMES = {10: "高一", 11: "高二", 12: "高三"}
_SHANGHAI_ALIASES = {6: "预备班", 7: "初一", 8: "初二", 9: "初三"}


def grade_name(grade: int) -> str:
    return _PRIMARY_NAMES.get(grade) or _SENIOR_NAMES[grade]


def grade_label(grade: int) -> str:
    """界面上显示的年级，例如"六年级（预备班）"、"高一"。"""
    name = grade_name(grade)
    alias = _SHANGHAI_ALIASES.get(grade)
    return f"{name}（{alias}）" if alias else name


def is_senior(grade: int) -> bool:
    return grade >= 10
