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
