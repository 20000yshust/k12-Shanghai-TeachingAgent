# 作者: Niles Yang，商用必究
"""密钥按服务商分开：DeepSeek 的密钥不发给智谱，智谱的密钥也不发给 DeepSeek。"""

from app import secrets

DEEPSEEK = "https://api.deepseek.com"
ZHIPU = "https://open.bigmodel.cn/api/paas/v4"


def test_a_bare_key_in_the_env_file_is_deepseek_s_and_is_never_sent_to_zhipu(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("sk-deepseek\n", encoding="utf-8")
    assert secrets.key_from_env_file(env_file, DEEPSEEK) == "sk-deepseek"
    assert secrets.key_from_env_file(env_file, ZHIPU) is None
    assert secrets.resolve_key(None, ZHIPU, env_file) == (None, None)


def test_each_vendor_s_key_goes_only_to_its_own_address(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("DEEPSEEK_API_KEY=sk-ds\nZHIPU_API_KEY=sk-zp\n", encoding="utf-8")
    assert secrets.key_from_env_file(env_file, DEEPSEEK) == "sk-ds"
    assert secrets.key_from_env_file(env_file, ZHIPU) == "sk-zp"
    # 自己搭的网关：只认不限哪一家 names 的那一种。
    env_file.write_text("TUTOR_LLM_API_KEY=sk-any\n", encoding="utf-8")
    assert secrets.key_from_env_file(env_file, "https://gw.example/v1") == "sk-any"


def test_an_environment_key_of_one_vendor_is_not_sent_to_another(monkeypatch, tmp_path):
    none = tmp_path / "none.env"
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-ds")
    # 认得出这把密钥来自 DeepSeek 的变量，就不发给智谱。
    assert secrets.resolve_key("sk-ds", ZHIPU, none) == (None, None)
    assert secrets.resolve_key("sk-ds", DEEPSEEK, none) == ("sk-ds", secrets.SOURCE_ENV)
    monkeypatch.setenv("ZHIPU_API_KEY", "sk-zp")
    assert secrets.resolve_key("sk-zp", ZHIPU, none) == ("sk-zp", secrets.SOURCE_ENV)


CODING = "https://open.bigmodel.cn/api/coding/paas/v4"


def test_the_two_zhipu_entries_keep_separate_keys(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("ZHIPU_API_KEY=std\nZHIPU_CODING_API_KEY=plan\n", encoding="utf-8")
    assert secrets.key_from_env_file(env_file, ZHIPU) == "std"
    assert secrets.key_from_env_file(env_file, CODING) == "plan"


def test_a_coding_plan_key_stays_on_the_coding_plan_address_and_the_other_way_round(
    monkeypatch, tmp_path
):
    none = tmp_path / "none.env"
    monkeypatch.setenv("ZHIPU_CODING_API_KEY", "plan")
    assert secrets.resolve_key("plan", ZHIPU, none) == (None, None)
    assert secrets.resolve_key("plan", CODING, none) == ("plan", secrets.SOURCE_ENV)
    monkeypatch.setenv("ZHIPU_API_KEY", "std")
    # 配置先读到的是另一个口的那一把时，也找得到这个口自己的。
    assert secrets.resolve_key("plan", ZHIPU, none) == ("std", secrets.SOURCE_ENV)
    assert secrets.resolve_key("std", CODING, none) == ("plan", secrets.SOURCE_ENV)


def test_a_deepseek_key_in_the_file_is_not_sent_to_either_zhipu_entry(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("sk-bare\nDEEPSEEK_API_KEY=sk-ds\n", encoding="utf-8")
    assert secrets.key_from_env_file(env_file, ZHIPU) is None
    assert secrets.key_from_env_file(env_file, CODING) is None


def test_saving_a_key_writes_the_variable_name_of_that_entry(tmp_path):
    env_file = tmp_path / ".env"
    assert (
        secrets.save_key_to_env("plan-key", base_url=CODING, path=env_file)
        == "ZHIPU_CODING_API_KEY"
    )
    assert secrets.save_key_to_env("std-key", base_url=ZHIPU, path=env_file) == "ZHIPU_API_KEY"
    assert secrets.save_key_to_env("ds-key", base_url=DEEPSEEK, path=env_file) == "DEEPSEEK_API_KEY"
    assert env_file.read_text(encoding="utf-8") == (
        "ZHIPU_CODING_API_KEY=plan-key\nZHIPU_API_KEY=std-key\nDEEPSEEK_API_KEY=ds-key\n"
    )
    # 同一个口再存一把是换掉原来那一行，不多出一行。
    secrets.save_key_to_env("plan-key-2", base_url=CODING + "/", path=env_file)
    text = env_file.read_text(encoding="utf-8")
    assert text.count("ZHIPU_CODING_API_KEY=") == 1 and "plan-key-2" in text


def test_the_two_zhipu_entries_have_separate_places_in_the_keychain():
    assert secrets.keychain_account(ZHIPU) == "open.bigmodel.cn"
    assert secrets.keychain_account(CODING) == "open.bigmodel.cn/api/coding"
    assert secrets.keychain_account(DEEPSEEK) == "api.deepseek.com"
