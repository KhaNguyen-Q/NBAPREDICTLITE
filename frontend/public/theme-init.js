// Runs before first paint so dark mode does not flash. Kept as a file (not inline) so the
// Content-Security-Policy in vercel.json can stay script-src 'self' without a hash.
try {
  var t = localStorage.getItem('theme')
  if (t === 'dark' || (!t && window.matchMedia('(prefers-color-scheme: dark)').matches)) {
    document.documentElement.classList.add('dark')
  }
} catch {
  // storage blocked: keep the light theme
}
