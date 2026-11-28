import { Modal } from '../ui/Modal'

export interface ReanalyzeModalProps {
  open: boolean
  onClose: () => void
  onConfirm: () => void
}

export function ReanalyzeModal({ open, onClose, onConfirm }: ReanalyzeModalProps) {
  return (
    <Modal
      open={open}
      onClose={onClose}
      title="重新分析这条片子？"
      subtitle="会丢掉现在的分析结果。同一个文件通常能命中缓存，几秒就好。"
      footer={
        <>
          <span className="hint">分析结果只在本地保存 6 小时</span>
          <button type="button" className="btn btn-ghost btn-sm" onClick={onClose}>
            先不重跑
          </button>
          <button type="button" className="btn btn-primary btn-sm" onClick={onConfirm}>
            确认重新分析
          </button>
        </>
      }
    >
      <p className="muted tiny">
        重新分析会重新检测镜头、读口播、配素材；已经配好的手动改动不会保留。
      </p>
    </Modal>
  )
}
