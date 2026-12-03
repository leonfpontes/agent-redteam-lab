import { TooltipProvider } from '@leonfpontes/atlas-ui'

import { SuiteProvider } from './data/suite'
import { RouterProvider, useRouter } from './lib/router'
import { Attacks } from './pages/Attacks'
import { Live } from './pages/Live'
import { NotFound } from './pages/NotFound'
import { Scoreboard } from './pages/Scoreboard'
import { Shell } from './shell/Shell'

function Page() {
  const { page } = useRouter()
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
