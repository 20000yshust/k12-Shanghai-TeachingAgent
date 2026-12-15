// 作者: Niles Yang，商用必究
import react from "@vitejs/plugin-react";
import { defineConfig, type Plugin } from "vite";

/** 打出来的每个界面文件（脚本、样式表）开头写上作者和版权。源码里的水印压缩时会被去掉，所以等压缩完再写。 */
function watermark(): Plugin {
  const line = "/*! 作者: Niles Yang，商用必究 */\n";
  return {
    name: "tutor-watermark",
    enforce: "post",
    generateBundle(_options, bundle) {
      for (const file of Object.values(bundle)) {
        if (file.type === "chunk") file.code = line + file.code;
        else if (file.type === "asset" && file.fileName.endsWith(".css")) {
          const css =
            typeof file.source === "string"
              ? file.source
              : new TextDecoder().decode(file.source);
          file.source = line + css;
        }
      }
    },
  };
}

// 开发时页面在 5173，接口转发给 8000 上的后端，这样页面和接口同源，不用处理跨域。
export default defineConfig({
  plugins: [react(), watermark()],
  server: {
    port: 5173,
    proxy: {
      "/api": { target: "http://127.0.0.1:8000" },
    },
  },
});
