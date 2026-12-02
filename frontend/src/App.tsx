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
    return <PageSkeleton variant="boot" />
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
