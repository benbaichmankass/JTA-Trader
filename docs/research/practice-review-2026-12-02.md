# Practice & methodology refresh 2026-12-02 (deltas only)

> **Doc status:** `unknown` · category `evidence` · last verified `never` · registered in [`docs/DOCUMENT-INDEX.md`](../DOCUMENT-INDEX.md) · lane `ML-FRONTIER-PREP-20261202`

Skill: `.claude/skills/frontier-research/SKILL.md` § "Practice & methodology refresh". Baseline: `docs/research/practice-review-2026-11-25.md`.
Canonical list: `docs/reference/trading-and-model-practice-principles.md`. **No principle was revised this week**, and the "Last revised" line is unchanged. Every new source is an unreviewed preprint or a secondary summary read at abstract or snippet level, which is below the bar for editing the canonical list. Gates this adds or changes: none.

## Previous refresh (11-25) gaps: state

The 11-25 refresh listed its gaps as proposals. This lane did not re-read each one. **Not done**, carried to next week. The rule is still that a gap queued after two refreshes is raised, not re-filed.

## TRADING: sources 3, deltas 1, gaps 0 new

- [PRAC] CXO Advisory summary of Hachemian, Tavernier & Van Royen (2013): stop-losses on futures trend strategies cut the maximum drawdown in crashes, and drag the best strategies (summary read). **Consistent with T2.** No change.
- [PRAC] LPL "A Tale of Two CTAs" (2026): medium-term programmes exit on signal reversal or a trail; short-term programmes use targets plus time stops (summary). **Consistent with T9.** No change.
- [ACAD, preprint] arXiv 2605.04004: MNQ intraday OHLCV momentum shows no tradable edge after costs in walk-forward 2021–25 (abstract). **Delta:** micro-futures intraday is a cost-dominated regime. This adds weight to T3 for the NT8 account. Passed to the NT8 lane as a design note (walk-through P-5). It is not filed as a separate gap, because that row owns the design.

## MODEL: sources 3, deltas 1, gaps 0 new

- [ACAD, preprint] preprints.org 202610.1262: widening a strategy search on *net* backtest performance raises the winner's out-of-sample return, mostly by selecting lower-turnover strategies (snippet). This is in **tension with R5** ("more backtests per idea means a larger live gap"). Noted, not revised: it is unreviewed, and its selection was net of cost, which our corpora already require.
- [ACAD] Falck et al., arXiv 2105.01380 (2021): sensitivity to a few observations predicts decay better than the in-sample t (abstract). **Consistent with R4 and M5.** It supports reading the `ml_entry` +0.0371 (t ≈ 1, a year read 27+ times) as weak.
- [ACAD, preprint] arXiv 2611.14539 (in-loop deflation in autonomous strategy search): only its reference list was surfaced. **Not used.**

## RESEARCH-OPS

None, because nothing in this week's sources bears on the research-ops rules (R1–R9) beyond the R5 tension above.

## Live designs re-checked against the list

- **M10 / M6, ml_entry:** the leg is promoted on a held-out number that is not deflated for 27+ reads (M13 says re-reading raises the bar). This is already the operator's 11-25 decision; no new gap.
- **T8, exit heads:** the exit-now passes are isolated with matched random controls (q0.95/q0.99), so they comply.
- **T3, D7 TP revision:** it has had no net-of-cost iteration for 2 reviews. That is walk-through P-2, existing row `ML-ENTRY-TP-REVISION`.
