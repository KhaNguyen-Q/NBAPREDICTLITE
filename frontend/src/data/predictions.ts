export interface PlayerPrediction {
  id: string
  playerName: string
  teamAbbr: string
  statLine: string
  overOdds: string
  underOdds: string
  /** NBA PERSON_ID for CDN headshot */
  playerId?: number
  /** Backend-resolved photo URL when available */
  photoUrl?: string
  /** Game used when navigating to GameDetail */
  gameId?: string
  homeTeamId?: number
  awayTeamId?: number
}

export const SAMPLE_PLAYER_PREDICTIONS: PlayerPrediction[] = [
  {
    id: 'p1',
    playerName: 'Tyrese Maxey',
    teamAbbr: 'PHI',
    statLine: '24.5 Points',
    overOdds: 'O -112',
    underOdds: 'U -108',
    playerId: 1630178,
  },
  {
    id: 'p2',
    playerName: 'Franz Wagner',
    teamAbbr: 'ORL',
    statLine: '0.5 Blocks',
    overOdds: 'O +133',
    underOdds: 'U -156',
    playerId: 1630532,
  },
  {
    id: 'p3',
    playerName: 'Cade Cunningham',
    teamAbbr: 'DET',
    statLine: '8.5 Assists',
    overOdds: 'O -108',
    underOdds: 'U +100',
    playerId: 1630595,
  },
  {
    id: 'p4',
    playerName: 'Jalen Williams',
    teamAbbr: 'OKC',
    statLine: '4.5 Rebounds',
    overOdds: 'O +113',
    underOdds: 'U -120',
    playerId: 1631114,
  },
  {
    id: 'p5',
    playerName: 'Coby White',
    teamAbbr: 'CHI',
    statLine: '4.5 Assists',
    overOdds: 'O +120',
    underOdds: 'U -122',
    playerId: 1629632,
  },
]
