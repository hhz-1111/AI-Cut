/** 数字人任务操作：重命名、重新创作、重试、导入视频。 */

import {
  duplicateDigitalHumanTask,
  generateDigitalHumanVideo,
  importDigitalHumanVideo,
  pollDigitalHumanTask,
  renameDigitalHumanTask,
  type DigitalHumanTask,
} from '../../api/clientDigitalHuman'
import { describeError } from '../../lib/errors'
import { toast } from '../../lib/toast'
import { createHref } from './digitalHumanUi'

export async function renameTask(task: DigitalHumanTask): Promise<boolean> {
  const next = window.prompt('任务名（最多 20 个字）', task.title)
  if (next === null) return false
  const title = next.trim()
  if (!title || title === task.title) return false
  try {
    await renameDigitalHumanTask(task.id, title)
    toast('ok', '任务已重命名')
    return true
  } catch (exc) {
    toast('error', describeError(exc))
    return false
  }
}

export async function recreateTask(task: DigitalHumanTask): Promise<void> {
  try {
    const next = await duplicateDigitalHumanTask(task.id)
    // 复制接口回来的任务不带封面，用原任务的封面兜底（同一个形象，封面地址一样）
    window.location.hash = createHref(next.avatar_id, next.avatar_title || next.title,
                                      next.id, next.avatar_cover_url || task.avatar_cover_url || '')
  } catch (exc) {
    toast('error', describeError(exc))
  }
}

export async function retryTask(task: DigitalHumanTask): Promise<void> {
  const useExisting = Boolean(task.hifly_task_id)
  const prompt = useExisting
    ? '继续查飞影这次的生成结果？不会重新提交。'
    : '重新提交飞影会再扣一次积分，继续？'
  if (!window.confirm(prompt)) return
  try {
    if (useExisting) {
      await pollDigitalHumanTask(task.id)
    } else {
      await generateDigitalHumanVideo(task.id)
    }
    toast('ok', '已重新提交，回列表看进度')
  } catch (exc) {
    toast('error', describeError(exc))
  }
}

export async function importVideo(file: File): Promise<DigitalHumanTask | null> {
  try {
    const task = await importDigitalHumanVideo(file, file.name.replace(/\.[^.]+$/, '').slice(0, 20))
    toast('ok', '视频已导入')
    return task
  } catch (exc) {
    toast('error', describeError(exc))
    return null
  }
}
