/** 左下角的设置：模型服务（通义千问 / 小米 MiMo）+ 各家 API key。
 *
 * key 存在本机 workspace/settings.json，接口只回尾号 —— 界面永远看不到明文。
 */

import { useCallback, useEffect, useState } from 'react'
import {
  KEY_LABELS,
  saveKey,
  saveLlmActive,
  saveLlmKey,
  getLlmSettings,
  type KeyKind,
  type KeyStatuses,
  type LlmProviderId,
  type LlmSettings,
} from '../api/clientSettings'
import { describeError } from '../lib/errors'
import { toast } from '../lib/toast'
import { Modal } from './ui/Modal'
import { SettingsKeySection } from './SettingsKeySection'
import { SettingsModelSection } from './SettingsModelSection'
import '../styles/settings.css'

const KEY_KINDS: KeyKind[] = ['hifly', 'fish']

const OTHER_PLACEHOLDERS: Record<KeyKind, string> = {
  vision: '',
  hifly: '粘贴飞影数字人 key',
  fish: '粘贴 Fish key',
}

export function SettingsModal({ statuses, onClose, onChanged }: {
  statuses: KeyStatuses
  onClose: () => void
  onChanged: (next: KeyStatuses) => void
}) {
  const [llm, setLlm] = useState<LlmSettings | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState(false)
  const [draft, setDraft] = useState<LlmProviderId>('qwen')
  const [providerKeys, setProviderKeys] = useState<Record<LlmProviderId, string>>({
    qwen: '', mimo: '',
  })
  const [otherOpen, setOtherOpen] = useState(false)
  const [keyStatuses, setKeyStatuses] = useState<KeyStatuses>(statuses)
  const [values, setValues] = useState<Record<KeyKind, string>>({
    vision: '', hifly: '', fish: '',
  })
  const [busy, setBusy] = useState<string | null>(null)

  const loadLlm = useCallback(async () => {
    try {
      const next = await getLlmSettings()
      setLlm(next)
      setDraft(next.active)
      setLoadError(false)
    } catch {
      setLoadError(true)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadLlm()
  }, [loadLlm])

  const applyKeyStatuses = (next: KeyStatuses) => {
    setKeyStatuses(next)
    onChanged(next)
  }
  const notifyChanged = (kind: string) => {
    window.dispatchEvent(new CustomEvent('cut:settings-changed', { detail: { kind } }))
  }
  /** 侧栏的小圆点看的是"当前模型服务配置好没有"（旧 statuses.vision 的位置）。 */
  const syncActiveStatus = (next: LlmSettings) => {
    const active = next.providers.find((item) => item.id === next.active)
    if (!active) return
    applyKeyStatuses({
      ...keyStatuses,
      vision: { configured: active.configured, hint: active.hint, from_env: active.from_env },
    })
  }

  async function saveActive() {
    if (!llm || draft === llm.active) return
    setBusy('active')
    try {
      await saveLlmActive(draft)
      const next = await getLlmSettings()
      setLlm(next)
      setDraft(next.active)
      syncActiveStatus(next)
      notifyChanged('llm')
      toast('ok', '模型服务已保存')
    } catch (exc) {
      toast('error', describeError(exc))
    } finally {
      setBusy(null)
    }
  }

  async function saveProviderKey(provider: LlmProviderId, key: string) {
    setBusy(provider)
    try {
      await saveLlmKey(provider, key.trim())
      const next = await getLlmSettings()
      setLlm(next)
      setProviderKeys((current) => ({ ...current, [provider]: '' }))
      if (provider === next.active) syncActiveStatus(next)
      notifyChanged('vision')
      toast('ok', key.trim() ? '已保存' : '已清掉')
    } catch (exc) {
      toast('error', describeError(exc))
    } finally {
      setBusy(null)
    }
  }

  async function saveOtherKey(kind: KeyKind, key: string) {
    setBusy(kind)
    try {
      const next = await saveKey(kind, key.trim())
      applyKeyStatuses({ ...keyStatuses, [kind]: next })
      setValues((current) => ({ ...current, [kind]: '' }))
      notifyChanged(kind)
      toast('ok', key.trim() ? '已保存' : '已清掉')
    } catch (exc) {
      toast('error', describeError(exc))
    } finally {
      setBusy(null)
    }
  }

  const active = llm?.providers.find((item) => item.id === llm.active) ?? null
  const other = llm?.providers.find((item) => item.id !== llm.active) ?? null
  const footer = (
    <button type="button" className="btn set-foot-btn"
            disabled={busy !== null} onClick={onClose}>
      关闭
    </button>
  )

  return (
    <Modal open onClose={onClose} title="设置" width={620} footer={footer}>
      {loading && <p className="set-status">加载中…</p>}
      {loadError && <p className="set-status">模型服务加载失败</p>}
      {llm && active && (
        <>
          <SettingsModelSection
            settings={llm}
            draft={draft}
            busy={busy === 'active'}
            onDraftChange={setDraft}
            onSave={() => void saveActive()}
          />
          <SettingsKeySection
            title={`${active.label} key`}
            status={active}
            value={providerKeys[active.id]}
            busy={busy === active.id}
            multiline
            placeholder="粘贴 API key，可填多把，每行一个"
            onValueChange={(value) => setProviderKeys((current) => ({ ...current, [active.id]: value }))}
            onSave={() => void saveProviderKey(active.id, providerKeys[active.id])}
            onClear={() => void saveProviderKey(active.id, '')}
          />
          {other && (
            <SettingsKeySection
              title={`${other.label} key`}
              status={other}
              value={providerKeys[other.id]}
              busy={busy === other.id}
              multiline
              placeholder="粘贴 API key，可填多把，每行一个"
              collapsible
              open={otherOpen}
              onToggle={() => setOtherOpen((value) => !value)}
              onValueChange={(value) => setProviderKeys((current) => ({ ...current, [other.id]: value }))}
              onSave={() => void saveProviderKey(other.id, providerKeys[other.id])}
              onClear={() => void saveProviderKey(other.id, '')}
            />
          )}
        </>
      )}
      {KEY_KINDS.map((kind) => (
        <SettingsKeySection
          key={kind}
          title={`${KEY_LABELS[kind]} key`}
          status={keyStatuses[kind]}
          value={values[kind]}
          busy={busy === kind}
          placeholder={OTHER_PLACEHOLDERS[kind]}
          onValueChange={(value) => setValues((current) => ({ ...current, [kind]: value }))}
          onSave={() => void saveOtherKey(kind, values[kind])}
          onClear={() => void saveOtherKey(kind, '')}
        />
      ))}
    </Modal>
  )
}
