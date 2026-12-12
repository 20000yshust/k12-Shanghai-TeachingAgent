import { useEffect, useRef, useState } from "react";

/** 选一张照片：手机上直接调相机，电脑上选文件。选完先给个预览。 */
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

  return (
    <div className="stack compact">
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
      {picked && (
        <div className="row wrap">
          <button
            type="button"
            className="button ghost"
            onClick={() => input.current?.click()}
          >
            换一张
          </button>
        </div>
      )}
      <p className="muted small">{hint}</p>
    </div>
  );
}
