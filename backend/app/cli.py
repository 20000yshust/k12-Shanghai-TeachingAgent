# 作者: Niles Yang，商用必究
"""命令行工具。

uv run python -m app.cli set-key      把密钥存进 macOS 钥匙串（输入时不显示）
uv run python -m app.cli key-status   看密钥配好了没有
uv run python -m app.cli probe        实测当前接口支持什么
uv run python -m app.cli test         发一句话，确认能连通
uv run python -m app.cli kb-load      载入知识库骨架（重复跑只更新，家长改过的不动）
uv run python -m app.cli export-replay <练习编号> <输出文件>
                                      把一次练习里模型的原始输出导出成回放样本，给回归测试用
"""

from __future__ import annotations

import argparse
import asyncio
import getpass

from app import entries, secrets
from app.container import Container
from app.llm.types import NO_THINKING, LLMError
from app.llm.usage import call_context

CAPABILITIES = [
    ("chat", "对话"),
    ("vision", "读图"),
    ("json_schema", "JSON Schema"),
    ("json_object", "JSON Object"),
    ("embedding", "向量"),
    ("thinking", "思考模式"),
]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="app.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("set-key", "key-status", "probe", "test", "kb-load"):
        commands.add_parser(name)
    replay = commands.add_parser("export-replay")
    replay.add_argument("session_id", type=int, help="练习编号（界面地址里 /practice/ 后面那个数）")
    replay.add_argument("output", help="写到哪里，比如 backend/tests/replay/某次练习.json")
    args = parser.parse_args(argv)
    handlers = {
        "set-key": _set_key,
        "key-status": _key_status,
        "probe": _probe,
        "test": _test,
        "kb-load": _kb_load,
        "export-replay": lambda: _export_replay(args),
    }
    return handlers[args.command]()


def _kb_load() -> int:
    """把每个学科的知识库载入数据库。重复跑只更新；家长改过的不动；文件里删掉的退场。"""
    from pydantic import ValidationError

    from app.kb import loader

    try:
        datas = loader.read_all()
    except (ValidationError, ValueError) as error:
        print("知识库数据文件有问题，一个都没有载入：")
        print(error)
        return 1
    container = Container.create()
    container.db.initialise()
    with container.db.session() as db:
        for data in datas:
            report = loader.refresh(db, data)
            print(
                f"已载入 {data.region}{data.textbook or ''}{data.subject}知识库："
                f"新建 {report['created']} 个，更新 {report['updated']} 个，"
                f"家长改过保留 {report['kept']} 个，先修关系 {report['prerequisites']} 条，"
            )
            loader.remember(db, data.subject, loader.subject_file(data.subject))
            print(
                f"文件里删掉的退场 {report['retired']} 个"
                f"（改过或有记录用到、留着没删的 {report['stranded']} 个）。"
            )
            print(f"说明：{' '.join(data.edition_note.split())}")
    return 0


def _export_replay(args) -> int:
    """把一次练习里模型的原始输出按调用顺序写成回放样本。

    样本里只有模型说过的话、学生每道题交了什么（打字的作答），没有密钥，也没有孩子的档案。
    拍照交的作答带不进去，遇到就提醒。测试拿样本当剧本，让引擎照着再走一遍。
    """
    import json
    from pathlib import Path

    from app.db.models import ArtifactKind, ItemStatus, PracticeSession, Student
    from app.harness import invoke
    from app.harness.store import artifacts_of_item, decisions_of, items_of

    container = Container.create()
    container.db.initialise()
    with container.db.session() as db:
        practice = db.get(PracticeSession, args.session_id)
        if practice is None:
            print(f"没有第 {args.session_id} 次练习。")
            return 1
        items = [item for item in items_of(db, practice) if item.status != ItemStatus.VOID]
        photos = sum(
            row.kind == ArtifactKind.WORK_PHOTO
            for item in items
            for row in artifacts_of_item(db, item.id)
        )
        if photos:
            print(f"这次练习里有 {photos} 次拍照交的作答，回放不了。换一次打字交的练习。")
            return 1
        tape = {
            "about": (
                "真实模型在一次练习里的原始输出，按调用顺序。"
                "由 export-replay 生成，给回归测试回放。"
            ),
            "recorded_at": practice.created_at.isoformat(),
            "kp_id": practice.focus_kp_id,
            "kp_ids": list(practice.kp_ids),
            "grade": db.get(Student, practice.student_id).grade,
            "mode": practice.mode,
            "items": [
                {
                    "tier": item.tier,
                    "status": str(item.status),
                    "solved": bool(item.solved),
                    "submissions": [
                        row.text
                        for row in artifacts_of_item(db, item.id)
                        if row.kind == ArtifactKind.ANSWER_TEXT
                    ],
                }
                for item in items
            ],
            "expect": {"summary": practice.summary},
            "calls": [
                {
                    "role": row.role,
                    "purpose": row.purpose,
                    "status": row.status,
                    "failed": row.status in (invoke.FALLBACK, invoke.FAILED) and not row.proposal,
                    # 过关卡时动了哪些地方。回放时要对得上。
                    "rules": [change["rule"] for change in row.changes],
                    "reply": row.proposal,
                }
                for row in decisions_of(db, practice.id)
            ],
        }
    Path(args.output).write_text(json.dumps(tape, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"已导出第 {args.session_id} 次练习：{len(tape['calls'])} 次调用，写到 {args.output}")
    return 0


def _set_key() -> int:
    container = Container.create()
    resolved = container.resolve_llm()
    found = entries.match(resolved.base_url)
    where = f"“{found.name}”这个口" if found is not None else resolved.base_url
    print(f"把密钥存进 macOS 钥匙串，记在{where}的名下。")
    key = getpass.getpass("密钥（输入时不显示）：").strip()
    if not key:
        print("没有输入密钥，已取消。")
        return 1
    if getpass.getpass("再输一次：").strip() != key:
        print("两次输入不一致，已取消。")
        return 1
    try:
        secrets.set_key(resolved.base_url, key)
    except RuntimeError as error:
        name = secrets.key_name_for_host(resolved.base_url)
        print(f"{error}。可以改为在 {secrets.ENV_FILE} 里写一行 {name}=密钥")
        return 1
    print("已存入钥匙串。回到应用的设置页，点“测试连接”。")
    return 0


def _key_status() -> int:
    resolved = Container.create().resolve_llm()
    if resolved.api_key:
        print(f"密钥已配置（{resolved.key_source}）。当前使用：{resolved.provider_name}")
    else:
        found = entries.match(resolved.base_url)
        where = f"“{found.name}”这个口" if found is not None else "当前这个地址"
        print(f"还没有{where}的密钥。当前使用模拟模型。运行 set-key 存入钥匙串。")
    return 0


def _probe() -> int:
    container = Container.create()
    container.db.initialise()
    resolved = container.resolve_llm()
    try:
        provider = container.rebuild_llm()
        with call_context(purpose="capability_probe", role="系统"):
            capabilities = asyncio.run(provider.probe(context_window=resolved.context_window))
    except LLMError as error:
        print(f"探测失败：{error}")
        return 1
    print(f"模型：{capabilities.model}   接口：{capabilities.base_url}")
    for field, label in CAPABILITIES:
        print(f"  {'支持' if getattr(capabilities, field) else '不支持'}  {label}")
    for note in capabilities.notes:
        print(f"  备注：{note}")
    return 0


def _test() -> int:
    container = Container.create()
    container.db.initialise()
    provider = container.get_llm()
    try:
        with call_context(purpose="connectivity_test", role="系统"):
            result = asyncio.run(
                provider.chat(
                    [{"role": "user", "content": "请只回复四个字：连接成功"}],
                    max_tokens=64,
                    thinking=NO_THINKING,
                )
            )
    except LLMError as error:
        print(f"连接失败：{error}")
        return 1
    print(f"{provider.name} / {result.model}：{result.content}（{result.latency_ms} 毫秒）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
