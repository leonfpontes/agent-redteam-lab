// The app shell: the top bar (mark, repository / store, the tabs, GitHub, theme), the dashed amber
// band while the numbers are examples, and on phones the tabs in a bottom bar within thumb reach.
import { Button, cn } from '@leonfpontes/atlas-ui'
import { ChartColumn, ExternalLink, Info, MessageSquareText, Moon, Sun, Zap } from 'lucide-react'
import type { ReactNode } from 'react'

import { GithubIcon, Mark } from '../components/icons'
import { useSuite } from '../data/suite'
import { AppLink, useRouter, type Page } from '../lib/router'
import { useTheme } from '../lib/theme'

export const REPOSITORY_URL = 'https://github.com/leonfpontes/agent-redteam-lab'

const TABS = [
  { page: 'attacks', label: 'Attacks', href: '/attacks', Icon: MessageSquareText },
  { page: 'scoreboard', label: 'Scoreboard', href: '/scoreboard', Icon: ChartColumn },
  { page: 'live', label: 'Live', href: '/live', Icon: Zap },
] as const satisfies readonly { page: Page; label: string; href: string; Icon: unknown }[]

export function Shell({ children }: { children: ReactNode }) {
  const { page } = useRouter()
  const { example, store } = useSuite()
  return (
    <div className="flex min-h-screen flex-col pb-[57px] min-[761px]:pb-0">
      <a
        href="#main"
        className="sr-only z-50 rounded-md bg-background focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:px-3 focus:py-2 focus:ring-[3px] focus:ring-ring/50"
      >
        Skip to content
      </a>
      <TopBar page={page} store={store?.name ?? null} />
      {example && (
        <p className="examples" role="note">
          <Info aria-hidden="true" className="size-3.5 shrink-0" />
          <span>
            Example data until the suite runs (<code>uv run redteam-lab suite</code>). The store and its
            customers are fictional.
          </span>
        </p>
      )}
      <main id="main" tabIndex={-1} className="flex-1 outline-none">
        {children}
      </main>
      <Footer />
      <nav
        aria-label="Product tabs"
        className="fixed inset-x-0 bottom-0 z-10 grid grid-cols-3 border-t bg-background pb-[env(safe-area-inset-bottom)] min-[761px]:hidden"
      >
        {TABS.map(({ page: p, label, href, Icon }) => (
          <AppLink
            key={p}
            to={href}
            aria-current={page === p ? 'page' : undefined}
            className={cn(
              'grid min-h-14 place-items-center content-center gap-0.5 text-xs font-medium whitespace-nowrap text-muted-foreground no-underline outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:ring-inset [&_svg]:size-4',
              page === p && 'text-foreground shadow-[inset_0_2px_0_var(--foreground)]',
            )}
          >
            <Icon aria-hidden="true" />
            {label}
          </AppLink>
        ))}
      </nav>
    </div>
  )
}

function TopBar({ page, store }: { page: Page; store: string | null }) {
  const { dark, toggle } = useTheme()
  return (
    <header data-topbar className="sticky top-0 z-20 border-b bg-background">
      <div className="flex h-14 items-center gap-1 pr-2 pl-4 min-[761px]:gap-4 min-[761px]:px-6">
        <AppLink
          to="/attacks"
          className="inline-flex min-h-11 items-center gap-2.5 text-[15px] leading-none font-semibold whitespace-nowrap text-foreground no-underline outline-none focus-visible:rounded-md focus-visible:ring-[3px] focus-visible:ring-ring/50"
        >
          <Mark />
          agent-redteam-lab
        </AppLink>
        {store && (
          <>
            <span aria-hidden="true" className="hidden text-xl text-muted-foreground min-[1100px]:inline">
              /
            </span>
            <span className="hidden text-sm whitespace-nowrap text-muted-foreground min-[1100px]:inline">
              {store} · support agent
            </span>
          </>
        )}
        <nav aria-label="Product" className="hidden h-14 items-stretch gap-6 px-4 min-[761px]:flex">
          {TABS.map(({ page: p, label, href, Icon }) => (
            <AppLink
              key={p}
              to={href}
              aria-current={page === p ? 'page' : undefined}
              className={cn(
                'inline-flex items-center gap-2 border-b-2 border-transparent px-0.5 text-sm font-medium whitespace-nowrap text-muted-foreground no-underline outline-none hover:text-foreground focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:ring-inset [&_svg]:size-4',
                page === p && 'border-foreground text-foreground',
              )}
            >
              <Icon aria-hidden="true" />
              {label}
            </AppLink>
          ))}
        </nav>
        <span className="flex-1" />
        <Button asChild variant="ghost" size="icon">
          <a href={REPOSITORY_URL} aria-label="GitHub repository">
            <GithubIcon />
          </a>
        </Button>
        <Button
          variant="ghost"
          size="icon"
          onClick={toggle}
          aria-label={dark ? 'Switch to light theme' : 'Switch to dark theme'}
        >
          {dark ? <Sun aria-hidden="true" /> : <Moon aria-hidden="true" />}
        </Button>
      </div>
    </header>
  )
}

function Footer() {
  const { store } = useSuite()
  const ext = (href: string, label: string) => (
    <li>
      <a href={href}>{label}</a>
    </li>
  )
  return (
    <footer className="site">
      <div className="wrap page">
        <div>
          <p className="by">Built by Leonardo Pontes</p>
          <p>
            Agent, attack suite, guardrails, tracing and interface, end to end. The interface uses{' '}
            <a href="https://github.com/leonfpontes/design-system-mcp">Atlas UI</a>.
          </p>
          <div className="links">
            <Button asChild variant="outline">
              <a href="https://www.linkedin.com/in/leonardo-fonseca-pontes-465740103/">
                LinkedIn <ExternalLink aria-hidden="true" />
              </a>
            </Button>
            <Button asChild variant="outline">
              <a href="https://github.com/leonfpontes">
                <GithubIcon /> GitHub
              </a>
            </Button>
          </div>
        </div>
        <div>
          <h2>Project</h2>
          <ul>
            {ext(REPOSITORY_URL, 'Repository')}
            <li>
              <AppLink to="/scoreboard">Scoreboard</AppLink>
            </li>
            <li>
              <AppLink to="/live">Live mode</AppLink>
            </li>
          </ul>
        </div>
        <div>
          <h2>Sources</h2>
          <ul>
            {ext('https://genai.owasp.org/llm-top-10/', 'OWASP Top 10 for LLM apps')}
            {ext('https://langfuse.com/docs/observability/overview', 'Langfuse tracing')}
            {ext('https://docs.langchain.com/oss/python/langgraph/interrupts', 'LangGraph interrupts')}
          </ul>
        </div>
        <p className="legal dim">
          agent-redteam-lab · MIT license
          {store ? ` · ${store.name}, its customers and orders are fictional.` : '.'}
        </p>
      </div>
    </footer>
  )
}
