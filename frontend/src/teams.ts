/** NBA team metadata: colors + CDN logo URLs keyed by abbr / team id. */

export type Conference = 'East' | 'West'

export interface TeamMeta {
  abbr: string
  name: string
  city: string
  primary: string
  secondary: string
  teamId: number
  conference: Conference
}

const TEAMS: Record<string, Omit<TeamMeta, 'abbr'>> = {
  ATL: { name: 'Hawks', city: 'Atlanta', primary: '#E03A3E', secondary: '#C1D32F', teamId: 1610612737, conference: 'East' },
  BOS: { name: 'Celtics', city: 'Boston', primary: '#007A33', secondary: '#BA9653', teamId: 1610612738, conference: 'East' },
  BKN: { name: 'Nets', city: 'Brooklyn', primary: '#000000', secondary: '#FFFFFF', teamId: 1610612751, conference: 'East' },
  CHA: { name: 'Hornets', city: 'Charlotte', primary: '#1D1160', secondary: '#00788C', teamId: 1610612766, conference: 'East' },
  CHI: { name: 'Bulls', city: 'Chicago', primary: '#CE1141', secondary: '#000000', teamId: 1610612741, conference: 'East' },
  CLE: { name: 'Cavaliers', city: 'Cleveland', primary: '#860038', secondary: '#FDBB30', teamId: 1610612739, conference: 'East' },
  DAL: { name: 'Mavericks', city: 'Dallas', primary: '#00538C', secondary: '#002B5E', teamId: 1610612742, conference: 'West' },
  DEN: { name: 'Nuggets', city: 'Denver', primary: '#0E2240', secondary: '#FEC524', teamId: 1610612743, conference: 'West' },
  DET: { name: 'Pistons', city: 'Detroit', primary: '#C8102E', secondary: '#1D42BA', teamId: 1610612765, conference: 'East' },
  GSW: { name: 'Warriors', city: 'Golden State', primary: '#1D428A', secondary: '#FFC72C', teamId: 1610612744, conference: 'West' },
  HOU: { name: 'Rockets', city: 'Houston', primary: '#CE1141', secondary: '#000000', teamId: 1610612745, conference: 'West' },
  IND: { name: 'Pacers', city: 'Indiana', primary: '#002D62', secondary: '#FDBB30', teamId: 1610612754, conference: 'East' },
  LAC: { name: 'Clippers', city: 'LA', primary: '#C8102E', secondary: '#1D428A', teamId: 1610612746, conference: 'West' },
  LAL: { name: 'Lakers', city: 'Los Angeles', primary: '#552583', secondary: '#FDB927', teamId: 1610612747, conference: 'West' },
  MEM: { name: 'Grizzlies', city: 'Memphis', primary: '#5D76A9', secondary: '#12173F', teamId: 1610612763, conference: 'West' },
  MIA: { name: 'Heat', city: 'Miami', primary: '#98002E', secondary: '#F9A01B', teamId: 1610612748, conference: 'East' },
  MIL: { name: 'Bucks', city: 'Milwaukee', primary: '#00471B', secondary: '#EEE1C6', teamId: 1610612749, conference: 'East' },
  MIN: { name: 'Timberwolves', city: 'Minnesota', primary: '#0C2340', secondary: '#236192', teamId: 1610612750, conference: 'West' },
  NOP: { name: 'Pelicans', city: 'New Orleans', primary: '#0C2340', secondary: '#C8102E', teamId: 1610612740, conference: 'West' },
  NYK: { name: 'Knicks', city: 'New York', primary: '#006BB6', secondary: '#F58426', teamId: 1610612752, conference: 'East' },
  OKC: { name: 'Thunder', city: 'Oklahoma City', primary: '#007AC1', secondary: '#EF3B24', teamId: 1610612760, conference: 'West' },
  ORL: { name: 'Magic', city: 'Orlando', primary: '#0077C0', secondary: '#C4CED4', teamId: 1610612753, conference: 'East' },
  PHI: { name: '76ers', city: 'Philadelphia', primary: '#006BB6', secondary: '#ED174C', teamId: 1610612755, conference: 'East' },
  PHX: { name: 'Suns', city: 'Phoenix', primary: '#1D1160', secondary: '#E56020', teamId: 1610612756, conference: 'West' },
  POR: { name: 'Trail Blazers', city: 'Portland', primary: '#E03A3E', secondary: '#000000', teamId: 1610612757, conference: 'West' },
  SAC: { name: 'Kings', city: 'Sacramento', primary: '#5A2D81', secondary: '#63727A', teamId: 1610612758, conference: 'West' },
  SAS: { name: 'Spurs', city: 'San Antonio', primary: '#C4CED4', secondary: '#000000', teamId: 1610612759, conference: 'West' },
  TOR: { name: 'Raptors', city: 'Toronto', primary: '#CE1141', secondary: '#000000', teamId: 1610612761, conference: 'East' },
  UTA: { name: 'Jazz', city: 'Utah', primary: '#002B5C', secondary: '#00471B', teamId: 1610612762, conference: 'West' },
  WAS: { name: 'Wizards', city: 'Washington', primary: '#002B5C', secondary: '#E31837', teamId: 1610612764, conference: 'East' },
}

/** Other codes the feeds use for the same team (ESPN: UTAH, NO, GS, NY, SA, WSH; NBA.com: PHO, BRK, CHO, NOH). */
const ALIASES: Record<string, string> = {
  UTAH: 'UTA', NO: 'NOP', NOH: 'NOP', NOR: 'NOP', GS: 'GSW', GSW: 'GSW', NY: 'NYK', SA: 'SAS', WSH: 'WAS', PHO: 'PHX', BRK: 'BKN', CHO: 'CHA',
}

/**
 * ESPN's logo files use its own short codes, which differ from the NBA tricodes for these teams
 * (utah.png, not uta.png; no.png, not nop.png). A 404 here shows up as a console error.
 */
const ESPN_LOGO_CODE: Record<string, string> = { UTA: 'utah', NOP: 'no', GSW: 'gs', NYK: 'ny', SAS: 'sa', WAS: 'wsh' }

const BY_ID = new Map<number, string>()
for (const [abbr, meta] of Object.entries(TEAMS)) {
  BY_ID.set(meta.teamId, abbr)
}

export function resolveAbbr(abbrOrId?: string | number | null): string | null {
  if (abbrOrId == null || abbrOrId === '') return null
  if (typeof abbrOrId === 'number' || /^\d+$/.test(String(abbrOrId))) {
    return BY_ID.get(Number(abbrOrId)) || null
  }
  const key = String(abbrOrId).toUpperCase()
  return TEAMS[key] ? key : ALIASES[key] || key
}

export function getTeamMeta(
  abbrOrId?: string | number | null,
  fallbackName?: string | null,
): TeamMeta {
  const abbr = resolveAbbr(abbrOrId) || 'NBA'
  const known = TEAMS[abbr]
  if (known) {
    return { abbr, ...known }
  }
  const name = fallbackName || abbr
  return {
    abbr,
    name,
    city: '',
    primary: '#536471',
    secondary: '#0f1419',
    teamId: typeof abbrOrId === 'number' ? abbrOrId : 0,
    conference: 'East',
  }
}

/**
 * Prefer an ESPN PNG resized by its combiner to 2x the rendered size (~5 KB instead of the
 * ~45 KB 500 px original), then the original, then NBA CDN SVG by team id.
 */
export function teamLogoUrls(meta: TeamMeta, displayPx = 48): string[] {
  const urls: string[] = []
  if (meta.abbr && meta.abbr !== 'NBA') {
    const lower = ESPN_LOGO_CODE[meta.abbr] ?? meta.abbr.toLowerCase()
    const px = Math.min(500, Math.max(32, Math.round(displayPx * 2)))
    urls.push(`https://a.espncdn.com/combiner/i?img=/i/teamlogos/nba/500/${lower}.png&h=${px}&w=${px}`)
    urls.push(`https://a.espncdn.com/i/teamlogos/nba/500/${lower}.png`)
  }
  if (meta.teamId > 0) {
    urls.push(`https://cdn.nba.com/logos/nba/${meta.teamId}/primary/L/logo.svg`)
    urls.push(`https://cdn.nba.com/logos/nba/${meta.teamId}/global/L/logo.svg`)
  }
  return urls
}

export function displayTeamName(meta: TeamMeta): string {
  if (meta.city && meta.name) return `${meta.city} ${meta.name}`
  return meta.name || meta.abbr
}
