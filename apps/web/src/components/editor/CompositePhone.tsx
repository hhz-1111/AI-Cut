/**
 * 编辑器顶部的「成片预览」手机：按播放头把最终画面合出来，也是整个编辑器唯一的主播放器。
 *
 * 底层那个源片 <video> 就是 film 的播放源（带声音、驱动播放头），b-roll 叠成第二层：
 * - 这一段已替换：播当前段的 b-roll，并在上面叠当前字幕（按时长/样式真算）；
 * - 数字人工程（digitalTrack）：字幕是整轨的，基础段（没换空镜）也叠当前这一行；
 * - 保留原空镜：只显示源片，不叠 b-roll/字幕；
 * - 播放头在替换区间外：显示源片当前帧；
 * - 还没选素材：源片照常挂载（能播、能听原片声音），上面盖一层「待选素材」提示。
 *
 * b-roll 换源那一瞬间底层还有源片画面，不会露出 .ed-phone 的底框色（拖动/播放跨交界闪黑）。
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'

import type { SubtitleHighlight, SubtitleStyleSpec, TextAnimationSpec } from '../../api/types'
import type { PreviewTexture } from '../../api/clientSubtitles'
import type { PreviewEffect } from '../../api/typesEffect'
import type { PreviewHuazi } from '../../api/typesHuazi'
import { mediaFileUrl, mediaThumbUrl, profileOfQuality } from '../../api/client'
import { formatTimecode } from '../../lib/format'
import { hasRowEffect, isAnimated, presetOf } from '../../lib/textAnimation'
import { toast } from '../../lib/toast'
import { useMediaVersionInfo } from '../../hooks/useMediaVersions'
import { Icon } from '../ui/Icon'
import { AnimatedSubtitlePreview } from './AnimatedSubtitlePreview'
import { SubtitleAssLayer } from './SubtitleAssLayer'
import { SubtitleEffectLayer } from './SubtitleEffectLayer'
import { SubtitleHuaziLayer } from './SubtitleHuaziLayer'
import { SubtitleTextureLayer } from './SubtitleTextureLayer'
import { SubtitlePreviewText } from './SubtitlePreviewText'
import { useAnimationCatalog } from './useAnimationCatalog'
import { useBrollPreview } from './useBrollPreview'
import { usePreviewQuality } from './previewQuality'
import { useEditorAudio, usePreviewAudioMix } from './useEditorAudio'
import type { FilmPlayback } from './useFilmPlayback'
import type { SegmentView } from './editorModel'
import { usePhoneHeight } from './compositeLayers'
import { previewKeyOf, sourceSecOfFrame } from './sourceTime'

export interface CompositePreview {
  assetId: string
  startSec: number
  endSec: number
  /** 素材从第几帧开始用（手动拖过素材起点时不是 0）；封面帧要按它取。 */
  srcInFrame: number
  kept: boolean
  missing: boolean
  /** 当前播放头下的新字幕；为空就不叠。 */
  subtitle: string
  /** 这条字幕逐字颜色/描边；只给 DOM 兜底预览用。 */
  subtitleHighlights?: SubtitleHighlight[]
  /** 这条字幕在时间轴上的起止帧（入场动画要按它算进度）。 */
  subtitleStartFrame?: number
  subtitleEndFrame?: number
  /** true = 播放头在这一段里，跟播放头走；false = 停在段首展示这一段的效果。 */
  synced: boolean
}

export interface CompositePhoneProps {
  sourceAsset: string
  film: FilmPlayback
  composite: CompositePreview | null
  subtitleStyle: SubtitleStyleSpec
  /** 当前这条字幕绑的动画（DOM 兜底预览用；正常由 JASSUB 画）。 */
  subtitleLineAnimation?: TextAnimationSpec | null
  /** 数字人工程：整轨预览新字幕（基础段也画）；false 时保持智能换空镜原逻辑。 */
  digitalTrack?: boolean
  /** 数字人整轨字幕：当前显示帧下的这一行。 */
  trackSubtitle?: string
  trackStartFrame?: number
  trackEndFrame?: number
  trackAnimation?: TextAnimationSpec | null
  trackHighlights?: SubtitleHighlight[]
  fps: number
  /** 后端按草稿生成的 ASS；有它就用 JASSUB 画（和出片同一个 libass）。 */
  subtitleAss: string | null
  /** 金粉/冰雪的粒子贴图（预览里按时间换帧叠在字幕上） */
  subtitleTextures?: PreviewTexture[]
  /** 花字行的整画布 PNG（这些行不在 ASS 里，靠这层显示） */
  subtitleHuazi?: PreviewHuazi[]
  /** 整行特效行（金粉/冰雪）的烘焙帧序列（这些行不在 ASS 里，靠这层显示） */
  subtitleEffects?: PreviewEffect[]
  /** 还有整行特效在后台烘：右上角提示「动画生成中…」，不挡画面 */
  subtitleEffectsPending?: boolean
  /** 工程画布尺寸（贴图坐标是画布像素） */
  subtitleCanvas?: { w: number; h: number }
  subtitleTimeSec: number
  subtitlePlaying: boolean
  subtitleLiveTime?: () => number | null
  /** 预览帧（预览轴悬停用）：有值时源片/b-roll/时间码按它显示，播放头不动。 */
  previewSec?: number | null
  /** 这条片子用到的全部 b-roll 素材：只预取当前 + 下一条，双缓冲切换。 */
  brollAssets?: string[]
  /** 全部段（含保留原片）：边界切换按它 + 源片真实时间判，不跟 React 的 30Hz 走。 */
  segments?: SegmentView[]
}

function labelOf(composite: CompositePreview | null): string {
  if (!composite) return '成片 · 原片画面'
  if (composite.missing) return '成片 · 待选素材'
  if (composite.kept) return '成片 · 原片保留'
  if (!composite.synced) return '成片 · 这一段的效果'
  return composite.subtitle ? '成片 · 新素材 + 字幕' : '成片 · 新素材'
}

/** 一路预览 video：同一素材不同入点算两个条目（键带 srcInFrame）。 */
interface PreviewEntry {
  key: string
  assetId: string
  srcInFrame: number
  srcFps: number | null
}

function previewEntriesOf(segments: SegmentView[] | undefined): PreviewEntry[] {
  const seen = new Set<string>()
  const entries: PreviewEntry[] = []
  for (const segment of segments ?? []) {
    if (segment.kept || segment.missingAsset || !segment.assetId) continue
    const key = previewKeyOf(segment.assetId, segment.srcInFrame)
    if (seen.has(key)) continue
    seen.add(key)
    entries.push({
      key, assetId: segment.assetId, srcInFrame: segment.srcInFrame,
      srcFps: segment.srcFps,
    })
  }
  return entries
}

export function CompositePhone(props: CompositePhoneProps) {
  const {
    sourceAsset, film, composite, subtitleStyle, subtitleLineAnimation, fps,
    subtitleAss, subtitleTextures, subtitleHuazi, subtitleEffects, subtitleCanvas,
    subtitleEffectsPending, subtitleTimeSec, subtitlePlaying, subtitleLiveTime, previewSec,
    brollAssets, segments,
    digitalTrack = false, trackSubtitle = '', trackStartFrame = 0, trackEndFrame = 0,
    trackAnimation = null, trackHighlights,
  } = props
  const phoneRef = useRef<HTMLDivElement>(null)
  const height = usePhoneHeight(phoneRef)
  const { quality, setQuality } = usePreviewQuality()
  const profile = profileOfQuality(quality)
  const catalog = useAnimationCatalog()
  // 预览混音：源片原声 + BGM/音效走同一个 WebAudio 出口（播放按钮只在 PlayerBar 一处）。
  const audio = useEditorAudio()
  usePreviewAudioMix({
    videoRef: film.videoRef,
    tracks: audio.tracks,
    muted: audio.muted,
    fps,
    timeSec: film.currentSec,
    playing: film.playing,
  })
  // JASSUB 起不来（wasm/worker 被拦）就退回 DOM 预览；一次失败不反复重试
  const [assFailed, setAssFailed] = useState(false)
  // 源片加载失败（文件被移动/格式不支持/代理没转出来）：给提示和重试入口，别只剩黑屏
  const [sourceError, setSourceError] = useState(false)
  // 切画质会重新加载 <video>，浏览器会把 currentTime 清 0、暂停；记住切换前的位置和播放状态，
  // 新源能播后恢复，别让用户看着看着被拉回片头。
  const filmStateRef = useRef({ sec: film.currentSec, playing: film.playing })
  filmStateRef.current = { sec: film.currentSec, playing: film.playing }
  const qualityRef = useRef(quality)
  const pendingReloadRef = useRef<{ sec: number; playing: boolean } | null>(null)
  const autoFallbackRef = useRef<number | null>(null)
  useEffect(() => {
    if (qualityRef.current === quality) return
    qualityRef.current = quality
    pendingReloadRef.current = filmStateRef.current
  }, [quality])
  // 双缓冲：只挂当前 + 下一条 b-roll。下一条提前加载好，切空镜时直接换可见层；
  // 不是给整条片子的每条素材都开 video —— 那样十几条 1080p 会抢解码器，播到后面就卡。
  const displaySec = previewSec ?? film.currentSec
  const replaced = Boolean(composite && !composite.kept && !composite.missing && composite.assetId)
  const synced = Boolean(composite?.synced)
  // 版本参数（内容哈希）：源片 + 这条片子的 b-roll 共用一份，URL 走 lib/mediaUrl 统一拼。
  // readyFor=false 时先不拼 URL：否则先拼一份不带 v 的、版本到了再换带 v 的，同一个视频/图会被请求两遍。
  const versionIds = useMemo(
    () => [sourceAsset, ...(brollAssets ?? [])].filter(Boolean),
    [sourceAsset, brollAssets],
  )
  const { versions: mediaVersions, readyFor } = useMediaVersionInfo(versionIds)
  const sourceReady = readyFor(sourceAsset)
  // 数字人工程整轨都有新字幕（基础段也画）；智能换空镜只在替换段画，digitalTrack=false 时等价于原来的 replaced。
  const showSub = replaced || digitalTrack
  const subText = digitalTrack ? trackSubtitle : composite?.subtitle
  const subHighlights = digitalTrack ? trackHighlights : composite?.subtitleHighlights
  const subAnimation = digitalTrack ? trackAnimation : subtitleLineAnimation
  // 双缓冲：只挂当前 + 下一条 b-roll。队列从 `segments` 派生（而不是按 assetId 去重的
  // `brollAssets`），**键带入点**：同一素材在两个区间用不同入点时各挂一路 video，
  // 否则两段共用一个解码源，切换时会跳错帧。
  const brollQueue = useMemo(() => previewEntriesOf(segments), [segments])
  const brollList = useMemo(() => {
    if (brollQueue.length === 0) return []
    const currentKey = composite
      ? previewKeyOf(composite.assetId, composite.srcInFrame ?? 0)
      : ''
    // 还没进空镜（原片/保留段）也先预载下一条，第一次进空镜不用等加载。
    if (!currentKey) return brollQueue.slice(0, 1)
    const index = brollQueue.findIndex((entry) => entry.key === currentKey)
    if (index < 0) return brollQueue.slice(0, 1)
    const next = brollQueue[index + 1]
    return next ? [brollQueue[index], next] : [brollQueue[index]]
  }, [brollQueue, composite?.assetId, composite?.srcInFrame])

  // 空镜首帧封面（poster）提前在浏览器里缓存：换源那一帧先生成 <img> 再画，
  // 否则第一帧封面还没解码，底层源片会透出来（用户看到的"开头漏一帧旧画面"）。
  // **预取的就是 poster 要用的那个 URL**（同一个入点、带版本），不能再用 t=0 另拼一份：
  // 同一张图两个 URL = 浏览器缓存里两份 = 多一次请求。
  const posterCache = useRef(new Map<string, string>())
  const posterUrlOf = useCallback((assetId: string, srcInFrame: number,
                                   srcFps: number | null) => {
    // 版本还没问到就先别拼（等下一次渲染），避免同一张图两个 URL 各请求一次。
    if (!readyFor(assetId)) return ''
    const version = mediaVersions[assetId] ?? ''
    const key = `${previewKeyOf(assetId, srcInFrame)}@${version}`
    const hit = posterCache.current.get(key)
    if (hit) return hit
    // 入点秒按**素材 fps** 算；元数据还没到时退回旧口径（工程 fps）只为有张占位图，
    // 真正的定位由 useBrollPreview 用 srcFps 做，不靠这张图。
    const sec = sourceSecOfFrame(srcInFrame, srcFps) ?? srcInFrame / (fps > 0 ? fps : 25)
    const url = mediaThumbUrl(assetId, sec, 320, version)
    posterCache.current.set(key, url)
    return url
  }, [fps, mediaVersions, readyFor])

  useEffect(() => {
    const seen = new Set<string>()
    for (const segment of segments ?? []) {
      if (segment.kept || segment.missingAsset || !segment.assetId) continue
      const key = previewKeyOf(segment.assetId, segment.srcInFrame)
      if (seen.has(key)) continue
      seen.add(key)
      if (seen.size > 4) break
      const url = posterUrlOf(segment.assetId, segment.srcInFrame, segment.srcFps)
      if (!url) continue
      const image = new Image()
      image.src = url
    }
  }, [segments, posterUrlOf])

  const broll = useBrollPreview({
    videoRef: film.videoRef,
    segments: segments ?? [],
    fps,
    playing: film.playing,
    previewSec: previewSec ?? null,
    displaySec,
    liveTimelineSec: film.liveTimelineSec,
    posterUrlOf,
  })
  useEffect(() => { setAssFailed(false) }, [subtitleAss, subtitleStyle.font])

  const retrySource = useCallback(() => {
    setSourceError(false)
    // 同一地址重新发请求（网络抖动/代理刚转好时，load() 就能恢复）
    film.videoRef.current?.load()
  }, [film.videoRef])
  const handleSourceError = useCallback(() => {
    setSourceError(true)
    film.events.onPause()
    // 多半是 540/720 代理没转出来：先自动退回原画质（1080 直通源文件），同一档只试一次
    if (quality !== 1080 && autoFallbackRef.current !== quality) {
      autoFallbackRef.current = quality
      toast('info', '预览加载失败，已切回原画质重试')
      setQuality(1080)
    }
  }, [film.events, quality, setQuality])

  const startFrame = digitalTrack ? trackStartFrame : (composite?.subtitleStartFrame ?? 0)
  const endFrame = digitalTrack ? trackEndFrame : (composite?.subtitleEndFrame ?? 0)
  const lineFrames = Math.max(0, endFrame - startFrame)
  // 段内跟着播放头走；段外（展示这一段的效果）直接给"落定"的样子。
  // 数字人整轨字幕始终跟着显示时间走。
  const localFrame = digitalTrack
    ? Math.round(displaySec * fps) - startFrame
    : synced && composite ? Math.round(displaySec * fps) - startFrame : lineFrames
  const animated = isAnimated(subAnimation) && Boolean(catalog)
  const linePreset = presetOf(catalog, subAnimation?.preset ?? '')
  // 特效行的文字和粒子已经烘进帧图里，旧的 DOM 粒子预览不再画，免得重影
  const effectRow = hasRowEffect(linePreset) && (subtitleEffects?.length ?? 0) > 0

  return (
    <div className="ed-cmp-item composite">
      <div className="ed-phone" ref={phoneRef}>
        <video
          ref={film.videoRef}
          className="ed-phone-video ed-phone-layer"
          src={sourceReady
            ? mediaFileUrl(sourceAsset, profile, mediaVersions[sourceAsset] ?? '')
            : undefined}
          preload="auto"
          playsInline
          {...film.events}
          onLoadedMetadata={(event) => {
            // 先让 film 记下时长，再给 b-roll 补一次对时；不用覆盖 film 的事件
            film.events.onLoadedMetadata(event)
          }}
          onCanPlay={() => {
            setSourceError(false)
            // 切画质重新加载完：回到切换前的位置，之前在播就接着播
            const pending = pendingReloadRef.current
            if (!pending) return
            pendingReloadRef.current = null
            if (pending.sec > 0.05) film.seek(pending.sec)
            if (pending.playing) film.play()
          }}
          onError={handleSourceError}
        />
        {brollList.map((entry) => {
          const src = readyFor(entry.assetId)
            ? mediaFileUrl(entry.assetId, profile, mediaVersions[entry.assetId] ?? '')
            : undefined
          return (
            <video
              key={entry.key}
              ref={(node) => broll.registerBroll(entry.key, node)}
              className="ed-phone-video ed-phone-layer ed-phone-broll"
              src={src}
              preload="auto"
              muted
              playsInline
              onLoadedData={() => broll.applyNow()}
              onCanPlay={() => broll.applyNow()}
              onSeeked={() => broll.applyNow()}
            />
          )
        })}
        <div ref={broll.posterRef} className="ed-phone-layer ed-phone-poster"
             style={{ display: 'none' }} />
        {composite?.missing && (
          // 缺素材也得让主源片挂载着：能播、能听原片声音；这里只盖一层提示，不 return 占位
          <div className="ed-phone-keep ed-phone-layer">
            <Icon name="film" size={22} />
            <span>待选素材</span>
          </div>
        )}
        <span className="ed-tag on">成片预览</span>
        {/* 特效在后台烘的时候给个提示；绝对定位、不挡点击，也不改布局 */}
        {subtitleEffectsPending && (
          <span className="ed-fx-pending">动画生成中…</span>
        )}
        <span className="ed-phone-time">{formatTimecode(displaySec)}</span>
        {showSub && (digitalTrack || subText) && !assFailed && subtitleAss && (
          <SubtitleAssLayer
            key={subtitleStyle.font}
            ass={subtitleAss}
            timeSec={subtitleTimeSec}
            playing={subtitlePlaying}
            liveTimeSec={subtitleLiveTime}
            fontLabel={subtitleStyle.font}
            onUnavailable={() => setAssFailed(true)}
          />
        )}
        {/* 花字行不在 ASS 里，单独一层画；JASSUB 挂了这层也照样显示 */}
        {showSub && subtitleHuazi && subtitleHuazi.length > 0 && (
          <SubtitleHuaziLayer
            items={subtitleHuazi}
            timeSec={subtitleTimeSec}
            playing={subtitlePlaying}
            liveTimeSec={subtitleLiveTime}
            canvas={subtitleCanvas ?? { w: 1080, h: 1920 }}
          />
        )}
        {/* 整行特效（金粉/冰雪）也是单独一层：按时间取烘焙帧，播完定格 */}
        {showSub && subtitleEffects && subtitleEffects.length > 0 && (
          <SubtitleEffectLayer
            key={quality}
            effects={subtitleEffects}
            time={subtitleTimeSec}
            playing={subtitlePlaying}
            liveTimeSec={subtitleLiveTime}
            canvas={subtitleCanvas ?? { w: 1080, h: 1920 }}
          />
        )}
        {showSub && subText && subtitleTextures && subtitleTextures.length > 0 && (
          <SubtitleTextureLayer
            textures={subtitleTextures}
            timeSec={subtitleTimeSec}
            playing={subtitlePlaying}
            liveTimeSec={subtitleLiveTime}
            canvas={subtitleCanvas ?? { w: 1080, h: 1920 }}
          />
        )}
        {showSub && subText && !effectRow && (assFailed || !subtitleAss) && (
          animated ? (
            <AnimatedSubtitlePreview
              className="ed-composite-sub"
              animation={subAnimation ?? { preset: 'none' }}
              catalog={catalog}
              style={subtitleStyle}
              text={subText}
              fps={fps}
              lineFrames={lineFrames}
              localFrame={localFrame}
              frameHeightPx={height}
            />
          ) : (
            <SubtitlePreviewText
              className="ed-composite-sub"
              style={subtitleStyle}
              frameHeightPx={height}
              text={subText}
              highlights={subHighlights}
            />
          )
        )}
        {sourceError && (
          <div className="ed-phone-keep ed-phone-layer"
            style={{ padding: '0 16px', textAlign: 'center' }}>
            <Icon name="warning" size={22} />
            <span>预览加载失败：视频文件可能被移动、格式不支持，或后端代理还没转出来。</span>
            <button type="button" className="btn btn-sm" onClick={retrySource}>
              重试加载
            </button>
          </div>
        )}
      </div>
      <span className="ed-cmp-label">{labelOf(composite)}</span>
    </div>
  )
}
