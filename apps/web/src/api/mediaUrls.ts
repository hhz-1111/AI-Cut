/**
 * 兼容层：媒体 URL 的实现在 `lib/mediaUrl.ts`（版本参数收口，同一资源只有一个 URL）。
 *
 * 保留这个文件是因为调用方都从 `api/client` 或这里 import；实现搬家不应该让调用方改代码。
 */

export {
  PREVIEW_QUALITIES,
  PREVIEW_QUALITY_KEY,
  assetIdsKey,
  encodeAssetId,
  mediaFileUrl,
  mediaThumbUrl,
  profileOfQuality,
  versionOf,
  versionToken,
  versionsOf,
} from '../lib/mediaUrl'
export type { PreviewQuality } from '../lib/mediaUrl'
