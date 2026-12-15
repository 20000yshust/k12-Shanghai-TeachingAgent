# 作者: Niles Yang，商用必究
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import entries, secrets
from app.config import Settings
from app.db.migrations import LATEST_VERSION
from app.main import build_app
from tests.conftest import make_settings


def test_health_reports_mock_mode_data_location_and_schema(client):
    body = client.get("/api/system/health").json()
    assert body["status"] == "ok"
    assert body["active_provider"] == "mock" and body["is_mock"] is True
    assert body["schema_version"] == LATEST_VERSION and body["students"] == 0
    assert body["database"].endswith("tutor.db")


def test_student_crud_follows_grade_to_stage(client):
    created = client.post(
        "/api/students", json={"name": "王小舟", "grade": 8, "avatar": "🐯"}
    ).json()
    assert created["grade_label"] == "八年级（初二）"
    assert created["stage"] == {"id": "junior_divergence", "name": "初中分化"}
    assert created["onboarding_state"] == "created"

    moved_up = client.patch(f"/api/students/{created['id']}", json={"grade": 10}).json()
    assert moved_up["stage"]["name"] == "高中适应"
    assert moved_up["grade_label"] == "高一"

    second = client.post("/api/students", json={"name": "王小满", "grade": 6}).json()
    assert [item["id"] for item in client.get("/api/students").json()] == [
        created["id"],
        second["id"],
    ]

    assert client.delete(f"/api/students/{created['id']}").status_code == 204
    assert client.get(f"/api/students/{created['id']}").status_code == 404
    assert [item["name"] for item in client.get("/api/students").json()] == ["王小满"]


def test_grade_outside_the_shanghai_range_is_rejected(client):
    assert client.post("/api/students", json={"name": "x", "grade": 5}).status_code == 422
    assert client.post("/api/students", json={"name": "x", "grade": 13}).status_code == 422


def test_boot_meta_covers_every_grade_stage_and_subject(client):
    body = client.get("/api/meta/boot").json()
    assert [grade["value"] for grade in body["grades"]] == [6, 7, 8, 9, 10, 11, 12]
    assert body["grades"][0]["label"] == "六年级（预备班）"
    assert [stage["id"] for stage in body["stages"]] == [
        "junior_foundation",
        "junior_divergence",
        "senior_adaptation",
        "senior_advance",
        "exam_sprint",
    ]
    # 学科按“语数英理化生地史政”的次序给。
    assert [subject["id"] for subject in body["subjects"]] == [
        "math",
        "chinese",
        "english",
        "physics",
        "chemistry",
        "biology",
        "geography",
        "history",
        "politics",
    ]


def test_probe_on_mock_reports_everything_supported(client):
    body = client.post("/api/llm/probe").json()
    assert body["chat"] and body["vision"] and body["json_schema"] and body["embedding"]
    assert body["thinking"] is True
    assert body["is_mock"] is True and body["probed_at"].endswith("Z")


def test_test_chat_is_logged_with_purpose_and_role(client):
    result = client.post("/api/llm/test").json()
    assert "模拟" in result["content"]
    assert result["provider"] == "mock"

    usage = client.get("/api/llm/usage").json()
    assert usage["totals"]["calls"] == 1
    assert usage["totals"]["reasoning_tokens"] == 0
    row = usage["rows"][0]
    assert (row["purpose"], row["role"], row["success"]) == ("connectivity_test", "系统", True)
    assert row["reasoning_tokens"] == 0


def test_usage_can_be_filtered_by_student(client):
    elder = client.post("/api/students", json={"name": "老大", "grade": 8}).json()
    younger = client.post("/api/students", json={"name": "老二", "grade": 6}).json()
    client.post("/api/llm/test")
    client.post("/api/llm/test")

    everything = client.get("/api/llm/usage").json()["totals"]["calls"]
    only_elder = client.get(f"/api/llm/usage?student_id={elder['id']}").json()
    only_younger = client.get(f"/api/llm/usage?student_id={younger['id']}").json()
    assert everything == 2
    # 系统级的调用不属于任何学生。
    assert only_elder["totals"]["calls"] == 0 and only_younger["totals"]["calls"] == 0


def test_settings_round_trip_without_touching_secrets(client):
    before = client.get("/api/settings/llm").json()
    assert before["active_provider"] == "mock"
    assert before["api_key_configured"] is False and before["capabilities"] is None

    saved = client.put(
        "/api/settings/llm",
        json={
            "base_url": "https://example.com/v1/",
            "model": "some-model",
            "context_window": 1000000,
            "use_mock": False,
        },
    ).json()
    assert saved["base_url"] == "https://example.com/v1"
    assert saved["model"] == "some-model" and saved["context_window"] == 1000000
    assert saved["key_host"] == "example.com"


def test_settings_reject_a_base_url_without_scheme(client):
    response = client.put("/api/settings/llm", json={"base_url": "example.com", "model": "m"})
    assert response.status_code == 422


def test_forced_real_without_key_explains_the_problem(tmp_path, monkeypatch):
    monkeypatch.setattr(secrets, "from_keychain", lambda base_url: None)
    with TestClient(build_app(make_settings(tmp_path, llm_provider="openai"))) as client:
        body = client.post("/api/llm/probe").json()
    assert body["chat"] is False
    assert "没有配置密钥" in body["notes"][0]


def test_key_from_env_switches_to_the_real_provider(tmp_path, monkeypatch):
    monkeypatch.setattr(secrets, "from_keychain", lambda base_url: None)
    settings = make_settings(tmp_path, llm_api_key="sk-not-a-real-key")
    with TestClient(build_app(settings)) as client:
        body = client.get("/api/settings/llm").json()
    assert body["active_provider"] == "openai-compatible"
    assert body["api_key_configured"] is True
    assert body["api_key_source"] == secrets.SOURCE_ENV


def test_key_resolution_prefers_env_then_keychain(monkeypatch):
    monkeypatch.setattr(secrets, "from_keychain", lambda base_url: "from-keychain")
    assert secrets.resolve_key("from-env", "https://a.example") == ("from-env", secrets.SOURCE_ENV)
    assert secrets.resolve_key(None, "https://a.example") == (
        "from-keychain",
        secrets.SOURCE_KEYCHAIN,
    )
    monkeypatch.setattr(secrets, "from_keychain", lambda base_url: None)
    assert secrets.resolve_key(None, "https://a.example") == (None, None)


def test_key_host_strips_scheme_and_path():
    assert secrets.host_of("https://api.deepseek.com/v1") == "api.deepseek.com"
    assert secrets.host_of("http://127.0.0.1:8000/") == "127.0.0.1:8000"


def test_reload_picks_up_a_key_stored_after_the_app_started(tmp_path, monkeypatch):
    monkeypatch.setattr(secrets, "from_keychain", lambda base_url: None)
    with TestClient(build_app(make_settings(tmp_path))) as client:
        assert client.get("/api/settings/llm").json()["api_key_configured"] is False
        # 用户在终端把密钥存进了钥匙串，然后回到界面点“我已存好，重新读取”。
        monkeypatch.setattr(secrets, "from_keychain", lambda base_url: "sk-stored-later")
        body = client.post("/api/settings/llm/reload").json()
    assert body["api_key_configured"] is True
    assert body["api_key_source"] == secrets.SOURCE_KEYCHAIN
    assert body["active_provider"] == "openai-compatible"


def test_student_fields_survive_a_round_trip_through_the_database(client):
    """创建和修改之后，必须用新的请求重新读一遍：否则查不出"值没存进数据库"的问题。"""
    created = client.post(
        "/api/students",
        json={
            "name": "王小舟",
            "nickname": "小舟",
            "grade": 8,
            "semester": "2026-2027-1",
            "coach_name": "阿基米德",
            "theme_color": "#e0653a",
            "avatar": "🐼",
            "daily_limit_minutes": 25,
        },
    ).json()
    read_back = client.get(f"/api/students/{created['id']}").json()
    for field in (
        "name",
        "nickname",
        "grade",
        "semester",
        "coach_name",
        "theme_color",
        "avatar",
        "daily_limit_minutes",
        "onboarding_state",
    ):
        assert read_back[field] == created[field], field

    client.patch(
        f"/api/students/{created['id']}",
        json={"coach_name": "欧拉", "avatar": "🦉", "daily_limit_minutes": None},
    )
    read_back = client.get("/api/students").json()[0]
    assert (read_back["coach_name"], read_back["avatar"]) == ("欧拉", "🦉")
    assert read_back["daily_limit_minutes"] is None


def test_env_file_accepts_a_bare_key_and_name_value_lines(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("sk-bare-key\n", encoding="utf-8")
    assert secrets.key_from_env_file(env_file) == "sk-bare-key"
    assert env_file.stat().st_mode & 0o777 == 0o600  # 顺手把权限收紧成只有本人能读

    env_file.write_text('# 注释\nexport DEEPSEEK_API_KEY="sk-quoted"\nOTHER=1\n', encoding="utf-8")
    assert secrets.key_from_env_file(env_file) == "sk-quoted"

    env_file.write_text("TUTOR_LLM_API_KEY='sk-single'\n", encoding="utf-8")
    assert secrets.key_from_env_file(env_file) == "sk-single"

    env_file.write_text("\n", encoding="utf-8")
    assert secrets.key_from_env_file(env_file) is None


def test_key_source_order_is_environment_then_env_file_then_keychain(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("sk-from-file\n", encoding="utf-8")
    assert secrets.resolve_key(None, "https://a.example", env_file) == (
        "sk-from-file",
        secrets.SOURCE_ENV_FILE,
    )
    assert secrets.resolve_key("sk-from-env", "https://a.example", env_file) == (
        "sk-from-env",
        secrets.SOURCE_ENV,
    )
    monkeypatch.setattr(secrets, "from_keychain", lambda base_url: "sk-from-keychain")
    assert secrets.resolve_key(None, "https://a.example", tmp_path / "missing.env") == (
        "sk-from-keychain",
        secrets.SOURCE_KEYCHAIN,
    )


def test_redact_hides_the_key_in_any_output():
    assert secrets.redact("failed with key sk-secret-123", "sk-secret-123") == "failed with key ***"
    assert secrets.redact("no key here", None) == "no key here"


@pytest.mark.parametrize(
    "name",
    [
        "TUTOR_LLM_API_KEY",
        "DEEPSEEK_API_KEY",
        "ZHIPU_API_KEY",
        "GLM_API_KEY",
        "ZHIPU_CODING_API_KEY",
    ],
)
def test_key_can_come_from_either_environment_variable_name(monkeypatch, name):
    monkeypatch.setenv(name, "sk-from-this-variable")
    assert Settings().llm_api_key == "sk-from-this-variable"


def test_an_unrelated_variable_is_not_mistaken_for_the_key(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-something-else")
    assert Settings(llm_api_key=None).llm_api_key is None


def test_the_built_frontend_is_served_by_the_backend_with_spa_fallback(tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>界面</html>", encoding="utf-8")
    (dist / "assets" / "app-abc123.js").write_text("console.log(1)", encoding="utf-8")
    with TestClient(build_app(make_settings(tmp_path / "x", frontend_dist=dist))) as client:
        home = client.get("/")
        practice = client.get("/practice/12")
        script = client.get("/assets/app-abc123.js")
        missing_api = client.get("/api/no-such-thing")
        traversal = client.get("/assets/../../backend/.env")
        outside = client.get("/%2e%2e/%2e%2e/backend/.env")
    assert home.status_code == practice.status_code == 200
    assert home.text == practice.text == "<html>界面</html>"  # 深层路径也回首页，交给界面路由
    assert home.headers["cache-control"] == "no-cache"
    assert script.status_code == 200 and script.text == "console.log(1)"
    assert script.headers["cache-control"] == "max-age=31536000, immutable"
    assert missing_api.status_code == 404 and missing_api.json() == {"detail": "没有这个接口"}
    # 想顺着路径读到项目里的别的文件：一律回首页，不给文件。
    assert traversal.text == outside.text == "<html>界面</html>"


def test_the_default_entry_is_the_standard_glm_one(monkeypatch):
    monkeypatch.delenv("TUTOR_LLM_BASE_URL", raising=False)
    monkeypatch.delenv("TUTOR_LLM_MODEL", raising=False)
    settings = Settings(llm_api_key=None)
    assert settings.llm_base_url == entries.DEFAULT.base_url
    assert settings.llm_model == entries.DEFAULT.model


def test_the_settings_page_lists_the_three_entries(tmp_path, monkeypatch):
    monkeypatch.setattr(secrets, "from_keychain", lambda base_url: None)

    def read(**overrides):
        settings = make_settings(tmp_path, llm_api_key=None, **overrides)
        with TestClient(build_app(settings)) as probe:
            return probe.get("/api/settings/llm").json()

    body = read()
    assert [row["id"] for row in body["entries"]] == ["glm", "glm-coding", "deepseek"]
    assert body["entry"]["id"] == "glm"
    assert body["key_variable"] == "ZHIPU_API_KEY"
    assert body["key_host"] == "open.bigmodel.cn"
    # 换到编程套餐的口：密钥的变量名、钥匙串里记的名下都跟着变。
    body = read(llm_base_url="https://open.bigmodel.cn/api/coding/paas/v4/")
    assert body["entry"]["id"] == "glm-coding"
    assert body["key_variable"] == "ZHIPU_CODING_API_KEY"
    assert body["key_host"] == "open.bigmodel.cn/api/coding"
    # 自己搭的网关：不算三个口里的任何一个，密钥用不限哪一家的那个名字。
    body = read(llm_base_url="https://gw.example/v1")
    assert body["entry"] is None and body["key_variable"] == "TUTOR_LLM_API_KEY"


def test_how_many_requests_go_out_at_once_follows_the_entry_unless_spelled_out(monkeypatch):
    monkeypatch.delenv("TUTOR_MAX_CONCURRENCY", raising=False)
    settings = Settings(llm_api_key=None)
    glm = ("https://open.bigmodel.cn/api/paas/v4", "glm-5.4")
    assert settings.concurrency_for("https://api.deepseek.com", "deepseek-flash") == 24
    assert settings.concurrency_for(*glm) == 5
    monkeypatch.setenv("TUTOR_MAX_CONCURRENCY", "9")
    assert Settings(llm_api_key=None).concurrency_for(*glm) == 9
