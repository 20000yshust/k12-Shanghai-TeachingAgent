# 作者: Niles Yang，商用必究
"""知识库：数据文件的格式、载入的幂等性、家长校对不被覆盖、文件里删掉的知识点退场。"""

from __future__ import annotations

import logging

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select

from app.db.models import (
    KnowledgePoint,
    KpGradeRequirement,
    KpPrerequisite,
    Student,
    StudentKpState,
)
from app.harness import student_model
from app.kb import loader, store
from app.kb.loader import KbData, read, refresh, sync

COUNTS = {6: 52, 7: 33, 8: 33, 9: 30, 10: 42, 11: 31, 12: 9}


def sample() -> dict:
    """一份最小的合格数据：七个年级，各一章一个知识点。"""
    return {
        "subject": "math",
        "region": "测试",
        "grades": [
            {
                "grade": grade,
                "name": f"年级{grade}",
                "chapters": [
                    {
                        "number": 1,
                        "name": "一章",
                        "points": [{"id": f"M{grade}-0101", "name": "知识点"}],
                    }
                ],
            }
            for grade in loader.GRADES
        ],
    }


def with_point(**point) -> dict:
    data = sample()
    data["grades"][0]["chapters"][0]["points"][0].update(point)
    return data


def test_the_shipped_file_covers_all_seven_grades_and_validates():
    data = read()
    assert [item.grade for item in data.grades] == [6, 7, 8, 9, 10, 11, 12]
    assert data.textbook.startswith("沪教版") and data.edition_note and data.sources
    rows = list(data.rows())
    assert len({row.id for row in rows}) == len(rows) == sum(COUNTS.values())
    per_grade = {}
    for row in rows:
        per_grade[row.grade] = per_grade.get(row.grade, 0) + 1
    assert per_grade == COUNTS


def test_the_shipped_file_matches_the_textbook_chapters_that_were_checked():
    data = read()
    # 课本前面加的一章衔接复习，章号是 0；其余章号就是课本上的，四个年级连续排到第 33 章。
    grade_six = [f"{chapter.number} {chapter.name}" for chapter in data.grades[0].chapters]
    assert grade_six == [
        "0 小学学过的数（衔接复习）",
        "1 有理数",
        "2 简单的代数式",
        "3 一元一次方程",
        "4 线段与角",
        "5 比与比例",
        "6 圆与扇形",
        "7 可能性与统计图表",
        "8 圆柱与圆锥",
        "9 二元一次方程组",
    ]
    junior = [chapter for item in data.grades[:4] for chapter in item.chapters]
    assert [chapter.number for chapter in junior if chapter.number] == list(range(1, 34))
    assert [chapter.name for chapter in data.grades[1].chapters] == [
        "整式的加减",
        "整式的乘除",
        "因式分解",
        "分式",
        "图形的运动",
        "一元一次不等式",
        "相交线与平行线",
        "三角形",
        "等腰三角形",
    ]
    assert [chapter.name for chapter in data.grades[2].chapters] == [
        "实数",
        "二次根式",
        "一元二次方程",
        "直角三角形",
        "四边形",
        "平面直角坐标系",
        "一次函数",
        "反比例函数",
    ]
    grade_nine = [f"{chapter.number} {chapter.name}" for chapter in data.grades[3].chapters]
    assert grade_nine == [
        "27 二次函数",
        "28 相似三角形",
        "29 三角初步",
        "30 投影与视图",
        "31 圆",
        "32 抽样与数据分析",
        "33 随机事件的概率",
    ]
    # 小节号和章号对得上：第 21 章的小节是 21.1–21.5。
    quadratic = data.grades[2].chapters[2]
    assert [point.sections for point in quadratic.points] == [f"21.{n}" for n in range(1, 6)]
    senior = [chapter.name for chapter in data.grades[4].chapters]
    assert senior[:5] == [
        "集合与逻辑",
        "等式与不等式",
        "幂、指数与对数",
        "幂函数、指数函数与对数函数",
        "函数的概念、性质及应用",
    ]
    assert senior[8:] == ["复数", "空间直线与平面", "简单几何体", "概率初步"]


def test_defaults_flow_down_from_grade_to_chapter_to_point():
    rows = {row.id: row for row in read().rows()}
    first = rows["M6-0101"]
    assert (first.level, first.tier_cap, first.strand, first.chapter) == (
        "理解",
        6,
        "数与代数",
        "第 1 章 有理数",
    )
    # 说明里带上在哪一册、课本第几节，出题员知道孩子学到哪儿了。
    assert first.description == "六年级上册，课本 1.1"
    assert rows["M6-0904"].description == "六年级下册，课本 9.4"
    assert rows["M6-0001"].description == "小学内容，六年级复习时用"
    assert rows["M6-0701"].strand == "统计与概率"
    assert rows["M6-0302"].requires == ("M6-0301", "M6-0108", "M6-0206")
    assert rows["M10-0601"].description == "必修第二册，课本 6.1"


def test_every_kp_can_be_practised_all_the_way_to_the_top_in_every_grade():
    rows = {row.id: row for row in read().rows()}
    # 上限不卡人：按拔高定位，哪个年级的哪个知识点都能一路练到拔高拓展。
    assert {row.tier_cap for row in rows.values()} == {6}
    assert rows["M6-0001"].tier_cap == 6
    assert rows["M6-0302"].tier_cap == 6  # 一元一次方程及其解法
    assert rows["M7-0301"].tier_cap == 6  # 因式分解
    assert rows["M8-0404"].tier_cap == 6  # 勾股定理及其逆定理
    # 初三到高二默认开到压轴，重点开到拔高拓展。
    assert rows["M9-0204"].tier_cap == 6  # 相似三角形的判定
    assert rows["M10-0502"].tier_cap == 6  # 函数的基本性质
    assert rows["M11-0503"].tier_cap == 6  # 导数的应用
    assert rows["M11-0901"].tier_cap == 6  # 数学建模活动也开到顶
    assert all(row.tier_cap == 6 for row in rows.values() if row.grade == 12)
    assert max(row.tier_cap for row in rows.values()) == student_model.TOP_TIER == 6


def test_a_file_that_breaks_the_rules_is_rejected():
    bad = [
        with_point(requires=["M6-9999"]),  # 先修不在文件里
        with_point(requires=["M6-0101"]),  # 把自己写成先修
        with_point(id="M7-0101"),  # 编号里的年级不对
        with_point(id="M6-0201"),  # 编号里的章不对
        with_point(level="熟练"),  # 没有这种要求程度
        with_point(cap=7),  # 档位超出范围
        with_point(difficulty_tier=1),  # 多写的字段
    ]
    twice = sample()
    twice["grades"][0]["chapters"][0]["points"] *= 2  # 编号重复
    bad.append(twice)
    backwards = sample()
    backwards["grades"][2], backwards["grades"][3] = backwards["grades"][3], backwards["grades"][2]
    bad.append(backwards)  # 年级倒着排：只能从小到大
    misplaced = sample()
    # 章号是 0 的衔接复习章只能排在最前面；放在后面章号就回头了，又没写在哪一册。
    misplaced["grades"][0]["chapters"].append(
        {"number": 0, "name": "衔接复习", "points": [{"id": "M6-0001", "name": "复习"}]}
    )
    bad.append(misplaced)
    wrong = sample()
    wrong["grades"][0]["chapters"].insert(
        0, {"number": 0, "name": "衔接复习", "points": [{"id": "M6-0102", "name": "复习"}]}
    )
    bad.append(wrong)  # 衔接复习章的知识点编号里章序该是 00
    for data in bad:
        with pytest.raises(ValidationError):
            KbData.model_validate(data)


def test_a_subject_may_skip_grades_as_long_as_they_go_up():
    """地理初中只在六、七年级学，高一再接着学：中间的年级可以空着，年级只能从小到大。"""
    gapped = sample()
    del gapped["grades"][3]
    data = KbData.model_validate(gapped)
    assert [item.grade for item in data.grades] == [6, 7, 8, 10, 11, 12]


def test_a_subject_that_starts_later_or_calls_its_chapters_units():
    """物理八年级才有、化学九年级才有：不用凑满七个年级，但得是连着的。
    语文、英语把一章叫“单元”；首字母撞了的学科（化学、语文）在文件里写明编号字母。"""
    physics = sample()
    physics.update(subject="physics", region="测试")
    physics["grades"] = [
        {
            "grade": grade,
            "name": f"年级{grade}",
            "chapters": [
                {
                    "number": 1,
                    "name": "声",
                    "points": [{"id": f"P{grade}-0101", "name": "声音的产生"}],
                }
            ],
        }
        for grade in (8, 9, 10, 11, 12)
    ]
    physics_data = KbData.model_validate(physics)
    assert physics_data.code == "P"
    assert [item.grade for item in physics_data.grades] == [8, 9, 10, 11, 12]
    assert next(physics_data.rows()).chapter == "第 1 章 声"

    chinese = sample()
    chinese.update(subject="chinese", code="Y", unit="单元")
    for grade in chinese["grades"]:
        chinese_point = grade["chapters"][0]["points"][0]
        chinese_point["id"] = chinese_point["id"].replace("M", "Y", 1)
    data = KbData.model_validate(chinese)
    row = next(data.rows())
    assert data.code == "Y" and row.chapter == "第 1 单元 一章"
    assert store.chapter_number(row.chapter) == 1 and store.chapter_name(row.chapter) == "一章"
    # 不写明字母的时候取学科名首字母；两个学科撞了同一个字母的不收。
    assert KbData.model_validate(sample()).code == "M"
    politics = KbData.model_validate({**physics, "subject": "politics"})
    assert politics.code == "P"
    with pytest.raises(ValueError, match="编号字母"):
        loader.check_codes([physics_data, politics])
    with pytest.raises(ValueError, match="编号字母"):
        loader.check_codes([KbData.model_validate(sample()), KbData.model_validate(music_like())])
    loader.check_codes([physics_data, data])  # 不撞的放得下


def music_like() -> dict:
    """和 sample() 一模一样、只换了学科名：首字母还是 M。"""
    data = sample()
    data["subject"] = "music"
    return data


def test_loading_twice_creates_everything_once_and_then_only_updates(container):
    with container.db.session() as db:
        first = sync(db, read())
        second = sync(db, read())
        total = db.scalar(select(func.count()).select_from(KnowledgePoint))
        pairs = db.scalar(select(func.count()).select_from(KpPrerequisite))
        requirements = db.scalar(select(func.count()).select_from(KpGradeRequirement))
    assert first["created"] == total == 230 and second["created"] == 0
    assert second["updated"] == total and first["kept"] == second["kept"] == 0
    assert pairs == first["prerequisites"] == second["prerequisites"] > 100
    assert requirements == total


def test_a_parents_correction_survives_reloading_the_file(container):
    with container.db.session() as db:
        sync(db, read())
        kp = store.get_kp(db, "M6-0302")
        required = store.requirement(db, "M6-0302", 6)
        kp.name = "一元一次方程及其解法（家长改）"
        required.tier_cap = 3  # 家长觉得这个孩子暂时不用练到竞赛
        loader.mark_edited(db, kp, required)

        report = sync(db, read())
        assert store.get_kp(db, "M6-0302").name == "一元一次方程及其解法（家长改）"
        assert store.requirement(db, "M6-0302", 6).tier_cap == 3
        assert report["kept"] == 1 and report["updated"] == 229
        # 没改过的行跟着数据文件走。
        assert store.get_kp(db, "M6-0002").name == "因数与倍数"


def test_the_lookups_the_engine_uses(container):
    with container.db.session() as db:
        sync(db, read())
        assert store.kp_name(db, "M6-0002") == "因数与倍数"
        assert store.kp_name(db, "编的-1") == "编的-1"
        assert len(store.kps_for_grade(db, 12)) == 9
        catalogue = store.catalogue(db, 7)
        assert ("M6-0001", "整数和整除的意义") in catalogue
        assert ("M7-0101", "整式") in catalogue
        assert all(kp_id.startswith(("M6", "M7")) for kp_id, _ in catalogue)
        assert store.tier_cap(db, "M9-0204", 9) == 6
        assert store.tier_cap(db, "M9-0204", 8) is None  # 不是这个年级学的
        assert {kp.id for kp in store.prerequisites(db, "M8-0302")} == {"M8-0203", "M7-0301"}
        # 章名就是课本上的：章号、章名都认得出来。
        chapters = store.chapters_for_grade(db, 6)
        assert [(chapter["number"], chapter["name"]) for chapter in chapters][:3] == [
            (0, "小学学过的数（衔接复习）"),
            (1, "有理数"),
            (2, "简单的代数式"),
        ]


def test_a_review_chapter_in_front_is_numbered_from_zero():
    """课本前面加的一章衔接复习：章号是 0，排在最前面，它的知识点编号里章序记 00。"""
    data = sample()
    chapters = data["grades"][0]["chapters"]
    review = {"number": 0, "name": "衔接复习", "points": [{"id": "M6-0001", "name": "复习"}]}
    chapters.insert(0, review)
    rows = list(KbData.model_validate(data).rows())
    assert [(row.id, row.chapter) for row in rows[:2]] == [
        ("M6-0001", "第 0 章 衔接复习"),
        ("M6-0101", "第 1 章 一章"),
    ]


def test_points_removed_from_the_data_file_retire(container, caplog):
    """数据文件里删掉的知识点退场。没人用、家长也没改过的删掉，连它的要求和先修关系；
    家长改过的、库里还有记录用到的留着，记一条日志。"""
    # 扇形的面积、三元一次方程组、三视图、用频率估计概率。删的是章里的知识点，章本身还在
    # （章少了，后面各章的编号都得跟着变）。
    gone = {"M6-0604", "M6-0904", "M9-0402", "M9-0703"}
    edited, used = "M6-0802", "M6-0703"  # 圆锥、百分数的统计意义
    trimmed = read().model_dump()
    for grade in trimmed["grades"]:
        for chapter in grade["chapters"]:
            chapter["points"] = [
                point for point in chapter["points"] if point["id"] not in gone | {edited, used}
            ]
    assert all(chapter["points"] for grade in trimmed["grades"] for chapter in grade["chapters"])
    smaller = KbData.model_validate(trimmed)
    with container.db.session() as db:
        sync(db, read())
        loader.mark_edited(db, store.get_kp(db, edited))
        student = Student(name="陈舟", grade=6)
        db.add(student)
        db.flush()
        db.add(StudentKpState(student_id=student.id, kp_id=used))
        db.commit()
        with caplog.at_level(logging.WARNING):
            report = refresh(db, smaller)
        assert (report["created"], report["retired"], report["stranded"]) == (0, 4, 2)
        left = set(
            db.scalars(select(KnowledgePoint.id).where(KnowledgePoint.subject == "math")).all()
        )
        assert left == {row.id for row in smaller.rows()} | {edited, used}
        assert store.get_kp(db, "M6-0604") is None
        assert db.get(KpGradeRequirement, ("M9-0402", 9)) is None
        assert db.get(KpPrerequisite, ("M6-0604", "M6-0602")) is None
        assert store.get_kp(db, edited).edited_at is not None
        # 再对一遍还是这样，不会重复数。
        again = refresh(db, smaller)
        assert (again["created"], again["retired"], again["stranded"]) == (0, 0, 2)
    assert (
        "还留着" in caplog.text
        and "家长改过的 1 个" in caplog.text
        and "记录用到的 1 个" in caplog.text
    )


def test_a_point_written_somewhere_in_a_list_or_a_dictionary_counts_as_used():
    """编号嵌在列表、字典里也算用到（每日计划的条目、错题本、练习卷都是这么存的）；
    只是在一段文字里被提到，不算。"""
    ids = {"M6-0801", "M6-0703", "M6-0702"}
    nested = ["M6-0801", {"kp_id": "M6-0703", "inner": [{"kp_ids": ["M6-0702"]}]}]
    assert loader._mentioned(nested, ids) == ids
    assert loader._mentioned("做 M6-0801 的题", ids) == set()
    assert loader._mentioned([{"day": "周一", "kp_id": "M7-0101"}], ids) == set()


# ---------- 别的学科 ----------

COUNTS_BY_SUBJECT = {
    "physics": 175,
    "chemistry": 191,
    "english": 180,
    "chinese": 111,
    "history": 178,
    "politics": 92,
    "geography": 70,
    "biology": 78,
}
# 每一科在哪几个年级有课：物理、化学、生命科学八年级才开；地理、历史、思想政治高三只有复习。
GRADES_BY_SUBJECT = {
    "math": [6, 7, 8, 9, 10, 11, 12],
    "chinese": [6, 7, 8, 9, 10, 11, 12],
    "english": [6, 7, 8, 9, 10, 11, 12],
    "physics": [8, 9, 10, 11, 12],
    "chemistry": [8, 9, 10, 11, 12],
    "history": [6, 7, 8, 9, 10, 11],
    "politics": [6, 7, 8, 9, 10, 11],
    "geography": [6, 7, 10],
    "biology": [8, 9, 10, 11],
}


def test_every_subject_has_its_own_file_and_the_engine_can_tell_them_apart():
    """每个学科各一份文件，一起读、一起校验：编号开头的字母不撞，年级都对得上。"""
    datas = loader.read_all()
    assert [data.subject for data in datas] == [
        "biology",
        "chemistry",
        "chinese",
        "english",
        "geography",
        "history",
        "math",
        "physics",
        "politics",
    ]
    assert {data.subject: data.code for data in datas} == {
        "math": "M",
        "chinese": "Y",  # 语文、化学的首字母都是“化”拼音里的 h/c：语文写明了 Y
        "english": "E",
        "physics": "P",
        "chemistry": "C",
        "history": "H",
        "politics": "D",  # 道德与法治
        "geography": "G",
        "biology": "B",
    }
    for data in datas:
        rows = list(data.rows())
        assert (
            len({row.id for row in rows}) == len(rows) == COUNTS_BY_SUBJECT.get(data.subject, 230)
        )
        grades = sorted({row.grade for row in rows})
        assert grades == GRADES_BY_SUBJECT[data.subject], data.subject
        # 每个年级的章号在编号里是从 1 排起的，不是课本上的章号。
        for row in rows:
            assert row.id.split("-")[0] == f"{data.code}{row.grade}"
        assert data.edition_note and data.sources and data.textbook


def test_a_chapter_whose_number_restarts_in_the_same_grade_carries_the_volume_name():
    """英语每册都从 Unit 1 开始，高三化学两本书都从第 1 章开始，物理高二的章号从 12 回到 1：
    章名前面带上册名，才分得清。章号接着排的（数学、物理九年级）章名照旧，不带册名。"""
    english = loader.read_subject("english")
    labels = list(dict.fromkeys(row.chapter for row in english.rows() if row.grade == 6))
    assert labels[:2] == ["六年级上册 第 1 单元 School life", "六年级上册 第 2 单元 Family ties"]
    assert "六年级下册 第 1 单元 Everyone is different" in labels
    assert "六年级上册 第 7 单元 语法专项：词类（一）" in labels
    chemistry = loader.read_subject("chemistry")
    twelfth = {row.chapter for row in chemistry.rows() if row.grade == 12}
    assert {
        "选择性必修第二册 第 1 章 原子结构与性质",
        "选择性必修第三册 第 1 章 认识有机化学",
    } <= twelfth
    # 高二化学的章号回头了（必修第二册第 5–7 章，选择性必修第一册从第 1 章排起）：也带册名。
    eleventh = {row.chapter for row in chemistry.rows() if row.grade == 11}
    assert {
        "必修第二册 第 5 章 金属及其化合物",
        "选择性必修第一册 第 1 章 化学反应的热效应",
    } <= eleventh
    physics = loader.read_subject("physics")
    ninth = [row for row in physics.rows() if row.grade == 9]
    # 物理九年级从第 10 章排起：编号里的章是它在年级里排第几（第 17 章是第 8 个），章名照课本。
    assert (ninth[0].id, ninth[0].chapter) == ("P9-0101", "第 10 章 内能")
    assert (ninth[-1].id, ninth[-1].chapter) == ("P9-0803", "第 17 章 能量的转移和转化 能源")
    # 物理高二：必修第三册第 9–12 章，选择性必修第一册从第 1 章排起。
    senior = {row.chapter for row in physics.rows() if row.grade == 11}
    assert {
        "必修第三册 第 9 章 静电场",
        "必修第三册 第 12 章 能源与可持续发展",
        "选择性必修第一册 第 1 章 动量",
    } <= senior
    # 从章名里认出章号、名字、册名。
    assert store.chapter_number("选择性必修第三册 第 1 章 认识有机化学") == 1
    assert store.chapter_name("选择性必修第三册 第 1 章 认识有机化学") == "认识有机化学"
    assert store.chapter_volume("选择性必修第三册 第 1 章 认识有机化学") == "选择性必修第三册"
    assert store.chapter_volume("第 1 章 有理数") == ""
    assert store.chapter_name("编的章名") == "编的章名"


def test_chapters_that_share_a_number_must_say_which_volume_they_are_in():
    """一个年级里两章章号相同，又没写在哪一册：不收。"""
    twice = sample()
    twice.update(unit="单元")
    twice["grades"] = [twice["grades"][0]]
    first = twice["grades"][0]["chapters"][0]
    first["points"] = [dict(first["points"][0])]
    copy = {**first, "points": [dict(first["points"][0], id="M6-0201")]}
    twice["grades"][0]["chapters"] = [first, copy]
    with pytest.raises(ValidationError, match="没有接着排"):
        KbData.model_validate(twice)
    first["volume"], copy["volume"] = "上册", "下册"
    data = KbData.model_validate(twice)
    assert [row.chapter for row in data.rows()] == ["上册 第 1 单元 一章", "下册 第 1 单元 一章"]


def test_chapters_whose_numbers_go_backwards_must_say_which_volume_they_are_in():
    """后一册没有接着上一册的章号排（第 2 章后面又是第 1 章），没写在哪一册：不收。
    写明了，每一章前面都带上册名。"""
    back = sample()
    back["grades"] = [back["grades"][0]]
    chapters = back["grades"][0]["chapters"]
    first = dict(chapters[0], number=2, points=[dict(chapters[0]["points"][0], id="M6-0101")])
    second = dict(first, number=1, points=[dict(chapters[0]["points"][0], id="M6-0201")])
    back["grades"][0]["chapters"] = [first, second]
    with pytest.raises(ValidationError, match="没有接着排"):
        KbData.model_validate(back)
    first["volume"], second["volume"] = "必修第二册", "选择性必修第一册"
    data = KbData.model_validate(back)
    assert [row.chapter for row in data.rows()] == [
        "必修第二册 第 2 章 一章",
        "选择性必修第一册 第 1 章 一章",
    ]


def test_the_tree_and_the_catalogues_follow_the_textbook_not_the_chapter_number(client, container):
    """英语两册都从 Unit 1 开始：知识地图、给标注员的清单都按课本顺序排，两册不穿插。"""
    with container.db.session() as db:
        loader.sync(db, loader.read_subject("english"))
    tree = client.get("/api/kb/tree", params={"subject": "english"})
    assert tree.status_code == 200, tree.text
    eighth = next(grade for grade in tree.json() if grade["grade"] == 8)
    numbers = [chapter["number"] for chapter in eighth["chapters"]]
    # 八年级上册 8 个单元、下册 6 个：上册排完才轮到下册。
    assert numbers == [1, 2, 3, 4, 5, 6, 7, 8, 1, 2, 3, 4, 5, 6]
    assert eighth["chapters"][7]["label"].startswith("八年级上册")
    assert eighth["chapters"][8]["label"].startswith("八年级下册")
    with container.db.session() as db:
        # 给标注员的清单：本年级的在前、照课本顺序；以前年级的在后。
        listed = store.catalogue_upto(db, 9, subject="english")
        # 九年级最前，照课本顺序。
        assert [kp_id for kp_id, _ in listed[:3]] == ["E9-0101", "E9-0102", "E9-0201"]
        assert [kp_id for kp_id, _ in listed if kp_id.startswith("E9")] == sorted(
            kp_id for kp_id, _ in listed if kp_id.startswith("E9")
        )
        assert [kp_id for kp_id, _ in listed][-1].startswith("E6-")
        # 标注员看本年级和上一年级：年级从小到大，同一年级里照课本顺序。
        assert store.catalogue(db, 9, subject="english")[0][0] == "E8-0101"
        assert [kp.id for kp in store.kps_in_order(db, 9, subject="english")] == sorted(
            kp.id for kp in store.kps_for_grade(db, 9, subject="english")
        )


def test_the_four_new_subjects_load_their_own_way(container):
    """语文、英语叫“单元”；物理、化学八年级才开始；载进来互不干扰。"""
    with container.db.session() as db:
        for subject in COUNTS_BY_SUBJECT:
            assert (
                loader.sync(db, loader.read_subject(subject))["created"]
                == COUNTS_BY_SUBJECT[subject]
            )
        assert len(store.kps_for_grade(db, 8, subject="physics")) == 37
        assert len(store.kps_for_grade(db, 6, subject="physics")) == 0  # 八年级才开始
        assert (
            store.kps_for_grade(db, 6, subject="chinese")[0].chapter
            == "六年级上册 第 1 单元 草原等"
        )
        chapters = store.chapters_for_grade(db, 6, subject="english")
        assert [chapter["key"] for chapter in chapters][:8] == [
            "六年级上册 第 1 单元 School life",
            "六年级上册 第 2 单元 Family ties",
            "六年级上册 第 3 单元 Food",
            "六年级上册 第 4 单元 Sports",
            "六年级上册 第 5 单元 Animals and us",
            "六年级上册 第 6 单元 Travelling around China",
            "六年级上册 第 7 单元 语法专项：词类（一）",
            "六年级上册 第 8 单元 语法专项：句子与时态（一）",
        ]
        assert chapters[0]["volume"] == "六年级上册" and chapters[0]["label"] == chapters[0]["key"]
        # 数学是这会儿才载进来的：新建 230 个，别的学科的行不动。
        assert loader.sync(db, read())["created"] == 230
        assert (
            len(db.scalars(select(KnowledgePoint).where(KnowledgePoint.subject == "chinese")).all())
            == 111
        )


def test_every_subject_says_what_has_to_be_learned_first():
    """各科都写了先后关系。语文、英语、物理、化学和后来四科是新录的：先修一定排在课本上前面，所以不会成环；
    每科挑一条关键链条盯着，免得以后改文件把编号改错。"""
    chains = {
        "math": ("M6-0302", "M6-0108"),  # 一元一次方程的解法，要先会有理数的混合运算
        "physics": ("P9-0302", "P9-0205"),  # 欧姆定律，要先会串并联电路里电流、电压的特点
        "chemistry": ("C11-0607", "C11-0604"),  # 盐类水解，要先会弱电解质的电离平衡
        "english": ("E7-1501", "E6-1601"),  # 现在完成时，要先会一般过去时
        "chinese": ("Y12-0302", "Y10-0502"),  # 《陈情表》这一组，要先读过《赤壁赋》《登泰山记》
        "history": ("H7-0103", "H7-0102"),  # 盛唐气象，要先知道从贞观之治到开元盛世
        "politics": ("D8-0602", "D8-0601"),  # 公民义务，要先懂公民权利
        "geography": ("G10-0202", "G10-0201"),  # 大气受热过程，要先知道大气怎么分层
        "biology": ("B10-0601", "B10-0501"),  # 分离定律，要先会减数分裂
    }
    # 关系条数的下限：哪一科不小心被整段删掉，这里会先叫。
    floors = {
        "math": 250,
        "physics": 200,
        "chemistry": 250,
        "english": 200,
        "chinese": 30,
        "history": 100,
        "politics": 40,
        "geography": 45,
        "biology": 40,
    }
    for data in loader.read_all():
        rows = list(data.rows())
        by_id = {row.id: row for row in rows}
        later, earlier = chains[data.subject]
        assert earlier in by_id[later].requires, data.subject
        edges = [need for row in rows for need in row.requires]
        assert len(edges) >= floors[data.subject], data.subject
        if data.subject == "math":
            continue  # 数学有两条指向后面章节的，一直是这样
        seen: set[str] = set()
        for row in rows:
            assert set(row.requires) <= seen, (data.subject, row.id)
            seen.add(row.id)
        # 录了关系，“接着学”才给得出来：每科都有相当一部分知识点，被别的知识点当成先修。
        assert len(set(edges)) >= len(rows) // 6, data.subject
