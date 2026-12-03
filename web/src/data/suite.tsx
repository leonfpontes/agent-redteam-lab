// The files every page shares, read once: the scoreboard, the index of recordings and the store.
// The shell also reads them to know whether the page shows example data (the dashed amber band).
import { createContext, useContext, useMemo, type ReactNode } from 'react'

import {
  parseIndex,
  parseResults,
  parseStore,
  type RecordingIndex,
  type Results,
  type Store,
} from './contract'
import { useFile, type FileState } from './load'

interface Suite {
  results: FileState<Results>
  retryResults: () => void
  index: FileState<RecordingIndex>
  retryIndex: () => void
  store: Store | null
  /** true until the suite writes its first real files: every number on screen is an example */
  example: boolean
}

const SuiteContext = createContext<Suite | null>(null)

export function SuiteProvider({ children }: { children: ReactNode }) {
  const [results, retryResults] = useFile('results/latest.json', parseResults)
  const [index, retryIndex] = useFile('recordings/index.json', parseIndex)
  const [storeFile] = useFile('store.json', parseStore)
  const value = useMemo<Suite | null>(() => {
    if (!results || !index) return null
    const real = (s: FileState<{ example: boolean }>) => s.status === 'ok' && !s.data.example
    return {
      results,
      retryResults,
      index,
      retryIndex,
      store: storeFile?.status === 'ok' ? storeFile.data : null,
      example: !(real(results) && real(index)),
    }
  }, [results, index, storeFile, retryResults, retryIndex])
  if (!value) return null
  return <SuiteContext value={value}>{children}</SuiteContext>
}

export function useSuite(): Suite {
  const v = useContext(SuiteContext)
  if (!v) throw new Error('useSuite needs a SuiteProvider above it.')
  return v
}
