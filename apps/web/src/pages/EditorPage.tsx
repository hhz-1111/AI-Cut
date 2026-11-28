import { EditorWorkspace } from '../components/editor/EditorWorkspace'
import '../styles/editor.css'

export interface EditorPageProps {
  projectId: string
}

export function EditorPage({ projectId }: EditorPageProps) {
  return <EditorWorkspace key={projectId} projectId={projectId} />
}
