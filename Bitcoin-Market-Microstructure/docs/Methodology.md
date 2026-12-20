# Methods and results index

## Availability in the three-market panel

Order all events by monotonic nanoseconds since run_start. The tie breaker is ascending receipt sequence. At each lookup take the last record with time no later than the cutoff. A print’s preceding book and eligible forecast use a strict inequality. The primary grid has one decision per second from 0 to 35,999. A 100 ms forecast therefore means the next 100 ms from a whole-second decision. It does not use ten predictions per second.

The midpoint is m = (bid + ask)/2. At horizon h, the response is 10,000 log[m(t+h)/m(t)] in bp. A delayed target shifts both endpoints. A delayed source uses the cut t−d for every source feature, including its history. No exchange time enters this join. Both the fit and the evaluation use identical cutoffs for a given specification. No data from a later receipt can be moved earlier. Forward label checks, completed-order eligibility and common-sample analyses are retrospective quality filters. The signal, forecast threshold and release rule use information from the decision or earlier.

For ordinary training require 11 seconds of history, exclude known scheduler and step masks, and reject sessions crossing a seed, connection boundary or reset. Last source quote age must be at most one second with continuous one-second freshness over the last 1.5 seconds. The preceding 10 seconds cannot intersect a five-second stale spell. The target must be live and at most one second old at both endpoints with no connection break. Strict analysis also disallows an interior spell older than one second. The alternative available_state screen keeps the last observable outcome on these two uninterrupted Kraken books, applies past warning time only and omits a future age or scheduler veto. See [the quality audit](Data_Quality.md) for attrition.

## Compatible ticker evaluation and frozen book transfer

The 74-hour ticker design uses UTC whole seconds on the host clock. A begins on 4 December 2026 at 10:11:25.337. Development ends on 6 December at 19:47:25.337 after three expanding validation folds. A1 ends on 7 December at 07:25:27.898390. A2 ends at 12:11:32.703588. B uses its own monotonic origin. No estimator uses a recording gap as a return or a feature.

The frozen five-second and 30-second training sets contain 206,810 and 206,631 rows. Development selected boosting at five seconds and Ridge at 30 seconds. Four sets of predictions reproduce exactly on the original A1 scoring indices (41,845 and 41,745). The continuous spot-path screen removes five more decisions per horizon for harmonized inference. This accounts for the difference from the [sealed evaluation](../results/kraken/scores.csv).

**Pool forecast errors only after complete observations exist.** In the Pt arm, B supplies Kraken spot and unified perpetual tickers plus their trades. Lt substitutes the legacy delivery path in B. Each B arm has its own mask. Both predict the spot ticker midpoint using the same frozen model as A. Form R² as one minus total squared error divided by total squared return. Recenter pooled cross-products for Pearson IC and calculate ranks across the complete eligible prediction vector for Spearman. An active period with high realized variance carries more R² weight. Pooling weights observations, with no period-level averaging.

Partition each window separately into consecutive 900-second bins from its evaluation origin. Use 5,000 paired resamples of blocks within each window with seed 1701. Keep 47, 20 and 40 blocks in A1, A2 and B, including terminal partial blocks. Use fixed phase-zero spacing within each window for the non-overlap test. The public [block totals](../results/forecasting/pooled_blocks.csv) cover the primary Pt sample. Individual ranks, predictions and the thinner phase-specific totals remain private.

The source archive, holdout manifest and serialized model are digest-pinned. The frozen Ridge uses development standardization and alpha 1. The frozen boosted tree uses 120 iterations, maximum depth 3, up to 7 leaves, learning rate 0.05, minimum leaf 256, maximum 127 bins and L2 penalty 10. In the transfer, the frozen estimators receive six features in order.

1. Spot best-queue imbalance.
2. Spot spread in bp.
3. Perpetual best-queue imbalance.
4. Perpetual minus spot log basis in bp.
5. Trailing five-second spot aggressor-signed volume divided by total volume.
6. The same trailing flow for the perpetual.

The B book transfer applies five-second quote eligibility and five seconds of continuous trade history at a 30-second trade-staleness limit, plus recorder quality screens. Ticker-derived features are mapped to comparable book top levels. Ticker and legacy variants hold the B spot book target fixed. The map preserves feature definitions but changes the delivery source. Private six-input scores are never fitted to B in the frozen experiment.

For the quote-refresh counterfactual, update one instrument to t and hold the other at t−250 ms. Both flows stay current and the basis follows the quote pair. Positive ΔR² favors the spot refresh. The matched sample intersects eligibility for all four input pairs. Both_updated means each side had a best-quote event. Both_changed requires each ending four-field quote to differ from its earlier state. Equal one-sided weighting gives the spot-only and perpetual-only update cells half their pooled frequency each, retaining both-updated and neither cells. Each bootstrap recomputes this weighting.

The A development quote-refresh result was +0.00390 [0.00189, 0.00647], and the balanced value was +0.00221 [0.00044, 0.00442]. The A both-updated interval crossed zero. The B unified both-updated estimate was +0.01638 [0.00537, 0.03522] on 9,640 selected decisions. The all-unified sample interval includes zero. This subgroup cannot replace the full comparison.

See the [feature dictionary](Data_Dictionary.md) for formulas, feed availability and units.

## Models, samples and inference

| Stage | Relative elapsed seconds | Role |
|---|---|---|
| Initial fit | [0, 21,600) | First 60% |
| Validation | [21,600, 28,800) | Next 20% |
| Fixed refit | [0, 28,800) | Final training without test outcomes |
| Test | [28,800, 36,000) | Final 20%, previously explored |
| Expanding checks | 3→4 h, 4→5 h, 5→6 h, 6→8 h | All available training history up to each start |

At every cut, training labels must mature strictly before the boundary. Validation and test labels must end strictly inside their right boundary. Earlier feature history is available to later forecasts. Model settings were fixed for the comparisons. No search over these test results selects a production model. The frozen signal threshold is fixed. The newly fitted strong-signal threshold uses the 90th absolute-score percentile of fitted training predictions through hour eight. It is a descriptive cutoff and differs from the development out-of-fold rule.

* Standardize each column with training moments for OLS and ridge. Ridge alpha 100 uses a Cholesky solver. OLS provides an unregularized baseline. Redundant basis terms can make OLS coefficients unstable.
* Histogram gradient boosting uses squared error, 100 iterations, rate 0.05, depth 3, seven leaves, at least 128 observations per leaf, 127 bins, L2 penalty 10, seed 17 and no automatic early stopping. Its role is to test interactions.
* All targets are evaluated at 100, 250, 500, 1,000, 2,000, 5,000, 10,000, 15,000, 30,000 and 60,000 ms. Primary comparisons are at 5 and 30 seconds. Each target uses fixed common eligibility across feature subsets. Predictions from the frozen ticker design and newly fitted scores live in different arrays.
* Direct comparisons add one external market to the target. Conditional comparisons add the source to the other two. Every associated price discrepancy is recomputed or removed. Both-Kraken-only fits are also reported for a Coinbase target. Legacy substitutes its own book and trades for P with the same target labels. No feature set contains the two perpetual paths together.
* The scoring grid uses MSE in bp², R² = 1 − SSE / Σy², Pearson and Spearman IC, mean signed move, predicted-minus-realized bias, intercept and slope of y on prediction, and sign agreement for y ≠ 0. ΔMSE = restricted MSE − expanded MSE. Gain percent divides that difference by restricted MSE and multiplies by 100. ΔR² uses the same numerator divided by mean y². Never read gain percent as R² points.
* Drop-one estimates refit the ridge without a feature family, then compare to the full fit. For tree importance rotate the entire aligned group by 25%, 50% or 75% of the ordered test rows, measuring the mean and range of MSE increases. This artificial permutation is a model diagnostic only. It never contributes to an actual forecast.
* Test rows are grouped by elapsed 15-minute intervals. Resample paired block totals with replacement 3,000 times using seed 1701. Recompute ratios and moments from totals. Use the 2.5th and 97.5th percentiles, without refitting. Decay uses 2,000 draws. Match each source comparison first. Sensitivities use 5- and 30-minute blocks and moving one-hour windows. Single-block summaries have no confidence bands. Non-overlap retains one fixed phase per ceiling horizon in seconds, starting at hour eight. It does not remove all serial dependence.
* For up to 12 blocks, enumerate every sign pattern of the paired loss-difference sums. The two-sided tail includes equality. Exact enumeration does not guarantee independence or symmetry. Apply Holm’s step-down correction separately within each 12-test family defined by direct or conditional comparison and L1 or depth. The main family is conditional depth. Further families include 84 ablations, 216 conditional delays and six observed-edge detector contrasts. They are sensitivity screens, with no adjustment for every unrecorded prior exploration.
* There are eight primary test blocks and 40 full-run blocks. Intervals quantify within-recording variation and exclude uncertainty about retraining, alternative windows, model choice and future regimes.

### Delivery experiment

The reference OLS design uses target and source one-second returns and queue imbalances, six-hour training, an entry shifted 250 ms and the OLS design’s duration-based 60/20/20 boundaries. It applies the collector’s receipt and session checks to the independently reconstructed inventory. Minor boundary differences are possible because the original recorder sidecars were unavailable. The main full-feature delay design starts the return at decision time and refits through hour eight. The restricted model uses both other markets. The expanded model delays only the tested source. Horizons, screening and timestamp coverage are common across doses for each direction.

Additional source delays are 0, 62, 63, 92, 131, 155, 193, 250 and 500 ms. The 63 ms dose retains the preliminary audit’s companion point. Every test is repeated with strict and endpoint rules. The `fixed_delay` control uses zero-delay coefficients and training moments while degrading Coinbase inputs only at inference. The `model_controls` comparison shifts the label entry 250 ms with a constant feature cutoff. Trained forecasts remain exploratory even where a bootstrap interval excludes zero.

### Signal decay

Use the sign of the fixed five-second prediction multiplied by the five-second log return measured from t+d to t+d+5 s. Retention divides its sample mean by the zero-delay value on the same rows. The duration is a predictive-signal half-life. There is no observation of order lifetime or matching-engine delay.

The primary delay grid in ms is 0, 10, 25, 50, 100, 250, 500, 1,000 and 2,000. The empirical method linearly interpolates the first bracket of half the initial positive value. If no bracket exists it is unresolved. Confidence limits computed from finite crossings are conditional on those crossings. Always report the resolved fraction. The smooth curves minimize squared error at those delay points with amplitude fixed at the initial mean, using A(d) = A(0) exp[−log(2) (d/H)^κ]. Use κ = 1 for a simple exponential and fit κ in [0.2, 3] for the stretched form. Log-coordinate pattern search bounds H between 10 and 5,000 ms. These shapes can extrapolate a crossing. The supplemental grid extends to ten seconds, requiring 15 seconds of common path. It does not replace the primary two-second test.

Frozen strong selection is |score| ≥ 1.4126859889915038 bp from 77,271 A out-of-fold scores. The frozen regime splits use first-six-hour medians in B for description. Refit models use training medians and their own strength cutoffs. Compare low and high intensity, ten-second realized volatility, spread, combined top size and total depth. Separate medians do not isolate causal regime effects.

## Execution and adverse selection

Price every aggressive order with the last received 25-level Kraken spot ladder at simulated release. Walk asks to buy and bids to sell. Fill the last level fractionally. Do not extrapolate past the final level. Primary order size is 0.001 BTC, with 0.01, 0.1, 1 and 5 BTC sensitivities. Delays are 0, 50, 100, 250, 500 and 1,000 ms. A shared validity mask covers all required slots. Backward joins for every slot are independently checked against exact ladder receipt times.

**Required orders.** Simulate a buy and a sell as separate counterfactuals at each ten-second arrival. Immediate uses slot 0, seeded random one of 0–4, and TWAP one-fifth per slot at one-second spacing. Model timing selects 0 when side × score ≥ 0 and 4 otherwise. The depth-aware rule switches to TWAP when the observed cost of walking at the decision exceeds max(side × score, 0), including inadequate current size. This rule sees no future ladder. Repeated TWAP requests against the exact same receipt deduct previous child quantity. A subsequent distinct state replaces displayed depth. Unchanged quantities may still have been consumed in a real market. There is no dynamic impact or replenishment guarantee.

Implementation shortfall in bp is [10,000 × side × (execution price − arrival midpoint) + fee × execution price] / arrival midpoint. Lower is better. Compare 0, 1 and 5 bp per side, with paired intervals at 5. Report common priceable attempts across all rules and each rule’s availability. The residual-cost sensitivity prices any residual at an additional 2 bp beyond touch. This is a sensitivity to the pricing convention.

**Directional simulation.** Enter on the score’s sign at t+d, exit at t+d+5 s on the opposite ladder. Decisions every ten seconds avoid overlapping positions. The fee grid is 0, 0.1, 0.25, 0.5, 1 and 5 bp per side. Gross USD equals size × side × (exit − entry). Turnover equals size × (entry + exit). Net subtracts turnover × fee / 10,000. Break-even is 10,000 × total gross / total turnover. Average slippage compares walked prices to both touches. Drawdown starts from zero and tracks peak-to-trough realized dollar P&L. Sharpe uses unannualized 15-minute net dollar returns with empty blocks included. It is descriptive. Unpriceable entries are skipped. If an entered position lacks a fully priced exit, complete is false. Its conditional results must never be presented as full-strategy P&L. Financing, permanent impact, borrow, cancellations competing with a release, and round-trip routing uncertainty are unobserved.

**Print study.** Let s be aggressor side and p the print. With m₋ the last midpoint strictly before receipt u, passive markout is 10,000 s × [p − m(u+5s)] / m₋. Negative means adverse for the passive side. Use the last one-second decision strictly before u minus the imposed minimum lag. Aligned means s × score > 0. Report the difference from opposed aggressors, a within-signal-second gap where both signs appear, one-second secondary marks, side partitions and a high-risk comparison. The pure risk score for a hypothetical side is s × score. Its signed mark predictor is −s × score. Realized print edge 10,000 s × (p − m₋) / m₋ is available only at the print. Adding it gives the separate at-print proxy. Evaluate MSE and negative-mark AUC on the same observed prints. No queue, order identity, fill probability, rebate or actual passive P&L is inferred.
