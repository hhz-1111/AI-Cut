/**
 * JASSUB（libass 的 WASM 版）的加载入口。
 *
 * 单独一个文件是为了让主包**不**直接吃进 2MB 的 wasm：只有真正要看字幕预览时
 * 才动态 import。worker / wasm 的地址走 Vite 的资源导入，构建后是本地文件，
 * 不依赖任何 CDN（离线安装包能用）。
 */

import workerUrl from 'jassub/dist/worker/worker.js?worker&url'
import wasmUrl from 'jassub/dist/wasm/jassub-worker.wasm?url'
import modernWasmUrl from 'jassub/dist/wasm/jassub-worker-modern.wasm?url'

export interface JassubAssets {
  workerUrl: string
  wasmUrl: string
  modernWasmUrl: string
}

export const JASSUB_ASSETS: JassubAssets = { workerUrl, wasmUrl, modernWasmUrl }

type JassubModule = typeof import('jassub')

let pending: Promise<JassubModule['default']> | null = null

/** 懒加载 JASSUB 本体（同一进程只 import 一次）。 */
export function loadJassub(): Promise<JassubModule['default']> {
  if (!pending) {
    pending = import('jassub').then((module) => module.default).catch((exc: unknown) => {
      pending = null
      throw exc
    })
  }
  return pending
}
