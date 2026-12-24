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

## What the TopstepX (ProjectX) API offers

Read on 2026-12-24 in the [official documentation](https://gateway.docs.projectx.com/).

| Question | What the documentation says | Page |
|---|---|---|
| Is there live market data? | Yes, a "market hub" that sends quotes with the best bid and ask, trades with price, size, time and Buy or Sell, and the order book | [Real time](https://gateway.docs.projectx.com/docs/realtime/) |
| Does Buy or Sell mean the aggressor? | Not explained. The field is only called "TradeLog type" | same |
| How many programs at once? | One. "If another API-key session for the same user connects to Market Hub, your connection receives GatewayMarketDataReplaced and stops receiving market data". The trading platform itself may stay open | same |
| Is there tick history? | No. Bars only, from one second up, at most 20,000 in one request. How far back they go is not said | [Retrieve bars](https://gateway.docs.projectx.com/docs/api-reference/market-data/retrieve-bars) |
| How does a program log in? | "Logging in with an API key is the only supported way to obtain a token." The token works for 24 hours | [Authenticate](https://gateway.docs.projectx.com/docs/getting-started/authenticate/authenticate-api-key) |
| How often may it ask? | 50 requests for bars in 30 seconds, 200 of all others in 60 seconds | [Rate limits](https://gateway.docs.projectx.com/docs/getting-started/rate-limits) |
| Can the stop rest at Topstep? | Yes, stop and target can be sent with the order, but only when the account is set to "Auto OCO Brackets". Otherwise the order is refused | [Place an order](https://gateway.docs.projectx.com/docs/api-reference/order/order-place) |
| What prevents a double order? | An order can carry a `customTag`, which "Must be unique across the account" | same |
| Can a program compare its books? | Yes: [open orders](https://gateway.docs.projectx.com/docs/api-reference/order/order-search-open), [open positions](https://gateway.docs.projectx.com/docs/api-reference/positions/search-open-positions) and [trades](https://gateway.docs.projectx.com/docs/api-reference/trade/trade-search) | |

## What this means here

- Any connected version has to run on the owner's own computer, never in the cloud, and only for the Combine, Practice and Express Funded accounts.
- Signals that lead to TopstepX orders must come from TopstepX's own data. A feed from another platform can be used to watch and to log, not to trade.
- The bot is flat by 15:55 New York time, 13 minutes before Topstep starts closing positions.
- The API cannot fill the tick history that the backtest needs. It can only collect from now on.
