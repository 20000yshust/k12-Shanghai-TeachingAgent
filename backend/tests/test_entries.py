# 作者: Niles Yang，商用必究
"""三个接入口：地址、模型名、密钥的变量名只在一处定义，按地址认得出是哪个口。"""

from app import entries

GLM = "https://open.bigmodel.cn/api/paas/v4"
CODING = "https://open.bigmodel.cn/api/coding/paas/v4"


def test_there_are_three_entries_and_the_standard_glm_one_is_the_default():
    assert [entry.id for entry in entries.ENTRIES] == ["glm", "glm-coding", "deepseek"]
    assert entries.DEFAULT is entries.ENTRIES[0]
    assert len({entry.key for entry in entries.ENTRIES}) == 3  # 三个口各用各的变量名


def test_an_address_is_matched_to_its_entry_ignoring_case_and_the_last_slash():
    assert entries.match(CODING + "/").id == "glm-coding"
    assert entries.match("https://OPEN.bigmodel.cn/api/paas/v4").id == "glm"
    assert entries.match("https://api.deepseek.com").id == "deepseek"
    assert entries.match("https://gw.example/v1") is None
    assert entries.match("  ") is None


def test_the_coding_plan_address_is_told_from_the_standard_one_by_its_path():
    assert entries.coding_plan(CODING)
    assert entries.coding_plan(CODING + "/")
    assert not entries.coding_plan(GLM)
    assert not entries.coding_plan("https://api.deepseek.com")
    # 没写协议头也认得出。
    assert entries.coding_plan("open.bigmodel.cn/api/coding/paas/v4")
    assert not entries.coding_plan("open.bigmodel.cn/api/paas/v4")


def test_the_host_ignores_case_credentials_and_the_path():
    assert entries.host_of("https://User:PW@API.DeepSeek.com/v1") == "api.deepseek.com"
    assert entries.host_of("api.deepseek.com") == "api.deepseek.com"
    assert entries.host_of("http://127.0.0.1:8000/") == "127.0.0.1:8000"
    assert entries.host_of("  ") == ""


def test_the_glm_entries_default_to_glm_5_3_flash():
    glm = [entry for entry in entries.ENTRIES if entry.id.startswith("glm")]
    assert len(glm) == 2
    assert {entry.model for entry in glm} == {"glm-5.3-flash"}
