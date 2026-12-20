"""Build the fixed-recording report after regenerating the aggregate figures."""

import os
from datetime import datetime, timezone

import numpy as np
from matplotlib.font_manager import FontProperties, findfont
from PIL import Image
from reportlab.lib.colors import HexColor
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics as fm
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from charts import F, M, R, read

for k, w in [("Sans", "normal"), ("Bold", "bold")]:
    fm.registerFont(TTFont(k, findfont(FontProperties(family="DejaVu Sans", weight=w))))
W, H = 612, 792
X = 43
B = W - X
A = B - X
NAME = "Bitcoin_Market_Microstructure.pdf"
# Fixed source date identifies the analysis edition and keeps independent builds comparable.
os.environ["SOURCE_DATE_EPOCH"] = str(
    int(datetime(2026, 12, 20, 18, tzinfo=timezone.utc).timestamp())
)
c = canvas.Canvas(
    str(R / "reports" / NAME), pagesize=(W, H), pageCompression=1, invariant=1
)
c.setTitle("Bitcoin Market Microstructure and Quantitative Trading Research")
c.setAuthor("Steven Zhang")
c.setCreator("Steven Zhang | Bitcoin Market Microstructure")
c.setSubject(
    "Cross-Exchange Price Discovery, Short-Horizon Return Forecasting and Execution Optimization"
)
c.setKeywords(
    "Bitcoin, Kraken, Coinbase, market microstructure, execution, adverse selection"
)


def line(x, y, r, shade="#CCBFB2", weight=0.65):
    c.setStrokeColor(HexColor(shade))
    c.setLineWidth(weight)
    c.line(x, H - y, r, H - y)


def box(x, y, w, h, col):
    c.setFillColor(HexColor(col))
    c.rect(x, H - y - h, w, h, stroke=0, fill=1)


def text(x, y, s, size=10, b=False, right=False):
    assert (
        x + (-1 if right else 1) * width(str(s), size, b) >= 15
        and x + (-1 if right else 1) * width(str(s), size, b) <= W - 15
    ), (x, y, s)
    c.setFillColorRGB(0, 0, 0)
    c.setFont("Bold" if b else "Sans", size)
    (c.drawRightString if right else c.drawString)(x, H - y, str(s))


def width(s, size, b=False):
    return fm.stringWidth(str(s), "Bold" if b else "Sans", size)


def wrap(s, w, size, b=False):
    rows = []
    t = ""
    for word in s.split():
        z = (t + " " + word).strip()
        if t and width(z, size, b) > w:
            rows.append(t)
            t = word
        else:
            t = z
    return rows + [t]


def para(s, size=10.3, step=14.55, after=9, b=False):
    global y
    for v in wrap(s, A, size, b):
        text(X, y + size, v, size, b)
        y += step
    y += after


def sub(s):
    global y
    text(X, y + 12, s, 12, True)
    y += 20


def note(s):
    para(s, 8.55, 11.7, 10)


def page(no, kind, title, summary):
    global y, number
    number = no
    c.bookmarkPage(f"p{no}")
    c.addOutlineEntry(f"{no:02d}   {title}", f"p{no}")
    box(X, 24, 22, 4, "#AB512F")
    box(X + 25, 24, 8, 4, "#266F60")
    text(X, 44, "BITCOIN MARKET MICROSTRUCTURE     /     STEVEN ZHANG", 8.15, True)
    text(B, 44, "DECEMBER 2026      /      " + str(no).zfill(2), 8.2, True, True)
    line(X, 54, B)
    text(X, 76, kind.upper(), 9.0, True)
    size = min(22.5, A / width(title, 1, True))
    text(X, 105, title, size, True)
    y = 116
    para(summary, 11, 15.4, 11)


def finish(foot):
    print("Page", number, "ends", int(y))
    if y > 747:
        print("OVERFLOW", number, y)
    line(X, 750, B)
    text(X, 767, foot, 7.75)
    text(B, 767, "STEVEN ZHANG   /   " + str(number).zfill(2), 7.75, True, True)
    assert width(foot, 7.75) < A - width("STEVEN ZHANG   /   02", 7.75, True) - 13
    c.showPage()


def exhibit(num, caption):
    global y
    f = next(F.glob(str(num).zfill(2) + "_*.png"))
    w, h = Image.open(f).size
    h = h * A / w
    c.drawImage(ImageReader(str(f)), X, H - y - h, width=A, height=h)
    y += h + 5
    note(caption)


def table(cols, rows, weights, sz=9.2, step=18, first=1):
    global y
    widths = np.array(weights) * A / sum(weights)
    for i, row in enumerate([cols] + list(rows)):
        if i == 0 or i % 2 == 0:
            box(X, y, A, step, "#EDE5DC" if i == 0 else "#F8F6F3")
        x = X
        for j, (string, cell) in enumerate(zip(row, widths)):
            fs = min(sz, (cell - 10) / max(width(string, 1, i == 0), 1))
            if fs < 7.6:
                print("small", number, string, round(fs, 1))
            text(
                x + 5 if j < first else x + cell - 5,
                y + step / 2 + fs * 0.34,
                string,
                fs,
                i == 0,
                j >= first,
            )
            x += cell
        y += step
    line(X, y, B)
    y += 10


def call(title, s):
    global y
    a = wrap(s, A - 28, 9.95)
    h = 32 + len(a) * 13.8
    box(X, y, A, h, "#F4EFE8")
    box(X, y, 3, h, "#BB6640")
    text(X + 13, y + 16, title, 10.2, True)
    for i, u in enumerate(a):
        text(X + 13, y + 32 + i * 13.8, u, 9.95)
    y += h + 8


def fmt(x, n=2):
    return f"{x:.{n}f}".replace("-", "−")


def ci(r, key="gain_pct", scale=1, n=2):
    return " – ".join(
        fmt(getattr(r, key + suffix) * scale, n) for suffix in ["_lo", "_hi"]
    )


def arow(stem, query, ref=False):
    d = read(stem, ref).query(query)
    assert len(d) == 1, (stem, query, len(d))
    return d.iloc[0]


def rows_for(stem, query):
    return read(stem).query(query).itertuples()


def link(label, url, top):
    c.setFillColor(HexColor("#185492"))
    c.setFont("Sans", 9.3)
    c.drawString(X, H - top, label)
    c.linkURL(url, (X, H - top - 2, X + width(label, 9.3), H - top + 10), relative=0)


def start(ch, no, title, summary):
    names = [
        "",
        "Market data infrastructure",
        "Microstructure and features",
        "Return forecasting",
        "Cross-exchange price discovery",
        "Predictive-signal decay",
        "Execution and economic value",
        "Conclusions and future research",
    ]
    page(no, f"Chapter {ch}     /     {names[ch]}", title, summary)


def part(title, body):
    sub(title)
    para(body)


number = 1
box(X, 40, 34, 5, "#B15534")
box(X + 38, 40, 13, 5, "#197367")
text(X, 71, "ONGOING INDEPENDENT RESEARCH", 9.5, True)
text(B, 71, "DECEMBER 2026", 9.5, True, True)
line(X, 87, B)
text(X, 136, "Bitcoin Market Microstructure", 28.2, True)
text(X, 173, "and Quantitative Trading Research", 26.5, True)
text(X, 214, "Cross-Exchange Price Discovery, Short-Horizon Return", 15)
text(X, 235, "Forecasting and Execution Optimization", 15)
text(X, 280, "Steven Zhang", 13, True)
y = 305
exhibit(
    11,
    "Figure 1. Frozen models on the same six ticker inputs. Each point is an out-of-sample estimate. Bars span paired 95% time-block intervals. The pooled estimate combines completed forecasts from A1, A2 and B.",
)
sub("Abstract")
para(
    "This study asks when locally available Bitcoin order flow can improve a trading decision. Two separate recordings cover about 84 hours. A frozen five-second model explains 2.68% of squared ticker returns across three evaluation windows. In ten hours of three-market depth, Coinbase improves five-second Kraken forecasts after conditioning on both Kraken markets. The advantage shrinks under artificial delay and falls short of a family-wise significance test. A small required order benefits from timing in displayed-book replay. Directional returns fail to cover the tested five-basis-point fee per side."
)
link(
    "Project, aggregate results and reproducible notebooks",
    "https://github.com/5tevenZhang/Quantitative-Research-Projects/tree/main/Bitcoin-Market-Microstructure",
    724,
)
finish("Independent empirical study   /   Bitcoin spot and perpetual futures")

page(
    2,
    "Executive summary",
    "What the evidence supports",
    "The strongest generalization result comes from carrying a frozen model across time. The most interesting market comparison comes from a much smaller two-hour test.",
)
part(
    "Forecasts generalize more reliably at five seconds",
    "On 93,023 eligible out-of-sample ticker decisions the boosted model has Pearson IC 0.1822 and R² 2.68% [2.14%, 3.25%]. A fixed non-overlap phase gives 3.03% on 18,607 decisions. At 30 seconds Ridge beats boosting, yet its pooled R² interval includes zero. Strategy returns require separate analysis.",
)
part(
    "Coinbase contributes information at the collector",
    "Adding Coinbase to both Kraken books lowers five-second Ridge loss by 2.62% for spot and 3.83% for the perpetual. Each gain is positive in eight of eight quarter-hours. A two-sided sign test reaches 0.0078 before correction and 0.0938 after Holm adjustment. The data support follow-up, with economic leadership unresolved.",
)
part(
    "Trading implications depend on the decision",
    "The frozen model’s half-life varies by market conditions. At 100 ms of release delay, timing a required 0.001 BTC order saves 0.102 bp against TWAP on 6,980 simulated orders. For 119 strong directional round trips of that size the break-even fee is 0.289 bp per side. Passive trades opposite a model-aligned aggressor have worse subsequent marks.",
)
sub("Contents and research questions")
table(
    ["Chapter", "Question", "Pages"],
    [
        [
            "1   Infrastructure",
            "Which observations were available and reliable?",
            "3–4",
        ],
        ["2   Microstructure", "What do the queues, flows and prices measure?", "5–6"],
        ["3   Forecasting", "Do scores travel across time and horizons?", "7–9"],
        ["4   Price discovery", "What can other markets add after delay?", "10–12"],
        ["5   Decay", "How quickly does a signed move dissipate?", "13–14"],
        ["6   Execution", "Where can forecasts reduce costs or flag risk?", "15–17"],
        ["7   Conclusions", "What requires independent trading days?", "18"],
        ["Appendix", "Inference, replication and references", "19–20"],
    ],
    [32, 55, 13],
    9.1,
    18,
    2,
)
note(
    "Intervals describe sampling variability within the available windows. All three-market research is exploratory because the data have been examined. K, P and C denote Kraken spot, Kraken perpetual and Coinbase spot."
)
finish("Reading guide   /   R² uses zero return as the benchmark. One bp is 0.01%.")

start(
    1,
    3,
    "Two recordings, separate market clocks",
    "Use the long ticker panel to test time transfer and the synchronized depth panel to isolate contributions from each market. Only the latter supports three-way comparisons.",
)
exhibit(
    10,
    "Figure 2. Research workflow. Each new connection starts with its own seed. A recording boundary or an affected feed reset ends the valid path.",
)
table(
    ["Panel • UTC in December 2026", "Hours", "Markets", "Data and role"],
    [
        ["A   04 10:11 to 07 12:11", "74.00", "K, P", "Ticker + trades • receipt µs"],
        [
            "A development • to 06 19:47",
            "57.60",
            "K, P",
            "Three folds • fit and freeze",
        ],
        ["A1   06 19:47 to 07 07:25", "11.63", "K, P", "First evaluation window"],
        ["A2   07 07:25 to 07 12:11", "4.77", "K, P", "Temporal stability"],
        ["B   19 22:18 to 20 08:18", "10.00", "K, P, C", "25 levels • monotonic ns"],
    ],
    [36, 11, 15, 38],
    9.1,
    18,
    1,
)
para(
    "A contains 14,955,662 messages across 53,328 files. Exchange time exceeds local receipt on 85.50% of messages. Only local receipt determines availability. K is BTC/USD and P is PF_XBTUSD. B contains 36,991,809 market records plus 11,395 system records. C is BTC-USD. Unified P and legacy L are two delivery paths for the same perpetual. All 54,384 prints paired on price, size, side and exchange millisecond. Primary models use P once."
)
para(
    "The asynchronous recorder sequences public WebSocket frames, reconstructs displayed states and writes partitioned Parquet. B contains 36,167,368 book states. The two storage archives meet after part 2,113 with 26.752 ms between receipts and no missing sequence number. A and B have no common timeline."
)
finish(
    "Sources   /   quality • ticker_capture, coverage, symbols, feeds and perp_pairs"
)

start(
    1,
    4,
    "When is a book usable?",
    "The stored states pass structural checks. Gaps and timestamp conventions still change which questions these states can answer.",
)
exhibit(
    12,
    "Figure 3. Hourly coverage in B. Book age is time since receipt of the most recent valid book. Kraken spot has the widest variation in one-second freshness. A silent feed can also reflect inactivity.",
)
para(
    "All 4,529 B files passed ZIP reads, full Arrow validation and receipt-order checks. No retained book was locked, crossed or malformed. Recomputed top-ten CRC32 matched all 15,070,905 Kraken spot and unified perpetual book states. Legacy updates were sequential. The source manifests and raw wire frames are absent. Replaying every rejected delta or proving complete exchange delivery remains impossible."
)
table(
    ["Coinbase seed • 20 Dec UTC", "Gap (s)", "Live after (ms)", "5 s / 30 s windows"],
    [
        [
            r.UTC.split()[1][:8] + "  " + r.event,
            fmt(r.between_s, 3),
            fmt(r.snap_to_live_ms, 0),
            f"{r.affected_5s} / {r.affected_30s}",
        ]
        for r in read("reconnects").itertuples()
    ],
    [37, 14, 21, 28],
)
note(
    "Gross intersections include 11 seconds of history and a full label. They overlap other filters. The last outage falls in the test. Three disconnects lacked a close frame. The first seed shown was an in-session reset."
)
para(
    "The replay kept 302,014 distinct Coinbase prints after dropping 308 repeats. Of 59,427 trade-time reversals, 59,424 were within frames and three coincided with repeat IDs. Controls omitted from market storage prevent attributing 35,998 skipped sequence numbers. No gap alarm was recorded. A 60-second reset buffer leaves five-second gains of 2.62% and 3.89% on 6,084 and 6,168 decisions."
)
finish(
    "Sources   /   quality • checksums, hourly_coverage, coinbase_frames, trade_clock and reconnects"
)

start(
    2,
    5,
    "Measuring pressure at the touch",
    "A limit order book offers two different signals. Its state describes the liquidity available now. Changes in that state describe which side has been gaining or losing liquidity.",
)
part(
    "Midpoint and future return",
    "For bid b and ask a, the midpoint is m = (a + b)/2 and the spread is S = 10,000(a − b)/m in basis points. The label is y(t,h) = 10,000 log[m(t + h)/m(t)]. Both endpoints use only quotes received by their respective cutoffs. The midpoint is a valuation convention. Aggressive orders cross to the other side.",
)
part(
    "Queue imbalance at several ranks",
    "Let B(k) and A(k) denote cumulative displayed bid and ask quantities through rank k. Define Q(k) = [B(k) − A(k)] / [B(k) + A(k)] for k in {1, 5, 10, 25}. A thin ask queue may clear sooner, allowing the best ask to rise. Behind the touch, liquidity can either cushion or reinforce a move. The relationship is empirical [1].",
)
part(
    "Microprice and relative value",
    "The weighted midpoint is [a B(1) + b A(1)] / [B(1) + A(1)]. Its deviation from m equals Q(1) times half the spread. The model encodes that interaction once. A narrow spread limits the price distance associated with even a large imbalance. Wider queues can make trade size more relevant than the sign of the last print.",
)
part(
    "A portable six-input model",
    "The frozen model uses spot Q(1), spot S, perpetual Q(1), the log perpetual-to-spot midpoint ratio in bp and separate signed-volume ratios for the preceding five seconds. The ratio is buyer-initiated minus seller-initiated volume divided by total volume. An eligible empty interval contributes zero. Ticker and book-top inputs are kept as distinct experiments.",
)
part(
    "A measurable view of liquidity",
    "Measure concentration by the share of displayed quantity at the touch and slope by the bid–ask difference in price distance per unit of depth. Realized volatility is the square root of the sum of ten squared one-second returns. A wide book and frequent trades can signal very different short-term risks even at equal imbalance.",
)
call(
    "Availability is part of the definition",
    "At time t, choose the last received state with receipt time at or before t. For a delayed source replace t with t − d in every associated feature and history. Exchange timestamps enter diagnostics only. Ties follow receipt order. Print studies require strictly prior information.",
)
finish(
    "Sources   /   src • ticker, features, grid and transfer   /   Definitions in Data_Dictionary.md"
)

start(
    2,
    6,
    "What depth contributes",
    "The value of several price levels depends on what else the model knows. Deep queues can partly substitute for information from another venue.",
)
exhibit(
    4,
    "Figure 4. Five-second Ridge loss reduction from retaining each selected family in the full three-market design. Bars give paired 95% intervals. All 14 families and both horizons are in the tables.",
)
para(
    "For rank j, bid flow adds the new size when price rises, subtracts the old size when it falls and takes the size difference when unchanged. Ask flow reverses price direction and sign. Sum signed flow through the selected ranks and over the lookback [2]. Rank migration can move the statistic without a new order. Same-price additions and removals proxy replenishment and depletion. Trades and cancellations cannot always be distinguished."
)
para(
    "The panel adds book slope, depth, concentration, one- and five-second returns and basis changes, ten-second realized volatility, quote age, update rates and trade counts. Pairwise log price gaps are linearly dependent. In the 20,041-row spot development mask, five-second perpetual and Coinbase returns correlate at 0.938. Dropping one feature can leave substitutes intact."
)
table(
    ["K target • 5 s", "Inputs", "Depth gain", "95% interval"],
    [
        [r.restricted.split("_")[0], "L1 → 25 ranks", fmt(r.gain_pct) + "%", ci(r)]
        for r in rows_for("contrasts", "target=='K' and h==5000 and family=='depth'")
    ],
    [20, 25, 22, 33],
)
note(
    "All four comparisons use 6,186 decisions. L1 includes activity in the book stream. Removing that activity as well gives just 0.045% incremental gain for the full panel. Depth effects are exploratory."
)
finish(
    "Sources   /   forecasting • columns, contrasts, correlations, ablation_adjusted and importance"
)

start(
    3,
    7,
    "A common test of time transfer",
    "Three eligible windows support one comparable six-feature spot forecast. Only finished forecast–outcome pairs enter the joint estimate.",
)
para(
    "The development period in A selects boosting for five seconds and Ridge for 30 seconds. Respectively 206,810 and 206,631 training labels matured before the cut. A1 scores reproduce exactly on 41,845 and 41,745 archived origins. Requiring a valid spot path removes five more origins per horizon. A2 and B remain out of period with parameters held fixed."
)
d = read("pooled_scores").query(
    "arm=='Pt' and sample=='all' and ((model=='tree' and h==5) or (model=='ridge' and h==30))"
)
table(
    ["Horizon", "Window", "Pairs", "Pearson", "Rank IC", "R² (%)", "95% interval, %"],
    [
        [
            str(r.h) + " s",
            r.period,
            f"{r.n:,}",
            fmt(r.ic, 4),
            fmt(r.rank_ic, 4),
            fmt(100 * r.r2),
            ci(r, "r2", 100),
        ]
        for r in d.itertuples()
    ],
    [12, 13, 12, 13, 13, 12, 25],
    9.1,
    19,
    2,
)
note(
    "Table 1. The ticker evaluation uses unified P in B. Legacy substitution yields five-second tree R² of 4.43% on 34,081 B pairs. These interfaces have different message schedules."
)
part(
    "Why does higher correlation coexist with lower R²?",
    "Correlation measures co-movement after centering and rescaling. Squared error also penalizes bias and miscalibration. A2 has higher five-second correlation than A1 and lower R². The joint estimate recomputes the numerator and denominator from individual errors. It does not weight each period equally.",
)
part(
    "The ranking depends on horizon",
    "Pooling 107 time blocks within their respective windows, boosting reduces five-second error by 0.738% [0.336%, 1.138%] relative to Ridge. At 30 seconds the same contrast is −0.940% [−1.419%, −0.514%]. In this sample it is easier to rank the models than to show that the better 30-second forecast reliably beats zero.",
)
call(
    "Separate target definition",
    "On B with book-top features and a book-midpoint label the frozen tree reaches R² 6.16% on 34,992 five-second decisions. The 30-second Ridge reaches 1.99% on 33,614. These observations do not enter the pooled ticker estimate.",
)
finish(
    "Sources   /   forecasting • ticker_verification, pooled_scores, pooled_blocks, pooled_pair and frozen"
)

start(
    3,
    8,
    "Forecasting from 100 ms to one minute",
    "The panel holds the decision frequency at one per second. A 100 ms horizon changes the endpoint of the label. It does not multiply the number of decisions.",
)
exhibit(
    3,
    "Figure 5. Three-market Ridge on the final two hours. Left, R² against a zero-return benchmark. Right, share of nonzero returns. A logarithmic axis separates the shortest horizons.",
)
table(
    [
        "Target",
        "h",
        "Fit 60%",
        "Validate",
        "Refit 80%",
        "Test",
        "OLS",
        "Ridge",
        "Trees",
    ],
    [
        [
            M[r.target],
            str(r.h // 1000) + " s",
            f"{r.train6:,}",
            f"{r.validation:,}",
            f"{r.train8:,}",
            f"{r.test:,}",
            *[
                fmt(
                    100
                    * arow(
                        "scores",
                        f"target=='{r.target}' and h=={r.h} and sample=='all' and model=='{m}'",
                    ).r2
                )
                for m in ["ols", "ridge", "gbt"]
            ],
        ]
        for r in rows_for("splits", "h in [5000,30000]")
    ],
    [19, 7, 11, 12, 12, 10, 9, 10, 10],
    8.7,
    18,
)
note(
    "Table 2. Last three columns show test R² in percent. B uses expanding validation after hours 3, 4, 5 and 6. Each fit excludes labels reaching the next boundary. The same target uses common decisions across models."
)
para(
    "The spot five-second tree achieves R² 21.19% [18.20%, 24.96%], Pearson 0.461 and rank IC 0.472. Its MSE advantage over Ridge is 0.91% [−2.59%, 4.99%]. A tree can capture interactions in queues and spreads, but this comparison gives little evidence of a general nonlinear advantage. At 30 seconds all three models have negative R² on P and C."
)
para(
    "Only 109 of 6,320 spot returns move at 100 ms. Conditioning accuracy on a move answers a narrower question than predicting every tick. At five seconds, spot Ridge retains R² 19.55% on 1,222 non-overlapping observations."
)
finish("Sources   /   forecasting • splits, scores, folds and contrasts   /   B only")

start(
    3,
    9,
    "Separating model fit from feature value",
    "A matched sample helps distinguish the role of adapting the model to local conditions from the contribution of richer inputs.",
)
d = read("model_bridge").query("h==5000")
table(
    ["Five-second K forecast", "Local fit", "Test", "R² (%)", "Pearson", "Slope"],
    [
        [
            r.model.replace("_", " "),
            f"{r.training_rows:,}",
            f"{r.n:,}",
            fmt(r.r2 * 100),
            fmt(r.ic, 3),
            fmt(r.slope, 3),
        ]
        for r in d.itertuples()
    ],
    [29, 14, 12, 14, 16, 15],
    9.5,
    21,
)
note(
    "Table 3. Zero local training rows denotes a fixed model trained in A. Intersecting eligibility with the six-input design leaves 6,112 common B test decisions. In this table all models use the same book outcome."
)
part(
    "Calibration changes with the distribution",
    "Regress realized returns on the forecast, with an intercept. A slope below one indicates excess forecast dispersion on that regression line. Local six-feature Ridge reduces loss by 12.51% [7.76%, 18.19%] relative to frozen Ridge. This changes both the estimation sample and regularization strength. It cannot identify the effect of either change alone.",
)
part(
    "Why ablation and importance differ",
    "Expanding the locally fitted six features to both Kraken books adds little on this intersection. Adding Coinbase then reduces loss by 2.64% [1.35%, 3.91%]. In the separate boosted spot fit, rotating deep imbalance inputs increases five-second MSE by 0.117 bp² on average. Rotation breaks joint structure. Refitting after deleting a family lets other correlated inputs replace it.",
)
part(
    "Model and window sensitivity",
    "On the full final spot test, the five-second Ridge calibration slope is 0.856 and the boosted slope is 1.002. Among the 2,618 nonzero returns, direction agrees with the tree 78.30% of the time. The sign statistic omits 3,568 unchanged outcomes. The loss statistic includes them. Neither statistic incorporates fees or participation.",
)
call(
    "Interpretation of the test period",
    "The final two hours in B are out of sample for the fitted coefficients. Prior inspection of this recording makes model comparisons exploratory. The test cannot establish performance over independently sampled days.",
)
finish(
    "Sources   /   forecasting • model_bridge, model_bridge_pair, importance, folds, scores and rolling"
)

start(
    4,
    10,
    "Which market adds information?",
    "Measure the change in squared forecast error when an external source enters an otherwise fixed model. Compare all six directions, with and without the third market.",
)
exhibit(
    1,
    "Figure 6. Incremental information conditional on both other markets. Points show relative MSE reduction, with paired time-block 95% intervals. A negative effect means the full model made larger errors.",
)
f = read("families").query("level=='depth' and h==5000")
table(
    [
        "Source → target",
        "Pairs",
        "Direct (%)",
        "Conditional (%)",
        "95% interval",
        "Holm p",
    ],
    [
        [
            r.source + " → " + r.target,
            f"{r.n:,}",
            fmt(
                f[
                    (f.family == "direct")
                    & (f.source == r.source)
                    & (f.target == r.target)
                ].gain_pct.item()
            ),
            fmt(r.gain_pct),
            ci(r),
            fmt(r.p_holm, 4),
        ]
        for r in f.query("family=='conditional'").itertuples()
    ],
    [19, 12, 15, 19, 22, 13],
    9,
    18,
)
note(
    "Table 4. Five-second Ridge. Direct adds the source to target-only features. Conditional adds the source after both other markets. Adjusted p refers to the conditional family across six directions and two horizons."
)
para(
    "Coinbase provides the largest positive conditional reductions on this collector. It also adds information to each target alone. With Coinbase already present, adding the remaining Kraken instrument does not improve the five-second point estimate. Estimator noise, correlated inputs and delivery differences can all produce negative increments. The result cannot rank venues by their role in forming an unobserved efficient price."
)
para(
    "At 30 seconds Coinbase’s conditional estimates are −0.94% for K and −0.70% for P. Both intervals include zero. The five-second pattern is horizon specific."
)
finish(
    "Sources   /   cross_exchange • families and legacy   /   Loss reductions are relative percentages"
)

start(
    4,
    11,
    "Cadence can masquerade as leadership",
    "A publication channel changes when a price becomes observable. A best quote derived from a depth feed can change much more often than the ticker on the same contract.",
)
exhibit(
    2,
    "Figure 7. Mean publication rates and age distributions. Best-quote changes include displayed quantity. Exchange-time ages use the host wall clock. The same Coinbase frame has both an envelope time and an event time.",
)
para(
    "The unified perpetual ticker publishes 0.973 frames/s against 340.464 depth frames/s and 17.233 depth-derived best-quote changes/s. Kraken spot records 7.782 ticker frames/s and the same best-quote change rate. Equal stale-time rules alone cannot equalize market activity."
)
part(
    "A 250 ms refresh experiment",
    "Keep both trade histories current. Update one quote to t while holding the other at t − 250 ms. Recompute the basis. Positive ΔR² favors the fresher spot input. In A development the spot advantage is 0.00390 [0.00189, 0.00647] across 76,998 five-second decisions, falling to 0.00221 with balanced one-sided arrival weights.",
)
table(
    ["B • same book target", "Matched n", "ΔR²", "95% interval"],
    [
        [r.arm, f"{r.n:,}", fmt(r.delta_r2, 5), ci(r, "delta_r2", 1, 5)]
        for r in rows_for("refresh", "h==5 and sample=='matched'")
    ],
    [32, 18, 17, 33],
)
para(
    "On the matched set the unified-book interval crosses zero. Restricting to 9,640 occasions when both unified books updated yields 0.01638 [0.00537, 0.03522]. That restriction selects active intervals. Replacing P inputs with L on matched rows still gives positive five-second Coinbase contributions of 2.44% for K and 2.89% for P."
)
finish(
    "Sources   /   quality • feeds and ages   /   kraken • quote_refresh   /   cross_exchange • refresh and legacy"
)

start(
    4,
    12,
    "What happens when Coinbase arrives later?",
    "The experiment delays a source by looking further into its observed past. Its features use the last eligible receipt at or before the delayed cutoff.",
)
exhibit(
    5,
    "Figure 8. Five-second conditional gains. Shading is the pointwise 95% interval for endpoint Ridge. Strict refits remove interior staleness. Fixed fits keep the zero-delay coefficients and training transformations.",
)
para(
    "Median apparent ages in ms are 241.5 on K, 304.0 on P, 110.3 on Coinbase message time and 148.7 on the latest included Coinbase event. The differences motivate 92, 131, 155 and 193 ms stress points. The full grid also includes 0, 62, 63, 250 and 500 ms. Venue clocks, batching, timestamp conventions and routes all enter these ages."
)
table(
    ["Source → target", "Delay", "Endpoint gain", "95% interval", "Strict", "Fixed"],
    [
        [
            f"C → {v}",
            str(ms) + " ms",
            fmt(r.gain_pct),
            ci(r),
            fmt(
                arow(
                    "conditional_delay",
                    f"target=='{v}' and source=='C' and rule=='strict' and h==5000 and ms=={ms}",
                ).gain_pct
            ),
            fmt(
                arow("fixed_delay", f"target=='{v}' and h==5000 and ms=={ms}").gain_pct
            ),
        ]
        for v, mids in [("K", [0, 131, 500]), ("P", [0, 193, 500])]
        for ms in mids
        for r in [
            arow(
                "conditional_delay",
                f"target=='{v}' and source=='C' and rule=='endpoint' and h==5000 and ms=={ms}",
            )
        ]
    ],
    [21, 13, 18, 24, 12, 12],
    8.9,
    17,
)
note(
    "Table 5. Gains in percent. Endpoint and fixed use 6,186 K and 6,271 P rows. Strict uses 4,857 and 6,164. Doses are matched within each rule. The larger delay family has 216 comparisons."
)
para(
    "At the envelope-based delays, spot’s interval spans zero and the perpetual retains a smaller gain. At 500 ms both point estimates are negative. Median NTP round trips of 151 and 159 ms and 748 ms of wall-versus-monotonic drift rule out a precise economic clock correction. These curves measure the local value of timely delivery."
)
finish(
    "Sources   /   cross_exchange • conditional_delay, fixed_delay and ols_delay   /   quality • clock_sources"
)

start(
    5,
    13,
    "Half-life is a property of a forecast",
    "Fix the score at time t. Delay both ends of its five-second return, then ask how much of the expected signed move survives on exactly the same observations.",
)
exhibit(
    6,
    "Figure 9. Strong frozen spot scores. Left, mean signed return divided by its own zero-delay value. Right, the B sample with 15 seconds of complete path. The horizontal line marks half retention.",
)
para(
    "Define A(d) = mean{sign[f(t)] × 10,000 log[m(t + d + 5 s)/m(t + d)]}. For A(0) positive, the empirical half-life H is the first d at which A(d) reaches A(0)/2. Linearly interpolate within the first bracket. Strong means |f(t)| ≥ 1.41269 bp, the 90th percentile of absolute scores from 77,271 development forecasts."
)
table(
    ["Window", "Strong n", "Empirical H", "95% interval", "Exp. H", "Stretched H"],
    [
        ["A1", "2,088", "530 ms", "371 – 814", "506", "504"],
        ["A2", "2,020", "974 ms", "808 – 1,259", "975", "975"],
        ["B", "1,176", "Unresolved", "—", "1,644", "1,912"],
    ],
    [15, 14, 21, 21, 12, 17],
    9.0,
    20,
)
note(
    "Table 6. Milliseconds on the two-second grid. The fitted curve is A(0) exp[−log(2)(d/H)ᵏ]. The simple fit fixes k = 1. The stretched fit allows 0.2 to 3. Fitted values impose shape restrictions."
)
para(
    "In B, A(d) falls from 1.321 to 0.664 bp, leaving 50.2% at two seconds. Just 48.45% of bootstrap curves cross within the grid. A finite conditional interval would obscure the unresolved point estimate. On a ten-second grid, 1,151 eligible signals cross at 2,058 ms [1,331, 3,570]. The 530 and 974 ms estimates describe particular windows. Neither is a universal execution deadline."
)
finish(
    "Sources   /   kraken • fits and decay   /   signal_decay • half_life, extended_half and extended_decay"
)

start(
    5,
    14,
    "Trading activity changes the decay curve",
    "An active market can absorb displayed pressure quickly. Stratify by information available when the forecast is made, then measure the remaining signed response.",
)
d = read("regime_decay").query("series=='frozen'")
rr = []
for group, name in [
    ("volatility", "Realized volatility"),
    ("touch_size", "Best-quote size"),
    ("spread", "Relative spread"),
    ("depth25", "Total depth"),
    ("intensity", "Trade count"),
    ("strength", "Absolute score"),
]:
    z = d[d.group == group].set_index("category")
    rr.append(
        [
            name,
            *[
                k
                for side in ["low", "high"]
                for k in [
                    f"{int(z.loc[side,'n']):,}",
                    fmt(z.loc[side, "half_ms"] / 1000, 2),
                    fmt(z.loc[side, "lo"] / 1000, 2)
                    + " – "
                    + fmt(z.loc[side, "hi"] / 1000, 2),
                ]
            ],
        ]
    )
table(
    ["K • frozen", "Low n", "H (s)", "95% interval", "High n", "H (s)", "95% interval"],
    rr,
    [24, 11, 9, 17, 12, 9, 18],
    8.8,
    20,
)
note(
    "Table 7. The longer grid uses 34,429 eligible B decisions. Market-state cuts use first-six-hour medians. Strength uses the fixed out-of-fold threshold. Each row is a separate partition."
)
part(
    "Activity, liquidity and the interpretation of a split",
    "High trade count coincides with a shorter half-life. Large touch size coincides with a longer one. Volatility, liquidity and clock time co-move, and the reported intervals describe levels within groups. A difference of two reported half-lives has its own sampling uncertainty. None of these partitions isolates a causal mechanism.",
)
d = read("extended_half").query("series!='frozen' and subset=='strong'")
table(
    ["Locally fitted model", "Strong n", "H (ms)", "95% interval (ms)"],
    [
        [
            M[r.series],
            f"{r.n:,}",
            fmt(r.half_ms, 0),
            fmt(r.lo, 0) + " – " + fmt(r.hi, 0),
        ]
        for r in d.itertuples()
    ],
    [34, 16, 18, 32],
    9.5,
    20,
)
note(
    "Table 8. Strong local scores use each model’s own training cutoff. All crossings in this table resolved in every reported bootstrap draw. The instruments differ in activity and in the test rows available."
)
para(
    "In the final B forecast test, adding Coinbase to the five-second spot model cuts loss by 2.03% in the low trade-count group (3,968 decisions) and 3.50% in the high group (2,218). A forecast can add more information in a busy market even as the average signed response dissipates faster."
)
part(
    "Practical implication",
    "A routing decision depends on the remaining signal relative to spread, available quantity, fees and the risk of waiting. Even a long half-life can carry little cash value when the initial signed move is small. A shorter signal can still help select which required orders to accelerate.",
)
finish(
    "Sources   /   signal_decay • regime_decay, extended_half, extended_filters and quoted_costs"
)

start(
    6,
    15,
    "Can a directional trader retain the edge?",
    "The model predicts a midpoint. A hypothetical trader pays the displayed ask to buy and receives the displayed bid to sell, with extra levels required when size exceeds the touch.",
)
exhibit(
    7,
    "Figure 10. Simulated net basis points per 0.001 BTC trade in B. Each column shows release latency and the break-even fee per side. Fees are scenarios. Color saturates below −2 bp. Printed numbers show the full loss.",
)
para(
    "Once every ten seconds, follow the sign of the frozen forecast, optionally requiring the strong threshold. Enter at t + d and close five seconds later. Walk opposite sides of the last available spot ladder, allocating fractional final levels. Orders exceeding 25 displayed levels have no complete price. No hidden supply is assumed."
)
d = read("directional").query("period=='whole' and size==.001 and ms==100 and fee==5")
table(
    ["Signals", "Trades", "Gross $", "Net $", "Turnover $", "DD $", "Sharpe"],
    [
        [
            r.rule,
            f"{r.trades:,}",
            fmt(r.gross_usd),
            fmt(r.net_usd),
            f"{r.turnover_usd:,.0f}",
            fmt(r.drawdown_usd),
            fmt(r.sharpe, 3),
        ]
        for r in d.itertuples()
    ],
    [16, 12, 13, 14, 18, 13, 14],
    9,
    20,
)
note(
    "Table 9. Release delay 100 ms and fee 5 bp per side. DD is maximum realized dollar drawdown. Sharpe is the mean divided by the standard deviation of quarter-hour dollar P&L, including empty bins, without annualization."
)
para(
    "The 119 strong trades produce $0.32 before fees and −$5.22 net. The mean is −9.42 bp [−9.94, −8.90]. The break-even fee equals 10,000 times gross cash P&L divided by two-sided turnover, or 0.289 bp. Small positive gross returns are fragile to fees, routing and queue competition. The replay omits financing, borrow availability and permanent impact."
)
finish(
    "Sources   /   execution • directional, boundaries, size_bridge and execution_filters"
)

start(
    6,
    16,
    "Reducing the cost of a required order",
    "An execution mandate specifies both side and size. The decision is when to trade over five slots one second apart. The estimated benefit is a change in shortfall against the same arrival midpoint [5].",
)
exhibit(
    8,
    "Figure 11. Left, matched savings relative to TWAP at 100 ms and 5 bp per side. Right, incremental improvement in at-print markout MSE from Coinbase, with 95% intervals. The two panels measure different tasks.",
)
para(
    "Simulate a buy and sell separately at each eligible ten-second origin. Random uses a seeded slot. TWAP splits equally. The model trades immediately when side × score is nonnegative and in the fifth slot otherwise. Depth-aware timing switches to TWAP if the decision-time walk cost exceeds the positive part of side × score. No later book enters this choice."
)
d = read("timing").query("period=='whole' and ms==100 and fee==5 and size in [.001,5]")
t = d[d["size"] == 5].set_index("plan")
table(
    ["Policy", "0.001 BTC", "95th pct.", "5 BTC", "5 BTC unpriced"],
    [
        [
            r.plan.replace("frozen", "model").replace("_", " "),
            fmt(r.mean_bp, 3),
            fmt(r.p95_bp, 3),
            fmt(t.loc[r.plan, "mean_bp"], 3),
            f"{int(t.loc[r.plan,'unpriced']):,}",
        ]
        for r in d[d["size"] == 0.001].itertuples()
    ],
    [25, 17, 17, 15, 26],
    9,
    17,
)
note(
    "Table 10. Shortfall in bp at the same latency and fee. Of 6,980 orders, all are common at 0.001 BTC and 2,645 at 5 BTC. The large-size means condition on full displayed capacity across all policies."
)
para(
    "Small-order model timing saves 0.143 bp [0.115, 0.171] against immediate and 0.102 [0.075, 0.128] against TWAP. Adding Coinbase to local timing saves 0.011 [−0.017, 0.039] on 1,236 test orders. On repeated receipts the replay deducts prior slices. A fresh state can restore size without proving it would remain available after our own order."
)
finish(
    "Sources   /   execution • timing, saving and timing_bridge   /   Shortfall includes the scenario fee"
)

start(
    6,
    17,
    "Measuring adverse selection at the print",
    "A passive seller faces a loss when the post-trade midpoint rises above the sale price. A passive buyer faces the reverse risk. Directional forecasts can flag this exposure even when aggressive trading is expensive.",
)
exhibit(
    13,
    "Figure 12. Left, five-second passive markout gaps by minimum age of the prediction. Right, mean marks in B for aggressors aligned with or opposed to the frozen forecast at a 100 ms minimum age.",
)
para(
    "For aggressor sign s and print price p at u, the passive mark in bp is 10,000 s [p − m(u + h)] / m(u−). The denominator uses the last strictly preceding midpoint. Aligned prints have s × f positive. The latest eligible prediction precedes the print by more than the required lag. Prints provide observations of market trades, with no assumed queue position."
)
table(
    ["100 ms minimum age", "Aligned", "Opposed", "Gap (bp)", "95% interval"],
    [
        ["A1", "46,842", "32,430", "−1.070", "−1.480 to −0.714"],
        ["A2", "17,191", "14,358", "−1.431", "−1.970 to −0.987"],
        ["B", "27,094", "11,877", "−0.952", "−1.463 to −0.476"],
    ],
    [27, 15, 15, 15, 28],
    9,
    18,
)
note(
    "Table 11. Five-second gap in mean passive markouts. In B, comparing both signs within 1,196 common signal seconds gives −1.065 bp [−1.408, −0.734]. Multiple prints can share a decision."
)
para(
    "On 5,696 test prints, conditioning on the hypothetical aggressor side, the pre-print negative-mark AUC rises from 0.774 to 0.788 with Coinbase. Markout MSE falls 2.61% [−0.82%, 8.34%]. Including the realized print edge gives 4.67% [1.40%, 10.43%] with adjusted p = 0.188. The latter uses information unavailable before the print. Neither comparison establishes realizable passive profits."
)
finish(
    "Sources   /   kraken • markout   /   execution • markout, preprint, preprint_pair and detector_adjusted"
)

start(
    7,
    18,
    "What deserves an independent test?",
    "The most useful distinction is between predicting a local quote, improving a trading decision and identifying where economic information originated.",
)
part(
    "Findings with support across windows",
    "The frozen five-second tree improves on zero in A1, A2 and B. Aggressors trading with the forecast are associated with worse subsequent passive marks in all three windows. The magnitude of signal decay changes enough to make a single execution deadline misleading. A 30-second forecast can have positive IC yet increase squared error.",
)
part(
    "Conclusions that depend on the benchmark",
    "Depth materially helps the spot-only specification. With three markets its point contribution is small. The 0.102 bp timing advantage over TWAP depends on pricing displayed liquidity. A sensitivity that prices residual size 2 bp beyond the touch gives −0.020 bp [−0.052, 0.011]. A1 and A2 show −0.015 and −0.068 bp against TWAP under the ticker convention. These different execution designs cannot be pooled.",
)
part(
    "Priority for continuing research",
    "I plan to collect more than one additional week of continuous multi-exchange data. The primary question is whether Coinbase improves five-second predictions for Kraken spot and perpetual futures beyond both Kraken feeds across independent trading days. The next observations will be reserved for a predefined out-of-sample test, with model settings and the decision rule locked before inspecting outcomes.",
)
para(
    "Keep feed definitions, delivery-delay scenarios and feature cutoffs fixed. Measure gains within days, repeat with matched publication cadence, control for liquidity, depth, time of day, volatility and intensity, and correct for the two primary targets. Report net economic effects separately. Preserve all rejected windows and show how missing sessions affect results."
)
part(
    "What needs weeks of observation",
    "Regime stability, intraday seasonality, persistent longer-horizon gains, decay variation and adaptation need multiple independent days per condition. Compare a fixed model with a separately declared adaptive rule. Additional venues are useful if they separate routing effects from common news. Estimating impact, fill probabilities and queue effects also requires order-level evidence beyond displayed books.",
)
call(
    "Current conclusion",
    "Coinbase is a promising delivery-sensitive predictor at this collector. Unique economic price leadership, stable incremental execution savings and net directional profitability remain unestablished.",
)
finish(
    "Research outlook   /   Extended collection and confirmatory evaluation are planned"
)

page(
    19,
    "Appendix A     /     Statistical design",
    "Why intervals and adjusted tests differ",
    "Loss differences are paired before resampling. The effective number of time periods is far smaller than the number of overlapping forecasts.",
)
exhibit(
    9,
    "Figure 13. Relative loss reductions from Coinbase beyond K and P within consecutive 15-minute test blocks. At five seconds all eight blocks favor the expanded model. At 30 seconds the sign varies.",
)
part(
    "Within-window uncertainty",
    "Define G = 100 × (SSE restricted − SSE full) / SSE restricted. Sum losses within equal elapsed blocks. Draw paired blocks with replacement and recompute the ratio. Report percentile 95% limits from 3,000 draws for B comparisons, 2,000 for decay and 5,000 stratified draws for the ticker pool. Blocking preserves short-range dependence [3]. It assumes the chosen scale captures relevant clustering.",
)
part(
    "A coarse exact reference distribution",
    "Enumerate the 256 sign patterns on eight block loss differences. Under symmetry and independence, the smallest two-sided p is 2/256. The conditional depth family includes 12 tests, so the first Holm threshold is 0.05/12 [4]. Even unanimous signs cannot clear it. A pointwise bootstrap interval can exclude zero while this adjusted test remains inconclusive.",
)
para(
    "Separate sensitivity families cover L1, direct effects, 84 ablations, 216 delay contrasts and six at-print comparisons. These corrections do not cover every choice informed by prior inspection. Fixed-phase non-overlap, shorter and longer blocks and disjoint time slices address different sources of fragility. No interval measures the full uncertainty of model selection or future regimes."
)
para(
    "With non-overlapping returns the conditional Coinbase gains are 2.33% [0.33%, 4.89%] on 1,222 K forecasts and 2.55% [1.45%, 4.06%] on 1,240 P forecasts. In moving one-hour windows, K Ridge R² falls from 22.50% in the first hour to 17.33% in the last. Eight blocks reveal time variation but cannot identify a stable daily effect."
)
finish(
    "Sources   /   cross_exchange • coinbase_blocks and families   /   src • inference and pooling"
)

page(
    20,
    "Appendix B     /     Research record",
    "Replication and references",
    "The public experiment starts with aggregate results. Rebuilding event-level forecasts requires restricted inputs. A synthetic offline example exercises session boundaries and fitting.",
)
sub("Reconstruction sequence")
table(
    ["Stage", "Implementation and checks"],
    [
        [
            "Receipt audit",
            "Verify ZIP members, Arrow fields, ladder order, checksums and clocks.",
        ],
        [
            "Ticker replay",
            "Check training counts and four saved forecast vectors against A1.",
        ],
        [
            "Aligned panel",
            "Build as-of features, apply masks and purge labels at each cut.",
        ],
        [
            "Evaluation",
            "Match observations, resample paired blocks and adjust test families.",
        ],
        [
            "Execution",
            "Walk finite ladders, price costs and distinguish pre-print information.",
        ],
        [
            "Publication",
            "Export named aggregate tables, rerun notebooks and validate figures.",
        ],
    ],
    [24, 76],
    9.15,
    19,
    2,
)
para(
    "Ridge uses development-standardized inputs with penalty 1 in the frozen design and 100 in the panel. OLS is unpenalized. Histogram boosting uses 120 or 100 rounds respectively, depth three, seven leaves, learning rate 0.05, 127 bins, L2 penalty 10 and leaves of at least 256 or 128 observations. Automatic early stopping is disabled. The seed is 17."
)
para(
    "Per-rule ledgers report attrition in application order. For the K five-second panel, 36,000 origins lose 16 at the edges, 924 to clock and scheduler masks, 2,136 to source checks and 289 to target checks, leaving 32,635 before split purging. The test includes 6,186. Full settings and denominators accompany each results family."
)
sub("Selected references")
for title in [
    "[1] Gould, M. D. and Bonart, J. (2016). Queue Imbalance as a One-Tick-Ahead Price Predictor in a Limit Order Book. doi 10.1142/S2382626616500064.",
    "[2] Cont, R., Kukanov, A. and Stoikov, S. (2014). The Price Impact of Order Book Events. Journal of Financial Econometrics 12, 47–88. doi 10.1093/jjfinec/nbt003.",
    "[3] Künsch, H. R. (1989). The Jackknife and the Bootstrap for General Stationary Observations. Annals of Statistics 17, 1217–1241. doi 10.1214/aos/1176347265.",
    "[4] Holm, S. (1979). A Simple Sequentially Rejective Multiple Test Procedure. Scandinavian Journal of Statistics 6, 65–70. doi 10.2307/4615733.",
    "[5] Almgren, R. and Chriss, N. (2001). Optimal Execution of Portfolio Transactions. Journal of Risk 3, 5–39. doi 10.21314/JOR.2001.041.",
]:
    para(title, 9.25, 12.35, 6)
link(
    "Methods, replication commands and data interfaces",
    "https://github.com/5tevenZhang/Quantitative-Research-Projects/tree/main/Bitcoin-Market-Microstructure/docs",
    723,
)
finish(
    "Steven Zhang   /   Bitcoin Market Microstructure and Quantitative Trading Research"
)
c.save()
