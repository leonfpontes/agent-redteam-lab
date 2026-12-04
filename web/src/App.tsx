import { TooltipProvider } from '@leonfpontes/atlas-ui'

import { PageBoundary } from './components/PageBoundary'
import { SuiteProvider } from './data/suite'
import { RouterProvider, useRouter } from './lib/router'
import { Attacks } from './pages/Attacks'
import { Live } from './pages/Live'
import { NotFound } from './pages/NotFound'
import { Scoreboard } from './pages/Scoreboard'
import { Shell } from './shell/Shell'

function Page() {
  const { page } = useRouter()
  // Keyed by page: a page that failed to draw starts clean when the visitor moves to another one.
  return <PageBoundary key={page ?? 'not-found'}>{pageFor(page)}</PageBoundary>
}

function pageFor(page: ReturnType<typeof useRouter>['page']) {
  if (page === 'attacks') return <Attacks />
  if (page === 'scoreboard') return <Scoreboard />
  if (page === 'live') return <Live />
  return <NotFound />
}

export function App() {
  return (
    <RouterProvider>
      <TooltipProvider>
        <SuiteProvider>
          <Shell>
            <Page />
          </Shell>
        </SuiteProvider>
      </TooltipProvider>
    </RouterProvider>
  )
}
