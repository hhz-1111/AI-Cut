/**
 * 只给 `scripts/bench/gl_preview_check.mjs` 用的打包配置：把 GL 模块打成 iife 单文件，
 * 好让无头浏览器的 harness 用**同步内联脚本**跑完（`--dump-dom` 一定拿得到结果）。
 * 不进产品构建，产物落临时目录。
 *
 * 环境变量：GL_ENTRY = 入口 ts 路径；GL_NAME = iife 全局名；GL_BUNDLE_OUT = 输出目录。
 */
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const webRoot = path.resolve(here, "../../apps/web");

export default {
  root: webRoot,
  logLevel: "warn",
  publicDir: false,
  build: {
    outDir: process.env.GL_BUNDLE_OUT,
    emptyOutDir: true,
    minify: false,
    target: "es2022",
    lib: {
      entry: process.env.GL_ENTRY,
      formats: ["iife"],
      name: process.env.GL_NAME,
      fileName: () => `${process.env.GL_NAME}.js`,
    },
  },
};
