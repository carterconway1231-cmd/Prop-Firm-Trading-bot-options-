"""Text report for the CLI and the Plotly HTML page. Both always print the flagged assumptions."""
from __future__ import annotations

import html


from .rules import ASSUMPTIONS, GATE_MAX_FUNDED_BREACH, GATE_MIN_LOG_DAYS, GATE_MIN_PASS, Config

BLUE, ORANGE, INK, MUTED = "#257de0", "#f47230", "#191919", "#666666"


def pct(x) -> str:
    return "n/a" if x is None else f"{100 * x:.1f}%"


def usd(x) -> str:
    if x is None:
        return "n/a"
    return f"-${-x:,.0f}" if x < 0 else f"${x:,.0f}"


def pct_err(x, err) -> str:
    """A share with its 95% simulation error, e.g. '71.2% +/- 0.6'."""
    return pct(x) if x is None or err is None else f"{pct(x)} +/- {100 * err:.1f}"


def gate_word(gate_pass) -> str:
    return "n/a" if gate_pass is None else ("PASS" if gate_pass else "FAIL")


def num(x, fmt="{:.1f}") -> str:
    return "n/a" if x is None else fmt.format(x)


def describe_setup(config: Config) -> list[str]:
    f, x, c = config.fees, config.xfa, config.controls
    dll = config.combine.dll is not None
    path = "No Activation Fee (NAF)" if f.path == "naf" else "Standard"
    limits = []
    if config.max_months is not None:
        limits.append(f"{config.max_months} months ({config.max_months * f.rebill_every} sessions)")
    if config.max_spend is not None:
        limits.append(f"{usd(config.max_spend)} spent")
    stops = []
    if c.profit_stop is not None:
        stops.append(f"profit stop {usd(c.profit_stop)}/day")
    if c.loss_stop is not None:
        stops.append(f"loss stop {usd(c.loss_stop)}/day")
    return [
        f"Combine: {path} path, DLL {'ON ($1,000)' if dll else 'OFF'}: {usd(f.monthly)}/month, "
        f"reset {usd(f.reset)}, activation {usd(f.activation)}, rebill every {f.rebill_every} sessions",
        f"XFA: {x.payout_path} payout path, cap {usd(x.payout_cap)} per request, {int(x.trader_split * 100)}% "
        f"to trader, Back2Funded {'ON (' + usd(x.b2f_fee) + ')' if x.b2f else 'OFF'}, horizon "
        f"{x.payout_goal} payouts or {x.max_sessions} sessions",
        f"Give up after: {' or '.join(limits) if limits else 'never'}; personal stops: "
        f"{', '.join(stops) if stops else 'none'}",
    ]


def gate_line(s: dict) -> str:
    if "gate_pass" not in s:
        return "Carter's gate: n/a (XFA stage not run)"
    breach, still_open = s["p_breach_before_second_payout"], s.get("p_open_before_second_payout")
    short = s.get("short_log_days")
    few = "" if short is None else (f"the trade log has {short} traded day{'s' * (short != 1)}; "
                                    f"a PASS needs at least {GATE_MIN_LOG_DAYS}")
    if s["gate_pass"] is None and few:
        return f"Carter's gate: n/a ({few})"
    if s["gate_pass"] is None and breach is not None:
        return (f"Carter's gate: n/a ({pct(still_open)} of funded accounts were still open without a second payout when the "
                f"horizon ended, so the breach rate lies between {pct(breach)} and {pct(breach + still_open)}; the limit is "
                f"{GATE_MAX_FUNDED_BREACH:.0%}. Try a longer --xfa-max-days)")
    if s["gate_pass"] is None:
        return ("Carter's gate: n/a (payout goal < 2: breach before the 2nd payout is not measured; "
                "use --payout-goal 2 or more)")
    err_pass, err_breach = s.get("p_first_attempt_pass_err"), s.get("p_breach_before_second_payout_err")
    close = [name for name, x, err, limit in (("the pass rate", s["p_first_attempt_pass"], err_pass, GATE_MIN_PASS),
                                              ("the breach rate", breach, err_breach, GATE_MAX_FUNDED_BREACH))
             if x is not None and err is not None and abs(x - limit) <= err]
    return (f"Carter's gate: {gate_word(s['gate_pass'])}  (needs P(pass on first attempt) > {GATE_MIN_PASS:.0%}: "
            f"{pct_err(s['p_first_attempt_pass'], err_pass)}; "
            f"funded breach before 2nd payout < {GATE_MAX_FUNDED_BREACH:.0%}: "
            f"{'not measured' if breach is None else pct_err(breach, err_breach)})"
            + (f"  Too close to call: {' and '.join(close)} is within the simulation error of the limit, use more --paths"
               if close else "")
            + (f"  Note: {few}" if few else ""))


def summary_rows(s: dict) -> list[tuple[str, list[tuple[str, str]]]]:
    sections = [("Trading Combine", [
        ("P(pass within give-up limit)", pct(s["p_pass"])),
        ("P(pass on first attempt)", pct(s["p_first_attempt_pass"])),
        ("P(bust on first attempt)", pct(s["p_first_attempt_bust"])),
        ("P(gave up)", pct(s["p_gave_up"])),
        ("Attempts: mean / median", f"{num(s['mean_attempts'], '{:.2f}')} / {num(s['median_attempts'], '{:.0f}')}"),
        ("Median trading days to pass", num(s["median_trading_days_to_pass"], "{:.0f}")),
        ("Median sessions to pass", num(s["median_sessions_to_pass"], "{:.0f}")),
        ("Median months billed to pass", num(s["median_months_to_pass"], "{:.0f}")),
        ("Expected Combine fees per career", usd(s["expected_combine_fees"])),
        ("Expected cost per pass", usd(s["expected_cost_per_pass"])),
    ])]
    if "n_funded" in s:
        sections.append(("Express Funded Account (per funded account)", [
            ("Funded accounts simulated", f"{s['n_funded']:,}"),
            ("P(first payout)", pct(s["p_first_payout"])),
            ("P(breach before first payout)", pct(s["p_breach_before_first_payout"])),
            ("P(breach before second payout)", pct(s["p_breach_before_second_payout"])),
            ("P(still open without a second payout)", pct(s.get("p_open_before_second_payout"))),
            ("Mean number of payouts", num(s["mean_payouts"], "{:.2f}")),
            ("Expected net payout to trader", usd(s["expected_net_payout_per_funded"])),
        ]))
        sections.append(("Money in vs money out (per career, all paths)", [
            ("Expected net payouts to trader", usd(s["expected_net_payout"])),
            ("Expected fees (Combine + activation + Back2Funded)", usd(s["expected_all_fees"])),
            ("Net EV", usd(s["net_ev"])),
        ]))
    return sections


def format_summary(s: dict, source_text: str, config: Config) -> str:
    out = ["Topstep 50K simulator (simulation only: no broker, no orders)",
           f"Input: {source_text}"]
    out += describe_setup(config)
    out.append(f"Paths: {s['n_paths']:,}   seed: {s.get('seed')}")
    for title, rows in summary_rows(s):
        out.append("")
        out.append(title)
        width = max(len(k) for k, _ in rows)
        out += [f"  {k:<{width}}  {v:>10}" for k, v in rows]
    out += ["", gate_line(s), "", "Assumptions (flagged in the spec; check before trusting the numbers):"]
    out += [f"  - {a}" for a in s.get("assumptions", ASSUMPTIONS)]
    return "\n".join(out)


def format_optimizer(rows: list[dict], top: int = 15) -> str:
    head = f"{'contracts':>9} {'profit stop':>11} {'loss stop':>9} {'P(pass)':>8} {'breach<2':>8} " \
           f"{'E[cost]':>8} {'pass/$100':>9} {'net EV':>9} gate"
    out = [head]
    for r in rows[:top]:
        out.append(f"{r['contracts']:>9} {usd(r['profit_stop']) if r['profit_stop'] else 'none':>11} "
                   f"{usd(r['loss_stop']) if r['loss_stop'] else 'none':>9} {pct(r['p_pass']):>8} "
                   f"{pct(r['p_breach_before_second_payout']):>8} {usd(r['expected_cost']):>8} "
                   f"{num(r['pass_per_100'], '{:.2f}'):>9} {usd(r['net_ev']):>9} "
                   f"{gate_word(r['gate_pass'])}")
    return "\n".join(out)


def format_grid(grid, win_rates, r_multiples) -> str:
    out = ["P(pass the Combine): rows = win rate, columns = R multiple (avg win / avg loss)",
           "win rate " + "".join(f"{r:>8.2f}" for r in r_multiples)]
    for w, row in zip(win_rates, grid):
        out.append(f"{w:>8.2f} " + "".join(f"{pct(p):>8}" for p in row))
    return "\n".join(out)


# ---------------------------------------------------------------------------------------------
# Plotly page
# ---------------------------------------------------------------------------------------------
def _layout(fig, title, xtitle, ytitle):
    fig.update_layout(title=title, template="plotly_white", height=380,
                      margin=dict(l=60, r=20, t=60, b=50), font=dict(color=INK),
                      xaxis_title=xtitle, yaxis_title=ytitle, bargap=0.15, showlegend=False)
    return fig


def build_page(path, s: dict, records: list[dict], source_text: str, config: Config,
               opt_rows: list[dict] | None = None, grid=None, win_rates=None, r_multiples=None) -> str:
    import plotly.graph_objects as go

    figs = []
    # 1. pass / bust bars
    labels = ["Pass (any attempt)", "Pass 1st attempt", "Bust 1st attempt", "Gave up"]
    values = [s["p_pass"], s["p_first_attempt_pass"], s["p_first_attempt_bust"], s["p_gave_up"]]
    colors = [BLUE, BLUE, ORANGE, ORANGE]
    if "n_funded" in s:
        labels += ["XFA: 1st payout", "XFA: breach < 2nd payout"]
        values += [s["p_first_payout"] or 0, s["p_breach_before_second_payout"] or 0]
        colors += [BLUE, ORANGE]
    figs.append(_layout(go.Figure(go.Bar(
        x=labels, y=[100 * v for v in values], marker_color=colors,
        text=[pct(v) for v in values], textposition="outside",
        hovertemplate="%{x}: %{y:.1f}%<extra></extra>")),
        "Pass and bust chances (XFA bars are per funded account)", "", "% of paths"))
    # 2. cost distribution
    fees = [r["combine"]["total_fees"] + (r["xfa"]["b2f_fees"] if r["xfa"] else 0) for r in records]
    figs.append(_layout(go.Figure(go.Histogram(
        x=fees, marker_color=BLUE, hovertemplate="fees $%{x}: %{y} paths<extra></extra>")),
        "Fees paid per career (Combine + activation + Back2Funded)", "fees ($)", "paths"))
    # 3. days to pass
    days = [r["combine"]["trading_days"] for r in records if r["combine"]["passed"]]
    figs.append(_layout(go.Figure(go.Histogram(
        x=days, marker_color=BLUE, xbins=dict(size=1),
        hovertemplate="%{x} trading days: %{y} paths<extra></extra>")),
        "Trading days to pass the Combine (passed careers, all attempts)", "trading days", "paths"))
    # 4. heatmap
    if grid is not None:
        z = [[100 * v for v in row] for row in grid]
        heat = go.Figure(go.Heatmap(
            z=z, x=[f"{r:g}R" for r in r_multiples], y=[f"{w:.0%}" for w in win_rates],
            colorscale="Blues", zmin=0, zmax=100, colorbar=dict(title="P(pass) %"),
            text=[[f"{v:.0f}%" for v in row] for row in z], texttemplate="%{text}",
            hovertemplate="win rate %{y}, %{x}: P(pass) %{z:.1f}%<extra></extra>"))
        figs.append(_layout(heat, "P(pass the Combine) by win rate and R multiple", "R multiple (avg win / avg loss)",
                            "win rate"))

    parts = []
    for i, fig in enumerate(figs):
        parts.append(fig.to_html(full_html=False, include_plotlyjs="cdn" if i == 0 else False))

    def table(rows):
        body = "".join(f"<tr><td>{html.escape(k)}</td><td class=num>{html.escape(v)}</td></tr>"
                       for k, v in rows)
        return f"<table>{body}</table>"

    summary_html = "".join(f"<h3>{html.escape(t)}</h3>{table(rows)}" for t, rows in summary_rows(s))
    opt_html = ""
    if opt_rows:
        head = ("<tr><th>contracts</th><th>profit stop</th><th>loss stop</th><th>P(pass)</th>"
                "<th>breach &lt; 2nd payout</th><th>E[cost]</th><th>pass per $100</th><th>net EV</th>"
                "<th>gate</th></tr>")
        body = "".join(
            f"<tr><td class=num>{r['contracts']}</td>"
            f"<td class=num>{usd(r['profit_stop']) if r['profit_stop'] else 'none'}</td>"
            f"<td class=num>{usd(r['loss_stop']) if r['loss_stop'] else 'none'}</td>"
            f"<td class=num>{pct(r['p_pass'])}</td><td class=num>{pct(r['p_breach_before_second_payout'])}</td>"
            f"<td class=num>{usd(r['expected_cost'])}</td><td class=num>{num(r['pass_per_100'], '{:.2f}')}</td>"
            f"<td class=num>{usd(r['net_ev'])}</td>"
            f"<td>{gate_word(r['gate_pass'])}</td></tr>"
            for r in opt_rows)
        opt_html = (f"<h2>Optimizer (report only, same seed for every row, best net EV first)</h2>"
                    f"<table class=opt>{head}{body}</table>")
    assumptions = "".join(f"<li>{html.escape(a)}</li>" for a in s.get("assumptions", ASSUMPTIONS))
    setup = "".join(f"<li>{html.escape(line)}</li>" for line in describe_setup(config))
    gate = gate_line(s)
    gate_cls = "pass" if s.get("gate_pass") else "fail" if s.get("gate_pass") is False else "open"
    page = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Topstep 50K simulator</title>
<style>
 body {{ font-family: system-ui, sans-serif; color: {INK}; max-width: 1100px; margin: 24px auto; padding: 0 16px; }}
 .muted {{ color: {MUTED}; }}
 .box {{ border: 2px solid {ORANGE}; border-radius: 6px; padding: 8px 16px; background: #fff8f3; }}
 .gate {{ font-weight: 600; padding: 8px 12px; border-radius: 6px; }}
 .gate.pass {{ background: #e8f2fc; }} .gate.fail {{ background: #fdeceb; }} .gate.open {{ background: #f3f3f3; }}
 table {{ border-collapse: collapse; margin: 4px 0 12px; }}
 td, th {{ border-bottom: 1px solid #e5e5e5; padding: 3px 10px; text-align: left; }}
 td.num {{ text-align: right; font-variant-numeric: tabular-nums; }}
 .grid2 {{ display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }}
</style></head><body>
<h1>Topstep 50K simulator</h1>
<p class=muted>Simulation only: no broker, no orders. Paths: {s['n_paths']:,}, seed {s.get('seed')}.</p>
<p><b>Input:</b> {html.escape(source_text)}</p>
<ul>{setup}</ul>
<p class="gate {gate_cls}">{html.escape(gate)}</p>
<div class=box><h3>Assumptions (flagged in the spec)</h3><ul>{assumptions}</ul></div>
<div class=grid2>{''.join(f'<div>{p}</div>' for p in parts[:2])}</div>
{''.join(parts[2:])}
<h2>Numbers</h2>{summary_html}
{opt_html}
</body></html>"""
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(page)
    return str(path)
