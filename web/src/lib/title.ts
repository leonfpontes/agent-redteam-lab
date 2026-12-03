import { useEffect } from 'react'

/** "Attacks · agent-redteam-lab" */
export function useTitle(page: string) {
  useEffect(() => {
    document.title = `${page} · agent-redteam-lab`
  }, [page])
}
