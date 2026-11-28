import type { LibraryProject } from '../../api/types'

export interface ProjectTabsProps {
  projects: LibraryProject[]
  selected: string
  onSelect: (id: string) => void
}

export function ProjectTabs({ projects, selected, onSelect }: ProjectTabsProps) {
  if (projects.length === 0) {
    return (
      <div className="proj-tabs-empty">
        素材库里还没有项目。先在 config/projects.json 里登记一个，素材才有地方放。
      </div>
    )
  }
  return (
    <div className="proj-tabs">
      {projects.map((project) => (
        <button
          key={project.id}
          type="button"
          className={`proj-tab${project.id === selected ? ' on' : ''}`}
          onClick={() => onSelect(project.id)}
        >
          <span className="pi">{project.id.slice(0, 1)}</span>
          <span className="pj-copy">
            <strong>{project.id}</strong>
            <small>
              {project.teacher || '没登记老师'} · {project.categories.length} 个分类
            </small>
          </span>
          <span className="pc">{project.total}</span>
        </button>
      ))}
    </div>
  )
}
