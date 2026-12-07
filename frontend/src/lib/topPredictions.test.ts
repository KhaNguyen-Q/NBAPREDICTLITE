import assert from 'node:assert/strict'
import { describe, it } from 'node:test'
import { SAMPLE_PLAYER_PREDICTIONS } from '../data/predictions.ts'
import type { UpcomingGame } from '../types.ts'
import {
  findSlateGameForTeam,
  displayPlayerName,
  gameRowsFromSlate,
  matchSamplePlayersToSlate,
  playerRowsFromSlate,
  type SlatePredictionResponse,
} from './topPredictions.ts'

function game(partial: Partial<UpcomingGame> & { game_id: string; home_team_id: number; away_team_id: number }): UpcomingGame {
  return {
    game_date: '2026-12-07',
    home_team_abbr: '',
    away_team_abbr: '',
    ...partial,
  }
}

const LAC_MIN = game({
  game_id: '22601209',
  home_team_id: 1610612750,
  away_team_id: 1610612746,
  home_team_abbr: 'MIN',
  away_team_abbr: 'LAC',
})
const OKC_PHX = game({
  game_id: '22601222',
  home_team_id: 1610612756,
  away_team_id: 1610612760,
  home_team_abbr: 'PHX',
  away_team_abbr: 'OKC',
})
const CHA_WAS = game({
  game_id: '22600342',
  home_team_id: 1610612764,
  away_team_id: 1610612766,
  home_team_abbr: 'WAS',
  away_team_abbr: 'CHA',
})
const CHI_BKN = game({
  game_id: '22601214',
  home_team_id: 1610612741,
  away_team_id: 1610612751,
  home_team_abbr: 'CHI',
  away_team_abbr: 'BKN',
})

describe('findSlateGameForTeam', () => {
  it('matches a team to the game they actually play, including aliases', () => {
    const games = [LAC_MIN, OKC_PHX, CHA_WAS]
    assert.equal(findSlateGameForTeam(games, 'OKC')?.game_id, '22601222')
    assert.equal(findSlateGameForTeam(games, 'okc')?.game_id, '22601222')
    assert.equal(findSlateGameForTeam(games, 'PHO')?.game_id, '22601222')
    assert.equal(findSlateGameForTeam(games, null, 1610612746)?.game_id, '22601209')
  })

  it('returns null when the team is not on the slate', () => {
    assert.equal(findSlateGameForTeam([LAC_MIN, CHA_WAS], 'OKC'), null)
    assert.equal(findSlateGameForTeam([LAC_MIN], 'PHI'), null)
  })
})

describe('matchSamplePlayersToSlate', () => {
  it('hides players whose team is not playing and never pairs by list index', () => {
    const games = [LAC_MIN, OKC_PHX, CHA_WAS]
    const rows = matchSamplePlayersToSlate(SAMPLE_PLAYER_PREDICTIONS, games)
    const names = rows.map((r) => r.playerName)
    // Maxey (PHI), Wagner (ORL), Cunningham (DET), White (CHI) are not on this slate.
    assert.deepEqual(names, ['Jalen Williams'])
    const jalen = rows[0]
    assert.equal(jalen.gameId, '22601222')
    assert.equal(jalen.homeTeamId, 1610612756)
    assert.equal(jalen.awayTeamId, 1610612760)
    assert.equal(jalen.sample, true)
    // Regression: the old code used games[i % n], so Jalen (index 3) landed on CHA
    // (games[3 % 3] === WAS/CHA) even though OKC was on the board.
    assert.notEqual(jalen.gameId, CHA_WAS.game_id)
    assert.notEqual(jalen.gameId, LAC_MIN.game_id)
  })

  it('attaches Chi White to the Bulls game when they are playing', () => {
    const rows = matchSamplePlayersToSlate(SAMPLE_PLAYER_PREDICTIONS, [LAC_MIN, CHI_BKN])
    const coby = rows.find((r) => r.playerName === 'Coby White')
    assert.ok(coby)
    assert.equal(coby?.gameId, '22601214')
    assert.equal(rows.find((r) => r.playerName === 'Tyrese Maxey'), undefined)
  })

  it('returns an empty list when no sample team is on the slate', () => {
    assert.deepEqual(matchSamplePlayersToSlate(SAMPLE_PLAYER_PREDICTIONS, [LAC_MIN]), [])
  })
})

describe('playerRowsFromSlate', () => {
  const slate: SlatePredictionResponse = {
    games: [
      {
        game_id: 'g-okc',
        home_team_id: 1610612756,
        away_team_id: 1610612760,
        home_team_abbr: 'PHX',
        away_team_abbr: 'OKC',
        top_recommendation: {
          player_name: 'Shai Gilgeous-Alexander',
          player_id: 1628983,
          stat: 'PTS',
          projected_value: 31.4,
          confidence_pct: 91,
          team_side: 'away',
          team_id: 1610612760,
          team_abbr: 'OKC',
          game_id: 'g-okc',
          home_team_id: 1610612756,
          away_team_id: 1610612760,
        },
      },
      {
        game_id: 'g-chi',
        home_team_id: 1610612741,
        away_team_id: 1610612751,
        home_team_abbr: 'CHI',
        away_team_abbr: 'BKN',
        top_recommendation: {
          player_name: 'Coby White',
          stat: 'AST',
          projected_value: 5.2,
          confidence_pct: 70,
          team_side: 'home',
          team_id: 1610612741,
          team_abbr: 'CHI',
          game_id: 'g-chi',
          home_team_id: 1610612741,
          away_team_id: 1610612751,
        },
      },
      {
        game_id: 'g-skip',
        home_team_id: 1,
        away_team_id: 2,
        top_recommendation: null,
      },
    ],
  }

  it('builds rows from recommendations, skips empties, sorts by confidence, and keeps the player on their game', () => {
    const rows = playerRowsFromSlate(slate)
    assert.equal(rows.length, 2)
    assert.equal(rows[0].playerName, 'Shai Gilgeous-Alexander')
    assert.equal(rows[0].gameId, 'g-okc')
    assert.equal(rows[0].teamAbbr, 'OKC')
    assert.equal(rows[0].line, '31.4 PTS')
    assert.equal(rows[1].playerName, 'Coby White')
    assert.equal(rows[1].gameId, 'g-chi')
    assert.equal(rows[0].sample, undefined)
  })

  it('drops a recommendation whose team is not in that game', () => {
    const bad: SlatePredictionResponse = {
      games: [
        {
          game_id: 'g-lac',
          home_team_id: 1610612750,
          away_team_id: 1610612746,
          top_recommendation: {
            player_name: 'Tyrese Maxey',
            stat: 'PTS',
            projected_value: 24,
            team_id: 1610612755, // PHI, not in this game
            game_id: 'g-lac',
            home_team_id: 1610612750,
            away_team_id: 1610612746,
          },
        },
      ],
    }
    assert.deepEqual(playerRowsFromSlate(bad), [])
  })
})

describe('gameRowsFromSlate', () => {
  it('uses projected home and away points for the total and does not invent an over/under', () => {
    const rows = gameRowsFromSlate({
      games: [
        {
          game_id: 'g1',
          home_team_id: 1610612740,
          away_team_id: 1610612744,
          home_team_abbr: 'NOP',
          away_team_abbr: 'GSW',
          home_win_probability: 0.65,
          away_win_probability: 0.35,
          home_fair_moneyline: -186,
          away_fair_moneyline: 154,
          projection_summary: { home_points: 114.2, away_points: 108.8 },
        },
        {
          game_id: 'g2',
          home_team_id: 1,
          away_team_id: 2,
          home_team_abbr: 'AAA',
          away_team_abbr: 'BBB',
          home_win_probability: 0.4,
          away_win_probability: 0.6,
        },
      ],
    })
    assert.equal(rows[0].projectedTotal, 223)
    assert.equal(rows[0].homePoints, 114.2)
    assert.equal(rows[0].moneylineAbbr, 'NOP')
    assert.equal(rows[1].projectedTotal, undefined)
    assert.equal(rows[1].moneylineAbbr, 'BBB')
    assert.notEqual(rows[0].projectedTotal, 190.5)
    assert.ok(!('overOdds' in rows[0]))
  })

  it('lists upcoming games without fabricated totals when the batch feed is missing', () => {
    const rows = gameRowsFromSlate(null, [LAC_MIN, OKC_PHX])
    assert.equal(rows.length, 2)
    assert.equal(rows[0].gameId, '22601209')
    assert.equal(rows[0].projectedTotal, undefined)
    assert.equal(rows[0].moneylineAbbr, undefined)
  })
})

describe('displayPlayerName', () => {
  it('turns Last, First into First Last and leaves already-plain names alone', () => {
    assert.equal(displayPlayerName('Adebayo, Bam'), 'Bam Adebayo')
    assert.equal(displayPlayerName('Gilgeous-Alexander, Shai'), 'Shai Gilgeous-Alexander')
    assert.equal(displayPlayerName('Jalen Williams'), 'Jalen Williams')
  })
})
