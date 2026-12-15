// 作者: Niles Yang，商用必究
import { useEffect, useState } from "react";
import { api, describeError } from "../api";
import type {
  Capabilities,
  LlmSettings,
  LlmSettingsInput,
  TestChat,
} from "../types";

type Check =
  | { kind: "idle" }
  | { kind: "running"; label: string }
  | { kind: "error"; message: string };

type Flag =
  "chat" | "vision" | "json_schema" | "json_object" | "embedding" | "thinking";

const CAPABILITIES: { flag: Flag; label: string; why: string }[] = [
  { flag: "chat", label: "对话", why: "最基本的能力" },
  { flag: "vision", label: "读图", why: "录入试卷、批改手写解答都靠它" },
  { flag: "json_schema", label: "JSON Schema", why: "结构化输出最稳的方式" },
  { flag: "json_object", label: "JSON Object", why: "退一步的结构化输出方式" },
  {
    flag: "thinking",
    label: "思考模式",
    why: "批改和诊断时让模型先想再答，更准但更慢",
  },
  {
    flag: "embedding",
    label: "向量",
    why: "记忆检索要用；没有的话可以之后用本地模型补",
  },
];

const EMPTY_FORM: LlmSettingsInput = {
  base_url: "",
  model: "",
  embedding_model: null,
  context_window: null,
  use_mock: false,
};

function formOf(settings: LlmSettings): LlmSettingsInput {
  return {
    base_url: settings.base_url,
    model: settings.model,
    embedding_model: settings.embedding_model,
    context_window: settings.context_window,
    use_mock: settings.use_mock,
  };
}

// 向量这一项单独处理：显示"未配置"而不是"不支持"，因为多半是没填向量模型，不是接口拒绝了它。
function labelFor(capabilities: Capabilities, flag: Flag): string {
  if (capabilities[flag]) return "支持";
  return flag === "embedding" ? "未配置" : "不支持";
}

export default function SettingsPage() {
  const [settings, setSettings] = useState<LlmSettings | null>(null);
  const [form, setForm] = useState<LlmSettingsInput>(EMPTY_FORM);
  const [check, setCheck] = useState<Check>({ kind: "idle" });
  const [testResult, setTestResult] = useState<TestChat | null>(null);
  const [capabilities, setCapabilities] = useState<Capabilities | null>(null);
  const [saved, setSaved] = useState(false);
  const [keyDraft, setKeyDraft] = useState("");

  // 第二个参数为 false 时保留界面上已有的探测结果：模拟模式下设置里不带能力信息，
  // 探测后再刷新设置会把刚拿到的结果清掉。
  function adopt(next: LlmSettings, withCapabilities = true) {
    setSettings(next);
    setForm(formOf(next));
    if (withCapabilities) setCapabilities(next.capabilities);
  }

  useEffect(() => {
    api.llm
      .settings()
      .then(adopt)
      .catch((error) =>
        setCheck({ kind: "error", message: describeError(error) }),
      );
  }, []);

  async function run(label: string, action: () => Promise<void>) {
    setCheck({ kind: "running", label });
    setSaved(false);
    try {
      await action();
      setCheck({ kind: "idle" });
    } catch (error) {
      setCheck({ kind: "error", message: describeError(error) });
    }
  }

  const busy = check.kind === "running";

  if (!settings) {
    return (
      <>
        <h1 className="page-title">模型接入</h1>
        {check.kind === "error" && (
          <p className="banner danger">{check.message}</p>
        )}
      </>
    );
  }

  const backendDir = settings.env_file.replace(/\/\.env$/, "");
  const setKeyCommand = `cd "${backendDir}" && uv run python -m app.cli set-key`;
  const modeLocked = settings.mode !== "auto";

  return (
    <div className="settings-page">
      <h1 className="page-title">模型接入</h1>

      {settings.active_provider === "mock" ? (
        <p className="banner warn">
          当前使用<strong>模拟模型</strong>
          。它返回的是结构合法的示例数据，用来在没有密钥时把流程跑通。
          {!settings.api_key_configured && settings.entry && (
            <>
              还没有存“{settings.entry.name}
              ”这个口的密钥，在下面“密钥”里存一下就有了。
            </>
          )}
          {modeLocked && ` 环境变量把模式固定成了“${settings.mode}”。`}
        </p>
      ) : (
        <p className="banner ok">
          当前使用真实模型 <strong>{settings.model}</strong>
          {settings.entry && `，走的是“${settings.entry.name}”这个口`}（
          {settings.api_key_source}）。
        </p>
      )}

      {check.kind === "error" && (
        <p className="banner danger">{check.message}</p>
      )}

      <section className="card">
        <h2>接入设置</h2>
        <p className="muted">
          三个接入口，点一下就换过去。三个口的密钥各存各的、互不通用，换过去以后记得存那一个口的密钥。
        </p>
        <div className="entry-list">
          {settings.entries.map((entry) => {
            const current = settings.entry?.id === entry.id;
            return (
              <button
                key={entry.id}
                type="button"
                className={current ? "entry selected" : "entry"}
                disabled={busy || current}
                onClick={() =>
                  run(`正在换到${entry.name}`, async () => {
                    // 换了口，上一个口的测试结果不再算数。
                    setTestResult(null);
                    adopt(
                      await api.llm.saveSettings({
                        ...form,
                        base_url: entry.base_url,
                        model: entry.model,
                      }),
                    );
                    setSaved(true);
                  })
                }
              >
                <span className="row between wrap">
                  <strong>{entry.name}</strong>
                  <span className="muted small">
                    {current ? "当前用的口 · " : ""}
                    模型 {entry.model}
                  </span>
                </span>
                <span className="muted small">{entry.note}</span>
                <span className="muted small">地址 {entry.base_url}</span>
              </button>
            );
          })}
        </div>
        <p className="muted small">
          也可以自己填别的 OpenAI 兼容接口；模型名以服务商列出的名字为准。
        </p>
        <div className="grid-2">
          <label className="field">
            <span>接口地址</span>
            <input
              value={form.base_url}
              placeholder="https://open.bigmodel.cn/api/paas/v4"
              onChange={(event) =>
                setForm({ ...form, base_url: event.target.value })
              }
            />
          </label>
          <label className="field">
            <span>模型名</span>
            <input
              value={form.model}
              placeholder="服务商列出的模型名"
              onChange={(event) =>
                setForm({ ...form, model: event.target.value })
              }
            />
          </label>
          <label className="field">
            <span>向量模型名（可选）</span>
            <input
              value={form.embedding_model ?? ""}
              onChange={(event) =>
                setForm({
                  ...form,
                  embedding_model: event.target.value.trim() || null,
                })
              }
            />
          </label>
          <label className="field">
            <span>上下文长度（可选，token）</span>
            <input
              type="number"
              min={1}
              value={form.context_window ?? ""}
              onChange={(event) =>
                setForm({
                  ...form,
                  context_window: event.target.value
                    ? Number(event.target.value)
                    : null,
                })
              }
            />
          </label>
        </div>
        <label className="checkbox">
          <input
            type="checkbox"
            checked={form.use_mock}
            onChange={(event) =>
              setForm({ ...form, use_mock: event.target.checked })
            }
          />
          <span>
            即使有密钥，也使用模拟模型
            {modeLocked && "（已被环境变量固定，这里改了不起作用）"}
          </span>
        </label>
        <div className="row">
          <button
            className="button primary"
            disabled={busy || !form.base_url || !form.model}
            onClick={() =>
              run("保存中", async () => {
                adopt(await api.llm.saveSettings(form));
                setSaved(true);
              })
            }
          >
            保存
          </button>
          {saved && <span className="muted">已保存</span>}
        </div>
      </section>

      <section className="card">
        <h2>密钥</h2>
        {settings.api_key_configured ? (
          <p>
            <span className="badge ok">已配置</span> 来源：
            {settings.api_key_source}，记在这个口的名下{" "}
            <code>{settings.key_host}</code>
          </p>
        ) : (
          <>
            <p className="muted">
              密钥只存在这台电脑上，不进代码，也不进数据目录；只会发给现在用的这个口的地址。最简单：直接粘贴到下面保存。
            </p>
            <div className="row wrap">
              <input
                type="password"
                autoComplete="off"
                value={keyDraft}
                placeholder="粘贴这个口的 API Key"
                onChange={(event) => setKeyDraft(event.target.value)}
              />
              <button
                className="button primary"
                disabled={busy || !keyDraft.trim()}
                onClick={() =>
                  run("保存密钥", async () => {
                    adopt(await api.llm.saveKey(keyDraft.trim()));
                    setKeyDraft("");
                  })
                }
              >
                保存密钥
              </button>
            </div>
            <p className="muted small">也可以用下面两种方式：</p>
            <ol className="steps">
              <li>
                推荐，只在苹果电脑上可用。在终端运行下面的命令，按提示粘贴密钥。输入时不显示，存进
                macOS 钥匙串。
                <pre>{setKeyCommand}</pre>
              </li>
              <li>
                或者把密钥写进这个文件，一行一个，写成“变量名=密钥”。Windows{" "}
                上没有钥匙串，用这一种：
                <pre>{settings.env_file}</pre>
                现在
                {settings.entry
                  ? `用的是“${settings.entry.name}”这个口，`
                  : "这个地址"}
                要写 <code>{settings.key_variable}=你的密钥</code>
                。三个口各用各的名字（
                {settings.entries.map((entry) => entry.key).join("、")}
                ），可以都放在这个文件里，互不干扰。
              </li>
            </ol>
          </>
        )}
        <div className="row">
          <button
            className="button"
            disabled={busy}
            onClick={() =>
              run("重新读取密钥", async () => {
                adopt(await api.llm.reload());
              })
            }
          >
            我已存好，重新读取
          </button>
        </div>
      </section>

      <section className="card">
        <h2>检查</h2>
        <p className="muted">探测会发五次很小的请求，总共一千个 token 左右。</p>
        <div className="row">
          <button
            className="button"
            disabled={busy}
            onClick={() =>
              run("连接中", async () => {
                setTestResult(await api.llm.test());
              })
            }
          >
            测试连接
          </button>
          <button
            className="button"
            disabled={busy}
            onClick={() =>
              run("探测中", async () => {
                setCapabilities(await api.llm.probe());
                adopt(await api.llm.settings(), false);
              })
            }
          >
            能力探测
          </button>
          {busy && (
            <span className="muted">
              {check.kind === "running" ? check.label : ""}
            </span>
          )}
        </div>

        {testResult && (
          <div className="result">
            <div className="muted">
              {testResult.provider} · {testResult.model} ·{" "}
              {testResult.latency_ms} 毫秒 ·{" "}
              {testResult.input_tokens + testResult.output_tokens} token
            </div>
            <p>“{testResult.content}”</p>
          </div>
        )}

        {capabilities && (
          <>
            <table className="data">
              <thead>
                <tr>
                  <th>能力</th>
                  <th>结果</th>
                  <th>说明</th>
                </tr>
              </thead>
              <tbody>
                {CAPABILITIES.map(({ flag, label, why }) => (
                  <tr key={flag}>
                    <td>{label}</td>
                    <td>
                      <span
                        className={
                          capabilities[flag]
                            ? "badge ok"
                            : flag === "embedding"
                              ? "badge muted"
                              : "badge danger"
                        }
                      >
                        {labelFor(capabilities, flag)}
                      </span>
                    </td>
                    <td className="muted">{why}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="muted">
              探测时间 {capabilities.probed_at}
              {capabilities.is_mock &&
                "（模拟模型报告全部支持，这只说明流程是通的）"}
            </p>
            {capabilities.notes.length > 0 && (
              <ul className="notes">
                {capabilities.notes.map((note) => (
                  <li key={note}>{note}</li>
                ))}
              </ul>
            )}
          </>
        )}
      </section>
    </div>
  );
}
