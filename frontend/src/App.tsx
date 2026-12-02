import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import PageSkeleton from './components/PageSkeleton'
import { useBootSplash } from './hooks/useBootSplash'
import GameDetail from './pages/GameDetail'
import Home from './pages/Home'
import Privacy from './pages/Privacy'
import Terms from './pages/Terms'

export default function App() {
  const booting = useBootSplash()

  if (booting) {
    // Match boot skeleton to the URL so /game/* does not flash a full Home list then shrink.
    const path = typeof window !== 'undefined' ? window.location.pathname : '/'
    const bootVariant = path.startsWith('/game/') ? 'detail' : 'home'
    return <PageSkeleton variant={bootVariant} />
  }

  return (
    <BrowserRouter>
      <Routes>
        <Route path="/" element={<Home />} />
        <Route path="/game/:gameId" element={<GameDetail />} />
        <Route path="/privacy" element={<Privacy />} />
        <Route path="/terms" element={<Terms />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </BrowserRouter>
  )
}
