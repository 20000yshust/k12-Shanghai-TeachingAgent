# 作者: Niles Yang，商用必究
"""打包成 zip，拿到一台新电脑上解压就能用。

带上的：git 管着的和还没进 git 的文件（按工作区当时的样子）、五科知识库的数据文件、
构建好的界面（frontend/dist）、Windows 启动脚本、Mac 启动指南。
不带的：孩子的数据、密钥、第三方样本、依赖目录，还有只有开发才用的东西（测试、计划、开发文档）。
任何一个文件里出现真密钥就直接中止。密钥只用来比对，不打印。

用法（在仓库根目录）：python3 tools/make_zip.py [输出.zip]
不写输出路径就放到桌面：课外辅导-日期.zip。解压出来的顶层目录叫“课外辅导”。

分享版（发给别人的那一份）：python3 tools/make_zip.py --share [--for 对方的名字] [输出.zip]
不带真题库（真题版权归出题单位，只给自己家里用），另附一封给拿到代码的人的说明。
"""

from __future__ import annotations

import argparse
import datetime
import subprocess
import zipfile
from pathlib import Path

TOP = "课外辅导"
# 仓库根目录下这些整目录不带。
ROOT_LEFT_OUT = (
    "data/",
    "samples/",
    ".git/",
    ".zcode/",
    ".idea/",
    ".vscode/",
    "docs/",
    "tools/",
    "backend/tests/",
    "backend/scripts/",
    "补丁-",  # 给旧包用的补丁夹：这里带的代码已经是补丁以后的样子
    "插件-",  # 以前整份盖上去的插件文件夹：应用已经不认，不进包
    "关闭-",  # 关着哪个功能的文件夹：别人装了不该跟着关
)
# 路径里任何位置出现都不带。
NEVER = (
    "backend/.env",
    ".venv/",
    "node_modules/",
    "__pycache__/",
    ".pytest_cache/",
    ".ruff_cache/",
    ".DS_Store",
)
# 只有开发才用的单个文件。
FILES_LEFT_OUT = ("PLAN.md", "dev.sh", ".gitignore", "改进1214.md", "carbon_建议.md")
NEVER_SUFFIX = (".db", ".db-wal", ".db-shm", ".pyc")
# git 不管、但要带的。
EXTRA = ("backend/app/kb/data/*/*.yaml", "frontend/dist/**/*", "启动辅导应用.bat", "Mac启动指南.md")
# 分享版不带：真题版权归出题单位，只给自己家里用。卷面排法的笔记（notes）是自己整理的，照带。
SHARE_LEFT_OUT = ("backend/app/exams/data/gaokao/", "backend/app/exams/data/zhongkao/")
# 分享版里多出来的一封信，放在最上面一层。
SHARE_NOTE = "给拿到这份代码的你.md"


def share_note(recipient: str = "") -> str:
    """给拿到分享版的人看的几句：能用在哪、为什么没有真题库、先看什么。

    写了名字，这一份就是给他的。
    """
    to = f"这一份是给 {recipient} 的。\n\n" if recipient else ""
    return f"""# 给拿到这份代码的你

{to}- 仅限个人使用：自己家里用、为了自家孩子改，都可以。
  商用要先拿到作者的书面许可，见 LICENSE。
- 这是分享版，没带真题库：真题版权归出题单位，作者只给自己家里用。
  「真题库」那一栏是空的，这是正常的。
- 先看 README 和「Mac启动指南.md」。
  模型要用自己的 key（智谱 GLM 或 DeepSeek），在应用的「档案与设置」里填。
"""


def real_key(repo: Path) -> bytes | None:
    """从 backend/.env 里认出真密钥，只做比对。没有这个文件、或者里面没有密钥，就不比对。"""
    env = repo / "backend" / ".env"
    if not env.is_file():
        return None
    for line in env.read_text(encoding="utf-8").splitlines():
        value = line.strip().strip("\"'")
        if value.startswith("sk-"):
            return value.encode()
    return None


def collect(repo: Path, *, share: bool = False) -> list[str]:
    """要带的文件：git 管着的，加上还没进 git 的（被 .gitignore 忽略的不算）。

    新写的文件常常还没提交，漏了它应用就起不来，所以两边都要。工作区里已经删掉的旧文件不在。
    分享版再把真题库留下。
    """
    listed = subprocess.run(
        ["git", "-C", str(repo), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        capture_output=True,
        check=True,
    ).stdout.decode()
    names = {name for name in listed.split("\0") if name}
    for pattern in EXTRA:
        names |= {str(path.relative_to(repo)) for path in repo.glob(pattern) if path.is_file()}
    kept = []
    for name in names:
        if name.startswith(ROOT_LEFT_OUT) or name in FILES_LEFT_OUT:
            continue
        if share and name.startswith(SHARE_LEFT_OUT):
            continue
        if any(part in name for part in NEVER) or name.endswith(NEVER_SUFFIX):
            continue
        if (repo / name).is_file():
            kept.append(name)
    return sorted(kept)


# 少了其中任何一个，解压出来就起不来或者打不开。
REQUIRED = (
    "backend/pyproject.toml",
    "backend/uv.lock",
    "backend/app/main.py",
    "frontend/dist/index.html",
    "启动辅导应用.command",
    "启动辅导应用.bat",
    "Mac启动指南.md",
)


def check_complete(repo: Path, names: list[str]) -> None:
    """打包前先点一遍：后端的每个源码文件、启动要用的几个文件都得在清单里。"""
    packed = set(names)
    on_disk = {
        str(path.relative_to(repo))
        for path in (repo / "backend" / "app").rglob("*.py")
        if "__pycache__" not in path.parts
    }
    missing = sorted(on_disk - packed) + [name for name in REQUIRED if name not in packed]
    if missing:
        raise SystemExit("中止：这些文件没进包，解压出来起不来：" + "、".join(missing[:8]))


def build(repo: Path, out: Path, *, share: bool = False, recipient: str = "") -> int:
    names = collect(repo, share=share)
    check_complete(repo, names)
    key = real_key(repo)
    if out.parent:
        out.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in names:
            data = (repo / name).read_bytes()
            if key is not None and key in data:
                raise SystemExit(f"中止：{name} 里出现了真密钥")
            info = zipfile.ZipInfo(f"{TOP}/{name}")
            info.create_system = 3  # unix：下面的权限位才管用，启动脚本要保留可执行
            info.external_attr = ((repo / name).stat().st_mode & 0xFFFF) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, data)
            count += 1
        if share:
            archive.writestr(f"{TOP}/{SHARE_NOTE}", share_note(recipient))
            count += 1
    return count


def main() -> None:
    parser = argparse.ArgumentParser(description="把课外辅导打包成 zip。")
    parser.add_argument("out", nargs="?", help="输出在哪。不写就放到桌面")
    parser.add_argument(
        "--share", action="store_true", help="分享版：不带真题库，附一封给对方的说明"
    )
    parser.add_argument("--for", dest="recipient", default="", help="这一份是给谁的，写进说明里")
    options = parser.parse_args()
    repo = Path(__file__).resolve().parent.parent
    stamp = datetime.date.today().strftime("%Y%m%d")
    kind = "-分享版" if options.share else ""
    out = Path(options.out) if options.out else Path.home() / "Desktop" / f"{TOP}-{stamp}{kind}.zip"
    if not (repo / "frontend" / "dist" / "index.html").is_file():
        raise SystemExit("还没有构建过界面：先在 frontend 里跑一次 npx vite build")
    if options.recipient and not options.share:
        raise SystemExit("--for 要和 --share 一起用")
    count = build(repo, out, share=options.share, recipient=options.recipient)
    size = out.stat().st_size
    print(f"{count} 个文件，{size / 1024:.0f} KB → {out}")
    if real_key(repo) is None:
        print("backend/.env 里没有密钥，这一次没有做密钥比对")


if __name__ == "__main__":
    main()
