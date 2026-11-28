/** 把编辑器里的草稿字幕换成一份 ASS 文本 + 贴图位置（给预览用）。 */

import { useEffect, useRef, useState } from 'react'
import {
  getPreviewAss, type PreviewAssBody, type PreviewTexture,
} from '../../api/clientSubtitles'
import type { PreviewEffect } from '../../api/typesEffect'
import type { PreviewHuazi } from '../../api/typesHuazi'
import { debounce } from '../../lib/debounce'
import { gpuEffectsRequested } from '../../preview/gl/flags'

// 后端一次预览只要 5~30ms，250ms 的防抖让"拖描边"要等半秒才看到；
// 改到 150ms，既不会每像素都发请求，手停一下就能看到变化。
const DEBOUNCE_MS = 150
/** 整行特效在后台烘时，隔多久再拉一次预览 */
const EFFECT_RETRY_MS = 1200

export interface PreviewAssState {
  ass: string | null
  /** 金粉/冰雪的粒子贴图（预览里按时间换帧叠上去） */
  textures: PreviewTexture[]
  /** 花字行的整画布 PNG（这些行不在 ASS 里） */
  huazi: PreviewHuazi[]
  /** 整行特效行（金粉/冰雪）的烘焙帧序列（这些行不在 ASS 里） */
  effects: PreviewEffect[]
  /** 还有整行特效在后台烘：界面右上角要提示"动画生成中…" */
  effectsPending: boolean
  /** 还有花字在后台栅格：先显示 ASS 文字，过一会儿补图 */
  huaziPending: boolean
}

const EMPTY: PreviewAssState = {
  ass: null, textures: [], huazi: [], effects: [], effectsPending: false,
  huaziPending: false,
}

export function usePreviewAss(body: PreviewAssBody | null, key: string,
                              quality = 540): PreviewAssState {
  const [state, setState] = useState<PreviewAssState & { quality: number }>(
    { ...EMPTY, quality })
  // 整行特效在后台烘：过一秒再拉一次，直到没有 pending
  const [retry, setRetry] = useState(0)
  // body 每次渲染都是新对象，但 key 只在内容变时变；effect 只认 key。
  const bodyRef = useRef(body)
  bodyRef.current = body

  useEffect(() => {
    const current = bodyRef.current
    if (!current) {
      setState({ ...EMPTY, quality })
      return
    }
    let alive = true
    let retryTimer = 0
    const cancelDebounce = debounce(() => {
      // GPU 特效 flag 关着时绝不带 gl 参数 → 后端行为与以前完全一致
      getPreviewAss(current, gpuEffectsRequested(), quality)
        .then((result) => {
          if (!alive) return
          setState({
            quality,
            ass: result.ass,
            textures: result.textures ?? [],
            huazi: result.huazi ?? [],
            effects: result.effects ?? [],
            effectsPending: Boolean(result.effects_pending),
            huaziPending: Boolean(result.huazi_pending),
          })
          if (result.effects_pending || result.huazi_pending || result.gl_pending) {
            retryTimer = window.setTimeout(() => setRetry((value) => value + 1),
              EFFECT_RETRY_MS)
          }
        })
        .catch(() => {
          // 预览接口挂了不该影响编辑：退回 DOM 预览（ass 为 null）
          if (alive) setState({ ...EMPTY, quality })
        })
    }, DEBOUNCE_MS)
    return () => {
      alive = false
      cancelDebounce()
      window.clearTimeout(retryTimer)
    }
  }, [key, quality, retry])

  // 切档时旧档的烘焙帧立即不显示（ASS/花字先留着），等新档返回
  if (state.quality !== quality) {
    return { ...state, effects: [], effectsPending: true }
  }
  return state
}
