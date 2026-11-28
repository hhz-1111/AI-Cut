/**
 * 成片流水线版本，必须和后端 `api/export_support.RENDER_REVISION` 一致。
 *
 * 字幕量测/ASS 写法/角标逻辑有实质变化时两边一起 +1：旧成片的 render_key 不带新版本号，
 * 前端就不会拿它当"可复用"，自动出片/手动预览会重新渲染，而不是继续播旧片子。
 */
export const RENDER_REVISION = 'r10'

/** 后端写进 output.render_key 的前缀，例如 `rev=r2;logo=1;warning=tencent`。 */
export const RENDER_KEY_PREFIX = `rev=${RENDER_REVISION};`
