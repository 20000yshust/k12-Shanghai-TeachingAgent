# 作者: Niles Yang，商用必究
"""功能开关：应用文件夹顶层目录里名字以“关闭-”开头的文件夹。放进来、重新打开应用就关掉；拿走、重新打开就恢复。

所有功能都在应用自己里头。以前另有一套“插件-”文件夹的做法：把整份文件一层层盖到应用的文件上，
已经取消。那种做法劫持了程序里所有读文件的地方，一层压着一层，关掉下面的一层，压在上面的全跟着失效。

现在只剩“关掉”这一种用法，各管各的，关掉一个不影响别的：

    关闭-模拟考试/        （空文件夹就行，里面放不放东西都行）

能关的只有下面 FEATURES 里列的这几个，别的名字不认（应用打开时在日志里说一声）。一个功能关掉以后：

- 它那一整段接口不挂上，界面上也就调不到；
- 界面上它的入口不显示（启动信息里带着哪些功能开着，页面照它藏入口）；
- 使用指导里标了 feature= 的那一节不显示；
- 练习引擎里和它有关的动作直接拒绝，话是说给人听的（见 refusal）。

重新打开应用才生效。数据文件（知识库、真题库、学科包）一律读应用自己的文件夹。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from app.config import REPO_ROOT

PREFIX = "关闭-"
# 以前的做法：名字以“插件-”开头的文件夹整份盖上去。现在不认，看到了一起说一声。
OLD_PREFIX = "插件-"


@dataclass(frozen=True)
class Feature:
    id: str  # 代码里用的编号
    name: str  # 文件夹名里写的名字，界面上和使用指导里也用它
    what: str  # 一句话：这个功能是干什么的


# 能关的功能。加一个功能：在这里加一行，再把它的接口、页面入口、使用指导的节挂到这个编号上。
FEATURES: tuple[Feature, ...] = (
    Feature("mocks", "模拟考试", "照中高考的卷面出一份整卷"),
    Feature("exams", "真题库", "真题库和押题卷"),
    Feature("sheets", "练习卷", "家长针对薄弱点、按题型出一张练习卷"),
    Feature("combo", "组合题", "把几个知识点串在一道题里练"),
    Feature("explore", "课外探索", "课外探索、拓展库和每周推荐"),
    Feature("mobile", "手机传图", "手机拍了照片直接传到电脑上"),
)
BY_ID = {feature.id: feature for feature in FEATURES}
BY_NAME = {feature.name: feature for feature in FEATURES}


@dataclass(frozen=True)
class Switches:
    """看一眼应用文件夹以后的样子：哪些功能关着，还有哪几个文件夹没认出来。"""

    root: Path = REPO_ROOT
    off: frozenset[str] = frozenset()
    unknown: tuple[str, ...] = ()  # “关闭-”后面写的名字不在清单里
    old_style: tuple[str, ...] = ()  # 还按老办法放着的“插件-”文件夹


def find(name: str) -> Feature | None:
    """按名字或者编号找一个功能。"""
    return BY_NAME.get(name) or BY_ID.get(name)


def load(root: Path | None) -> Switches:
    """看一眼这个目录（应用的顶层目录）里有哪些功能关着。目录不在就当全都开着。"""
    if root is None or not root.is_dir():
        return Switches(root or REPO_ROOT)
    off: set[str] = set()
    unknown: list[str] = []
    old: list[str] = []
    for folder in sorted(root.iterdir()):
        if not folder.is_dir():
            continue
        name = folder.name
        if name.startswith(OLD_PREFIX):
            old.append(name)
        elif name.startswith(PREFIX):
            wanted = name.removeprefix(PREFIX).strip()
            feature = find(wanted)
            if feature is None:
                unknown.append(wanted)
            else:
                off.add(feature.id)
    return Switches(root, frozenset(off), tuple(unknown), tuple(old))


_active = Switches()


def on(feature: str) -> bool:
    """这个功能开着没有。没登记的编号一律算开着。"""
    return feature not in _active.off


def named(name: str) -> bool:
    """按名字问（使用指导里 feature= 后面写的是名字）。"""
    feature = find(name)
    return on(feature.id) if feature is not None else True


def refusal(feature: str) -> str:
    """这个功能关着的时候，回给孩子或家长的一句话。"""
    name = BY_ID[feature].name
    return (
        f"{name}这个功能关着了。想用，把应用文件夹里“{PREFIX}{name}”那个文件夹拿走，"
        "再重新打开应用。"
    )


def shown() -> list[dict]:
    """给界面和运行状态页看的：每个功能开着没有。"""
    return [
        {"id": feature.id, "name": feature.name, "what": feature.what, "on": on(feature.id)}
        for feature in FEATURES
    ]


def reload(root: Path | None = None) -> Switches:
    """每次建应用时看一遍。认不出的文件夹、老办法的插件文件夹，在日志里说一声，不耽误启动。"""
    global _active
    _active = load(root)
    log = logging.getLogger(__name__)
    for name in _active.old_style:
        log.warning(
            "“%s”没有被理：整份盖上去的插件已经取消，功能都在应用里了；想关掉某个功能，建一个“关闭-功能名”的文件夹",
            name,
        )
    for name in _active.unknown:
        log.warning(
            "“关闭-%s”没有被理：能关的只有 %s",
            name,
            "、".join(feature.name for feature in FEATURES),
        )
    return _active


def current() -> Switches:
    return _active


def summary(switches: Switches | None = None) -> str:
    """说给家长听的一行：哪些功能关着。"""
    off = (switches or _active).off
    if not off:
        return "功能都开着"
    return "关着的功能：" + "、".join(
        BY_ID[feature.id].name for feature in FEATURES if feature.id in off
    )
