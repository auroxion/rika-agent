import { NotFoundState } from '../components/common/States'
import { TopBar } from '../components/shell/TopBar'

export function NotFoundPage() {
  return (
    <div className="page">
      <TopBar title="Not found" />
      <div className="page-scroll">
        <NotFoundState />
      </div>
    </div>
  )
}
