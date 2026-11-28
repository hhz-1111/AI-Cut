import type { EditorController } from '../../hooks/useEditor'
import { Modal } from '../ui/Modal'
import { ExportDialog } from './ExportDialog'
import { HistoryModal } from './HistoryModal'
import { MaterialPicker } from './MaterialPicker'
import { SourceRangeDialog } from './SourceRangeDialog'

export interface EditorOverlaysProps {
  editor: EditorController
  projectId: string
}

export function EditorOverlays({ editor, projectId }: EditorOverlaysProps) {
  const pickerIndex = editor.picker?.index ?? editor.selectedIndex
  const segment = editor.segments[pickerIndex] ?? editor.selectedSegment
  return (
    <>
      {editor.picker && (
        <MaterialPicker
          open
          project={editor.plan?.plan.project ?? ''}
          segmentIndex={pickerIndex}
          category={editor.picker.category}
          neededFrames={segment?.neededFrames ?? 0}
          currentFilename={segment?.filename ?? ''}
          currentAssetId={segment?.assetId ?? ''}
          sourceAsset={editor.sourceAsset}
          initialKeyword={editor.picker.keyword}
          busy={editor.busy !== ''}
          onClose={editor.closePicker}
          onPick={editor.chooseFromPicker}
        />
      )}
      {editor.historyOpen && (
        <HistoryModal
          projectId={projectId}
          currentVersion={editor.project?.version ?? 0}
          onClose={editor.closeHistory}
          onRestored={() => {
            editor.closeHistory()
            editor.reload()
          }}
        />
      )}
      {editor.detectConfirm && (
        <Modal
          open
          title="识别当前空镜段字幕"
          subtitle={`将替换这段空镜里的 ${editor.detectConfirm.oldCount} 条字幕`}
          onClose={editor.cancelDetectSubtitles}
          footer={(
            <>
              <button type="button" className="btn btn-sm" onClick={editor.cancelDetectSubtitles}>
                取消
              </button>
              <button type="button" className="btn btn-sm btn-primary"
                onClick={editor.confirmDetectSubtitles}>
                替换并识别
              </button>
            </>
          )}
        >
          <p>
            识别会替换与这段空镜有交集的 {editor.detectConfirm.oldCount} 条字幕，块外的字幕不动；
            识别完可以按 Ctrl+Z 撤销这一步。
          </p>
        </Modal>
      )}
      {editor.rangeEditor && (
        <SourceRangeDialog
          {...editor.rangeEditor}
          onConfirm={editor.applyReselectRange}
          onCancel={editor.closeReselectRange}
        />
      )}
      {editor.output && (
        <ExportDialog
          open
          mode={editor.output.kind}
          projectId={projectId}
          project={editor.project}
          seedResult={editor.output.seed}
          onClose={editor.closeOutput}
          onBusyChange={editor.output.onBusy}
          onApplied={editor.output.refresh}
        />
      )}
    </>
  )
}
