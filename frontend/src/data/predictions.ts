export interface PlayerPrediction {
  id: string
  playerName: string
  teamAbbr: string
  /** Short market line, e.g. "24.5 Points" */
  line: string
  overOdds: string
  underOdds: string
  /** Which side the board leans */
  lean: 'over' | 'under'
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
    line: '24.5 PTS',
    overOdds: 'O -112',
    underOdds: 'U -108',
    lean: 'over',
    playerId: 1630178,
  },
  {
    id: 'p2',
    playerName: 'Franz Wagner',
    teamAbbr: 'ORL',
    line: '0.5 BLK',
    overOdds: 'O +133',
    underOdds: 'U -156',
    lean: 'under',
    playerId: 1630532,
  },
  {
    id: 'p3',
    playerName: 'Cade Cunningham',
    teamAbbr: 'DET',
    line: '8.5 AST',
    overOdds: 'O -108',
    underOdds: 'U +100',
    lean: 'over',
    playerId: 1630595,
  },
  {
    id: 'p4',
    playerName: 'Jalen Williams',
    teamAbbr: 'OKC',
    line: '4.5 REB',
    overOdds: 'O +113',
    underOdds: 'U -120',
    lean: 'under',
    playerId: 1631114,
  },
  {
    id: 'p5',
    playerName: 'Coby White',
    teamAbbr: 'CHI',
    line: '4.5 AST',
    overOdds: 'O +120',
    underOdds: 'U -122',
    lean: 'over',
    playerId: 1629632,
  },
]
