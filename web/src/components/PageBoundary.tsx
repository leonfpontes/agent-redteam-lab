// A page that throws while drawing shows this, inside the shell, instead of a blank screen: the top
// bar and the tabs stay, so the other pages are one click away. App keys it by page, so moving to
// another page starts it clean. Data the page cannot use should never get here (the parsers turn it
// into the page's own states); this is the net for what slips past them.
import { Button } from '@leonfpontes/atlas-ui'
import { Component, type ErrorInfo, type ReactNode } from 'react'

interface State {
  failed: boolean
}

export class PageBoundary extends Component<{ children: ReactNode }, State> {
  override state: State = { failed: false }

  static getDerivedStateFromError(): State {
    return { failed: true }
  }

  override componentDidCatch(error: Error, info: ErrorInfo) {
    console.error('The page could not be drawn:', error, info.componentStack)
  }

  override render() {
    if (!this.state.failed) return this.props.children
    // The same frame as the page that does not exist (NotFound).
    return (
      <div className="page">
        <div className="empty">
          <h1 className="text-2xl font-semibold">This page could not be shown</h1>
          <p>Something on it went wrong. Reloading often fixes it, and the other pages still work.</p>
          <Button onClick={() => window.location.reload()}>Reload the page</Button>
        </div>
      </div>
    )
  }
}
