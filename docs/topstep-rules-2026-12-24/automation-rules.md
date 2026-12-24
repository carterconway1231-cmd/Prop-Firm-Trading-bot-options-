# Topstep rules that decide what a bot may do

Read on 2026-12-24. Short quotes only; the linked pages are the source and can change. Open them again before building anything connected.

| Question | What the page says | Page |
|---|---|---|
| Are bots allowed? | "Custom automated strategies and bots are allowed via the TopstepX / ProjectX API", except high-frequency trading | [API access](https://help.topstep.com/en/articles/11187768-topstepx-api-access) |
| From where? | "All trading activity must originate from your personal device. The use of VPS, VPNs, and remote servers is prohibited" | same |
| What may a server do? | Store data, backtest, log, show a read-only dashboard. Not: place, change or cancel orders, relay them, or hold "any automated trigger that can reach the order endpoints" | same |
| Cost and access | $29 a month, half with the Topstep code. An active Topstep account is needed. One key "grants full trading access to every eligible account" | same |
| Is there a test environment? | No. "Use a Practice account instead" | same |
| Live Funded Account? | "The API Gateway is built for the simulated environment and isn't available on Live, so automated strategies are not possible at this time" | [Live Funded parameters](https://help.topstep.com/en/articles/10657969-live-funded-account-parameters) |
| When must it be flat? | "All positions must be closed before 3:10 PM CT every weekday"; Topstep starts closing positions at 3:08 PM. Earlier copies said "by 3:10 PM CT" | [When and what to trade](https://help.topstep.com/en/articles/8284206-when-and-what-products-can-i-trade) |
| Which data may orders be based on? | Prohibited: "Using an external or slow data feed to trade" | [Prohibited conduct](https://help.topstep.com/en/articles/10296582-prohibited-conduct) |

What this means here:

- Any connected version has to run on the owner's own computer, never in the cloud, and only for the Combine, Practice and Express Funded accounts.
- Signals that lead to TopstepX orders must come from TopstepX's own data. A feed from another platform can be used to watch and to log, not to trade.
- The bot is flat by 15:55 New York time, 13 minutes before Topstep starts closing positions.
