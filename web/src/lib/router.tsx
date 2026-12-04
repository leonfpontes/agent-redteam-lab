// A small router on the History API. The pages are /attacks (also /), /scoreboard and /live; what you
// look at inside a page goes in the query string (?cat=, ?model=), so every view has an address.
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'

export type Page = 'attacks' | 'scoreboard' | 'live' | 'not-found'

export interface Location {
  pathname: string
  search: URLSearchParams
}

export function pageOf(pathname: string): Page {
  const p = pathname.replace(/\/+$/, '') || '/'
  if (p === '/' || p === '/attacks') return 'attacks'
  if (p === '/scoreboard') return 'scoreboard'
  if (p === '/live') return 'live'
  return 'not-found'
}

interface RouterValue {
  location: Location
  page: Page
  navigate(to: string, options?: { replace?: boolean }): void
}

const read = (): Location => ({
  pathname: window.location.pathname,
  search: new URLSearchParams(window.location.search),
})
const RouterContext = createContext<RouterValue | null>(null)

export function RouterProvider({ children }: { children: ReactNode }) {
  const [location, setLocation] = useState(read)
  useEffect(() => {
    const onPop = () => setLocation(read())
    window.addEventListener('popstate', onPop)
    return () => window.removeEventListener('popstate', onPop)
  }, [])
  const navigate = useCallback((to: string, { replace = false } = {}) => {
    const url = new URL(to, window.location.href)
    const next = url.pathname + url.search
    if (next === window.location.pathname + window.location.search) return
    const newPage = url.pathname !== window.location.pathname
    window.history[replace ? 'replaceState' : 'pushState'](null, '', next)
    setLocation(read())
    if (newPage) window.scrollTo(0, 0)
  }, [])
  const value = useMemo(() => ({ location, page: pageOf(location.pathname), navigate }), [location, navigate])
  return <RouterContext value={value}>{children}</RouterContext>
}

export function useRouter(): RouterValue {
  const v = useContext(RouterContext)
  if (!v) throw new Error('useRouter needs a RouterProvider above it.')
  return v
}

/** The current address with some query parameters set (or removed with null). */
export function withParams(location: Location, changes: Record<string, string | null>): string {
  const s = new URLSearchParams(location.search)
  for (const [k, v] of Object.entries(changes))
    if (v === null) s.delete(k)
    else s.set(k, v)
  const q = s.toString()
  return location.pathname + (q ? `?${q}` : '')
}

/** A link inside the app: a normal <a> (copy, open in a new tab) that navigates without a reload. */
export function AppLink({
  to,
  children,
  ...rest
}: { to: string; children: ReactNode } & Omit<React.AnchorHTMLAttributes<HTMLAnchorElement>, 'href'>) {
  const { navigate } = useRouter()
  return (
    <a
      {...rest}
      href={to}
      onClick={(e) => {
        rest.onClick?.(e)
        if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return
        e.preventDefault()
        navigate(to)
      }}
    >
      {children}
    </a>
  )
}
