"""Re-execute self-contained aggregate notebooks. No private inputs required."""

from pathlib import Path
from textwrap import dedent

import nbformat as nb
from IPython.core.interactiveshell import InteractiveShell
from IPython.utils.capture import capture_output

ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / "notebooks"
DEST.mkdir(exist_ok=True)


def make(stem, title, question, *sections):
    data = nb.v4.new_notebook(
        metadata=dict(
            kernelspec={
                "display_name": "Python 3",
                "language": "python",
                "name": "python3",
            }
        )
    )
    md = lambda s: nb.v4.new_markdown_cell(s)
    code = lambda s: nb.v4.new_code_cell(dedent(s).strip())
    data.cells = [
        md(
            "# "
            + title
            + "\n\n"
            + question
            + "\n\n*Steven Zhang  ·  December 2026  ·  Exploratory evidence.* This notebook uses public aggregates. Event reconstruction and model fitting require the private recordings. A1 and A2 are separate Kraken evaluation windows. B includes three markets."
        ),
        code("""
        from pathlib import Path
        import pandas as pd
        import numpy as np
        from IPython.display import display, Image
        root = Path.cwd() if Path('results').is_dir() else Path.cwd().parent
        import sys
        sys.path.insert(0,str(root/'src'))
        from charts import read, ALL
        pd.set_option('display.max_columns',12)
        def figure(number):
            ALL[number-1]()
            display(Image(filename=str(next((root/'figures').glob(f'{number:02d}_*.png'))),width=860))
        def show(frame, columns):
            display(frame[columns.split()].round(4).reset_index(drop=True))
        print('K = Kraken spot     P = unified perpetual     C = Coinbase     L = legacy perpetual')
        """),
    ]
    for heading, body in sections:
        data.cells.extend([md("## " + heading), code(body)])
    # In-process IPython runner, including for offline machines without local kernel sockets.
    shell = InteractiveShell.instance()
    shell.reset(new_session=False)
    count = 0
    for cell in data.cells:
        if cell.cell_type != "code":
            continue
        count += 1
        with capture_output() as cap:
            result = shell.run_cell(cell.source, store_history=False)
        result.raise_error()
        cell.execution_count = count
        if cap.stdout:
            cell.outputs.append(
                nb.v4.new_output("stream", name="stdout", text=cap.stdout)
            )
        for obj in cap.outputs:
            cell.outputs.append(
                nb.v4.new_output("display_data", data=obj.data, metadata=obj.metadata)
            )
        if cap.stderr:
            cell.outputs.append(
                nb.v4.new_output("stream", name="stderr", text=cap.stderr)
            )
    for cell in data.cells:
        cell.metadata.pop("execution", None)
        if cell.cell_type == "code":
            assert cell.execution_count is not None and len(cell.outputs) > 0
    for j, cell in enumerate(data.cells):
        cell.id = f"{stem[:2]}-cell-{j:02d}"
    nb.validate(data)
    nb.write(data, DEST / (stem + ".ipynb"))
    print(stem, "passed", flush=True)


if __name__ == "__main__":
    make(
        "01_Data_Engineering",
        "01   Market data infrastructure",
        "Which records can enter a prediction? Clock differences are diagnostics. Every join uses locally available information.",
        (
            "Reconcile receipts, roles and feeds",
            """
        a=read('ticker_capture')
        b=read('coverage')
        feeds=read('feeds')
        assert a.rows.sum()==14955662 and a.parts.sum()==53328
        assert b.rows.sum()-b.market.sum()==11395 and b.market.sum()==feeds.rows.sum()
        assert read('asof_checks').future_receipts.sum()==0
        show(a,'feed rows parts ahead gaps')
        show(b,'archive parts rows market validated seam_ms')
        figure(10)
    """,
        ),
        (
            "Trace resets and assess coverage",
            """
        r=read('reconnects')
        assert (r.event=='reconnect').sum()==3
        show(r,'event reset_s between_s grid_gap affected_5s affected_30s')
        show(read('checksums'),'venue checked mismatches')
        figure(12)
    """,
        ),
        (
            "Verify synthetic joins in two independent sessions",
            """
        from demo import run
        run()
    """,
        ),
    )
    make(
        "02_Feature_Engineering",
        "02   Order flow, depth and redundancy",
        "Can deeper queues explain price changes after other markets enter the model? Queue imbalance is the difference in bid and ask quantities divided by their sum.",
        (
            "Count inputs and inspect correlation in the development sample",
            """
        q=read('columns')
        assert len(q)==105
        display(q.groupby('family').agg(columns=('column','size'),at_L1=('l1','sum')))
        show(read('correlations').head(6),'feature_a feature_b rho n')
    """,
        ),
        (
            "Compare level one and depth on identical rows",
            """
        q=read('contrasts').query("target=='K' and h==5000 and family=='depth'")
        assert q.n.nunique()==1
        show(q,'restricted expanded n gain_pct gain_pct_lo gain_pct_hi')
        figure(4)
    """,
        ),
        (
            "Inspect all families, including negative estimates",
            """
        q=read('ablation_adjusted').query("target=='K' and h==5000")
        show(q,'group features_removed gain_pct gain_pct_lo gain_pct_hi p_holm')
    """,
        ),
    )
    make(
        "03_Return_Forecasting",
        "03   Horizon and generalization",
        "How well do fixed forecasts travel? Pool sufficient statistics only after forming complete ticker observations inside each period. The book models use a separate design.",
        (
            "Rebuild the stratified bootstrap from block sums",
            """
        from pooling import stratified,summarize
        rows=[]
        for h,b in read('pooled_blocks').groupby('h'):
            draws=stratified(b)
            for model in ['tree','ridge']:
                scores=summarize(draws,model)
                value=scores['r2']
                lo,hi=np.quantile(value[1:],[.025,.975])
                r=read('pooled_scores').query("period=='pooled' and arm=='Pt' and sample=='all' and model==@model and h==@h").iloc[0]
                np.testing.assert_allclose([value[0],lo,hi,scores['ic'][0]], [r.r2,r.r2_lo,r.r2_hi,r.ic],atol=1e-9)
                rows.append([h,model,b.n.sum(),value[0],lo,hi,scores['ic'][0]])
        display(pd.DataFrame(rows,columns='seconds model n R2 low high IC'.split()).round(5))
        figure(11)
    """,
        ),
        (
            "Check split counts and compare model classes",
            """
        show(read('splits').query('h in [5000,30000]'),'target h train6 validation train8 test purged8')
        z=read('scores').query("target=='K' and h in [5000,30000]")
        show(z,'h model sample n r2 ic rank_ic rmse slope')
        figure(3)
    """,
        ),
        (
            "Measure variation across disjoint test intervals",
            """
        q=read('rolling').query("model=='ridge' and h==5000")
        display(q.pivot(index='start_s',columns='target',values='r2').round(4))
    """,
        ),
    )
    make(
        "04_Cross_Exchange_Price_Discovery",
        "04   Incremental information and delivery time",
        "For each directed link, add the source to the target and the remaining market. A positive gain means lower mean squared error. Additional source delay models later receipt.",
        (
            "Separate message rates from best-quote changes",
            """
        q=read('feeds').query("channel!='trade'").copy()
        q['bbo_hz']=q.bbo_changes/36000
        show(q,'feed channel frames price_changes hz bbo_hz')
        figure(2)
    """,
        ),
        (
            "Recompute the twelve-test Holm adjustment",
            """
        from inference import holm
        d=read('families').query("family=='conditional' and level=='depth'")
        assert len(d)==12
        np.testing.assert_allclose(holm(d).p_holm,d.p_holm)
        show(d,'source target h n gain_pct gain_pct_lo gain_pct_hi p_sign p_holm')
        figure(1)
        figure(9)
    """,
        ),
        (
            "Hold rows constant within each freshness rule",
            """
        q=read('conditional_delay').query("source=='C' and h==5000")
        assert q.groupby(['target','rule']).n.nunique().eq(1).all()
        display(q.pivot(index='ms',columns=['target','rule'],values='gain_pct').round(3))
        figure(5)
    """,
        ),
    )
    make(
        "05_Predictive_Signal_Decay",
        "05   Predictive-signal half-life",
        "At a fixed five-second horizon, shift entry and exit together. How long until the mean signed move falls to half its value at zero delay?",
        (
            "Distinguish an observed crossing from an extrapolated fit",
            """
        from decay import half
        q=read('decay').query("series=='frozen' and category=='strong'")
        assert np.isnan(half(q.move.to_numpy(),q.ms.to_numpy()))
        print('Retention at two seconds',round(q.move.iloc[-1]/q.move.iloc[0],4))
        show(read('fits',True).query("rule=='p90'"),'period method n half_ms lo hi resolved')
        show(read('half_life').query("series=='frozen' and category=='strong'"),'method n half_ms lo hi resolved')
        figure(6)
    """,
        ),
        (
            "Recompute crossings on the longer common path",
            """
        for (v,strength),d in read('extended_decay').groupby(['series','subset']):
            est=half(d.bp.to_numpy(),d.ms.to_numpy())
            expected=read('extended_half').query("series==@v and subset==@strength").half_ms.iloc[0]
            np.testing.assert_allclose(est,expected,atol=.001,equal_nan=True)
        show(read('extended_half'),'series subset n half_ms lo hi resolved')
        show(read('regime_decay').query("series=='frozen'"),'group category n half_ms resolved')
    """,
        ),
    )
    make(
        "06_Execution_Optimization",
        "06   Execution and cost sensitivity",
        "A directional position pays to cross twice. A required order has a fixed side and a single execution mandate. These comparisons use different benchmarks.",
        (
            "Reconcile cash flows and fee boundaries",
            """
        q=read('directional').query("period=='whole' and size==.001 and ms==100 and complete")
        np.testing.assert_allclose(q.net_usd,q.gross_usd-q.turnover_usd*q.fee/1e4,atol=1e-7)
        np.testing.assert_allclose(q.break_even,1e4*q.gross_usd/q.turnover_usd)
        show(q,'rule fee trades gross_usd net_usd break_even drawdown_usd sharpe')
        figure(7)
    """,
        ),
        (
            "Compare matched shortfall and availability",
            """
        x=read('timing').query("period=='whole' and ms==100 and fee==5 and size in [.001,5]")
        show(x,'size plan attempts common unpriced mean_bp p95_bp')
        q=read('saving').query("period=='whole' and ms==100 and size==.001 and fee==5")
        show(q,'base alternative common saving_bp lo hi')
        figure(8)
    """,
        ),
    )
    make(
        "07_Adverse_Selection",
        "07   Passive risk at observed prints",
        "Do aggressive trades in the direction of the model lead to worse passive marks? No observation identifies a particular queue position or a hypothetical fill.",
        (
            "Recalculate signed group differences",
            """
        q=read('preprint').query("aggressor=='all' and split=='aligned_opposed'")
        np.testing.assert_allclose(q.gap,q.left_bp-q.right_bp,atol=1e-8)
        show(q,'period h model n gap lo hi preprint_auc')
        figure(13)
    """,
        ),
        (
            "Keep pre-print and at-print information separate",
            """
        cols='n gain_pct gain_pct_lo gain_pct_hi p_sign'
        print('Pre-print signed score')
        show(read('preprint_pair'),cols)
        print('Includes the price observed at the print')
        show(read('detector_adjusted'),'ms '+cols+' p_holm')
    """,
        ),
    )
