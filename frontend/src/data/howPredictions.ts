/** Human-readable copy for the footer “How predictions work” sheet. */

export const HOW_PREDICTIONS_TITLE = 'How predictions work'

export const HOW_PREDICTIONS_SECTIONS: Array<{ heading: string; body: string }> = [
  {
    heading: 'What you see on a game page',
    body:
      'Court Oracle estimates each team’s chance to win, optional confidence bands, player minute/point/rebound/assist projections, and a short game brief. Live or finished games show box scores instead of running a fresh model call.',
  },
  {
    heading: 'Champion, Tree, and Baseline',
    body:
      'Champion is the model that won the last weekly retrain: it must beat the plain logistic baseline on the same held-out games, otherwise the baseline keeps the title. When that happens, Champion and Baseline are the same model, so the picker lists it once and says so. Tree is a gradient-boosted alternative. Every model gives one calibrated home-win probability per game, and the range under it is computed for each game from that model’s own uncertainty and from how far the other models disagree. Switching the model reloads that game’s prediction.',
  },
  {
    heading: 'Feature engineering (plain language)',
    body:
      'Before predicting, we turn recent team form into inputs the model can read: scoring, rebounding, and assist trends over the last several games, rest days, fatigue-style signals, and injury/availability impact when those snapshots exist. Home/away context and opponent strength adjustments can reshape player shares so minutes and points stay realistic.',
  },
  {
    heading: 'Player projections',
    body:
      'When the player model is loaded, individuals get distinct minute and counting-stat projections. If coverage is thin, Court Oracle falls back to role-weighted recent form (not an equal split across the roster) and may redistribute minutes when someone is out.',
  },
  {
    heading: 'What this is not',
    body:
      'These numbers are demo analytics, not official NBA lines and not betting advice. Always treat market odds, injuries, and late scratches as living information outside this UI.',
  },
]
