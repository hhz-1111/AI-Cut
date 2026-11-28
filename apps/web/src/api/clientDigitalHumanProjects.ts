/** 数字人「成片工程」接口：只认 kind=digital_human 的工程。 */

import { deleteProject, getProject, listProjects, outputUrl } from './client'
import type { ProjectDetail } from './types'

/** 工程文件的出入口就在通用工程接口上，这里只是让调用方少 import 一处。 */
export { deleteProject, outputUrl }

/** 数字人工程的 id 列表（不拉 timeline，进页面时清理残留分析气泡用）。 */
export async function listDigitalProjectIds(): Promise<string[]> {
  return (await listProjects('digital_human')).map((item) => item.id)
}

/** 摘要列表很便宜先整份拿；详情带 timeline 只拉数字人工程，单条失败就跳过。 */
export async function listDigitalProjectDetails(): Promise<ProjectDetail[]> {
  const summaries = await listProjects('digital_human')
  const details = await Promise.all(
    summaries.map((item) => getProject(item.id).catch(() => null)),
  )
  return details.filter((item): item is ProjectDetail => item !== null)
}
