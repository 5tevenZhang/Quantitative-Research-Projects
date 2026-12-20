# Future research

## Primary question

I plan to collect **more than one additional week of continuous multi-exchange data**. The priority is to determine whether Coinbase improves forecasts beyond both Kraken markets across independent trading days, after accounting for heterogeneous delivery. The current observations informed this question and are exploratory.

The following design is proposed for the next collection. The hypotheses and operating rules will be locked before examining future outcomes.

## Protocol to lock before the first evaluation

1. **Two primary tests.** At five seconds, compare a fixed standardized Ridge model on K and P with the same specification on K, P and C. Test spot and perpetual targets separately. Use the unified contract path once. Fit transformations and parameters solely on eligible development data. Preserve exact training indices, software versions, coefficients, thresholds and digests privately. Freeze one model set before the test. Keep rolling refits in a separate exploratory analysis.
2. **Define the estimand.** For each eligible UTC day compute 100 × (1 − full SSE / restricted SSE) on exactly matched origins. Report the equal-day mean, each day’s gain, sign fraction and pooled error ratio. Predefine minimum coverage per day, treatment of negligible return variance and the planned stopping point. Document every excluded day and do not select a stopping time using results.
3. **Protect temporal integrity.** Partition by recording and valid connection segment. Enforce receipt-time joins with the same features, history, maturity and endpoint rules as in [Methodology](Methodology.md). Include empty windows in availability summaries. Do not bridge a lost connection or splice adjacent sessions. Keep the frozen estimators unavailable to discretionary tuning.
4. **Control multiplicity.** Use paired whole-day uncertainty intervals and two-sided day-level sign randomization when its assumptions are defensible. Apply Holm at family-wise 5% across the two primary targets. Report leave-one-day-out sensitivity and dependence between adjacent days. With few days, attainable p-values are coarse. Reserve 30 seconds, subsecond horizons, model variants and other source directions for separately labelled sensitivity families.
5. **Separate timing from information.** Use common rows within the 0, 62, 63, 92, 131, 155, 193, 250 and 500 ms delay grid. Keep strict and endpoint freshness estimates, fixed and refitted delay responses, and compare book-derived best quotes with synchronized, equally thinned quote streams. Degrade only information already available. Include local scheduler lag and independent clock-quality strata.
6. **Check market conditions.** Predefine UTC segments, weekend and weekday partitions and volatility, spread, trade-intensity and depth thresholds from development data. Report joint coverage and empty cells. Compare L1 and L25, unified and legacy paths, linear and nonlinear estimators. Use fixed-phase non-overlap as a sensitivity.
7. **Define economic relevance separately.** Require a predeclared effect size tied to implementation cost. Publish net shortfall against immediate release and TWAP on common mandates, failure rates and residual treatment. Evaluate pre-print markout errors independently of at-print information. Use actual applicable fee schedules when known. A directional test must include both sides of the trade.

## Collection priorities

| Priority | Evidence to retain | Reason |
|---|---|---|
| 1 | Full run metadata, sealed manifests, hashes, session logs, heartbeat, gaps and resets | Independently reconcile receipt coverage and shutdown |
| 2 | UTC and monotonic receipt, clock segments, multiple low-round-trip references, route changes and loop delays | Bound timing uncertainty without backdating |
| 3 | Comparable depth at both exchanges, ticker controls, trades and raw protocol frames where feasible | Audit reconstruction, publication frequency and missing frames |
| 4 | Daily offline QA with hourly feed counts, invalidity, quote-age distributions and planned exclusions | Catch data loss while keeping forecast evaluation sealed |

The operator starts collection manually. Keep the complete run directory in private storage, including failed segments. An interruption produces a separate capture. Monitoring feed health must remain separate from reviewing returns and selecting models.

## Questions requiring broader coverage

Over four to six weeks, if coverage allows, prioritize day-level stability and the dependence of decay on liquidity and volatility. Next, test adaptive fitting against locked forecasts, examine longer-horizon generalization, and compare depth-aware policies in quiet and fast markets. Estimating own impact, queue position or fill probabilities requires additional order-level evidence. Consider another venue or instrument only with a defined incremental-information hypothesis and comparable timestamp semantics.
