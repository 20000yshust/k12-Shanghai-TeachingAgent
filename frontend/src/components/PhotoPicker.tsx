// 作者: Niles Yang，商用必究
import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import { useFeatures } from "../boot";
import QrCode from "./QrCode";

/** 选一张照片：手机上直接调相机，电脑上选文件、拖进来、Ctrl/⌘+V 粘贴，或者让手机拍了传过来。 */
export default function PhotoPicker({
  button,
  hint,
  onPick,
}: {
  button: string;
  hint: string;
  onPick: (file: File) => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const [preview, setPreview] = useState("");
  const [picked, setPicked] = useState<File | null>(null);
  const [phoneOpen, setPhoneOpen] = useState(false);
  const [dragging, setDragging] = useState(false);
  // 手机传图是能关的功能：关着的时候这个入口不显示。
  const mobileOn = useFeatures()("mobile");

  function changed(file: File | undefined) {
    if (!file) return;
    if (preview) URL.revokeObjectURL(preview);
    setPreview(URL.createObjectURL(file));
    setPicked(file);
    onPick(file);
  }

  // 换照片、离开页面时把预览用的地址还回去。
  useEffect(
    () => () => {
      if (preview) URL.revokeObjectURL(preview);
    },
    [preview],
  );

  // 截图或复制的图片，直接粘贴进来。
  useEffect(() => {
    function onPaste(event: ClipboardEvent) {
      const item = Array.from(event.clipboardData?.items ?? []).find((entry) =>
        entry.type.startsWith("image/"),
      );
      const file = item?.getAsFile();
      if (file) changed(file);
    }
    window.addEventListener("paste", onPaste);
    return () => window.removeEventListener("paste", onPaste);
    // changed 每次渲染都是新函数，粘贴只需要最新的一份。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [preview]);

  return (
    <div
      className={dragging ? "stack compact drop-active" : "stack compact"}
      onDragOver={(event) => {
        event.preventDefault();
        setDragging(true);
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={(event) => {
        event.preventDefault();
        setDragging(false);
        const file = Array.from(event.dataTransfer.files).find((entry) =>
          entry.type.startsWith("image/"),
        );
        changed(file);
      }}
    >
      <input
        ref={input}
        type="file"
        accept="image/*"
        capture="environment"
        hidden
        onChange={(event) => changed(event.target.files?.[0])}
      />
      {preview ? (
        <img className="photo-preview" src={preview} alt="拍的照片" />
      ) : (
        <button
          type="button"
          className="picker"
          onClick={() => input.current?.click()}
        >
          <span className="picker-mark">📷</span>
          <span>{button}</span>
        </button>
      )}
      <div className="row wrap">
        {picked && (
          <button
            type="button"
            className="button ghost"
            onClick={() => input.current?.click()}
          >
            换一张
          </button>
        )}
        {mobileOn && (
          <button
            type="button"
            className="button ghost"
            onClick={() => setPhoneOpen((open) => !open)}
          >
            {phoneOpen ? "收起手机传图" : "📱 用手机拍"}
          </button>
        )}
      </div>
      {phoneOpen && (
        <PhoneInbox
          onTake={(file) => {
            changed(file);
            setPhoneOpen(false);
          }}
        />
      )}
      <p className="muted small">
        {hint}也可以把图片拖进来，或截图后直接粘贴（Ctrl/⌘+V）。
      </p>
    </div>
  );
}

/** 手机和电脑在同一个 Wi-Fi：手机打开下面的网址拍照，照片会出现在这里，点一下就用。 */
function PhoneInbox({ onTake }: { onTake: (file: File) => void }) {
  const [url, setUrl] = useState("");
  const [lan, setLan] = useState(true);
  const [rows, setRows] = useState<{ name: string; url: string }[]>([]);
  const [error, setError] = useState("");

  useEffect(() => {
    api.mobile
      .info()
      .then((info) => {
        setUrl(info.url);
        setLan(info.lan);
      })
      .catch(() => setError("取不到手机传图的网址"));
  }, []);

  useEffect(() => {
    let live = true;
    const look = () =>
      api.mobile
        .inbox()
        .then((next) => live && setRows(next))
        .catch(() => {});
    void look();
    const timer = window.setInterval(look, 3000);
    return () => {
      live = false;
      window.clearInterval(timer);
    };
  }, []);

  return (
    <div className="card compact stack">
      <p>
        手机和这台电脑连<strong>同一个 Wi-Fi</strong>
        ，用手机相机对着这个码，点开就是； 也可以用手机浏览器打开下面的网址：
      </p>
      <div className="phone-link">
        {url && lan && <QrCode text={url} label="手机传图的网址的二维码" />}
        <p>
          <code className="phone-url">{url || "……"}</code>
        </p>
      </div>
      {!lan && (
        <p className="banner warn">
          没找到局域网地址，请确认电脑已连上 Wi-Fi，并且是用启动脚本打开的应用。
        </p>
      )}
      <div className="row wrap">
        <button
          type="button"
          className="button ghost"
          onClick={() =>
            void api.mobile
              .renew()
              .then((info) => setUrl(info.url))
              .catch(() => setError("换网址没成功"))
          }
        >
          换一个网址（旧的失效）
        </button>
      </div>
      {error && <p className="banner danger">{error}</p>}
      {rows.length === 0 ? (
        <p className="muted small">手机传来的照片会出现在这里……</p>
      ) : (
        <div className="row wrap">
          {rows.map((row) => (
            <button
              key={row.name}
              type="button"
              className="chip"
              onClick={() =>
                void api.mobile
                  .take(row.name)
                  .then(onTake)
                  .catch((reason) => setError(String(reason)))
              }
            >
              <img src={row.url} alt="手机传来的照片" height={72} />
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
