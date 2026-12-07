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
      'Champion is the default production-style team model (calibrated win probabilities). Tree is a gradient-boosted alternative with its own probability calibration. Baseline is a simpler reference model so you can compare lean strength. Switching the model in the rail reloads that game’s prediction.',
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
