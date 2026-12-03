import { Button } from '@leonfpontes/atlas-ui'

import { AppLink } from '../lib/router'
import { useTitle } from '../lib/title'

export function NotFound() {
  useTitle('Page not found')
  return (
    <div className="page">
      <div className="empty">
        <h1 className="text-2xl font-semibold">This page does not exist</h1>
        <p>The demo has three pages: Attacks, Scoreboard and Live.</p>
        <Button asChild>
          <AppLink to="/attacks">Open Attacks</AppLink>
        </Button>
      </div>
    </div>
  )
}
