# Real-time data for NQ and MNQ

Checked on December 31, 2026 through web search. The providers' own pages could not be opened from the
build environment, so **confirm prices on the linked pages before you pay.**

## Recommendation

**Databento Standard, $199 a month.** It is the only option here that is data and nothing else: its
key cannot trade. It needs no other program running, delivers every trade with exchange timestamps
(Model C depends on that), and includes about a year of past trades, which is what the backtest
needs.

A cheaper way to run after that is **NinjaTrader's Level 1 data, about $4 a month**, through the
included bridge indicator. NinjaTrader has to stay open every morning. One month of Databento to
download the history and compare the two, then NinjaTrader, is a sensible low-cost path.

## Options compared

| Option | Monthly cost | Fits? |
|---|---|---|
| [Databento Standard](https://databento.com/pricing) | $199 ([new price since June 2026](https://databento.com/blog/updates-to-subscription-pricing)); CME licence for personal use on up to 2 devices [included](https://databento.com/blog/introducing-new-cme-pricing-plans) | Yes. Built in |
| [NinjaTrader 8](https://ninjatrader.com/futures/blogs/how-much-does-ninjatrader-cost/) | [About $4 for CME Level 1, non-professional](https://support.ninjatrader.com/s/article/How-do-I-register-for-data-feeds-for-my-account?language=en_US); [other fees can apply](https://ninjatrader.com/Admin-Fees) | Yes, with the platform open. Built in |
| [Tradovate API](https://support.tradovate.com/s/article/Tradovate-API-Access) | $25, a $1,000 balance, and [a separate CME licence reported at $290 or more](https://community.tradovate.com/t/is-cme-sub-vendor-requirement-for-api-access-is-290-per-month/6215) for live prices | No. Expensive, and the key can trade |
| [TopstepX API](https://help.topstep.com/en/articles/11187768-topstepx-api-access) | $29 | No. The key can trade |
| [Interactive Brokers](https://www.interactivebrokers.com/en/pricing/market-data-pricing.php) | A few dollars, funded account and gateway program | Not used. Trade-by-trade futures data was not confirmed |
| TradingView | Your existing plan | No. See below |

**Your TradingView subscription is not a data feed.** It offers no price API. Alerts can call a
[webhook](https://www.tradingview.com/support/solutions/43000529348), but only when an alert fires,
and [scripts that alert more than 15 times in 3 minutes are stopped](https://www.tradingview.com/support/solutions/43000690939-alert-was-triggered-too-often-and-stopped/).
Keep using it for your own charts and to check this app against. Its 1-minute exports can be used for
a rough backtest.

## Professional or not

CME's cheap prices are for non-professionals. It is [narrowing that definition on March 1, 2027](https://www.financemagnates.com/forex/regulation/funded-futures-traders-could-face-professional-data-fees-under-cme-group-rule/)
to people who trade only their own money and share no profits. Trading funded or prop-firm accounts
may make you a professional, which costs [well over $100 a month per exchange](https://stockmarketstack.com/guides/what-futures-market-data-costs).
Ask the provider before you subscribe if that is you.

## Contracts

NQ is $20 per index point and MNQ $2. Both move in steps of 0.25, worth $5.00 and $0.50.
[NQ](https://www.cmegroup.com/markets/equities/nasdaq/e-mini-nasdaq-100),
[MNQ](https://www.cmegroup.com/markets/equities/nasdaq/micro-e-mini-nasdaq-100).

## Limits of the NinjaTrader bridge

NinjaTrader passes on trade times from its own data feed. If those are stamped on arrival, the app
sees a feed that stops but cannot measure one that runs a few seconds late. Compare the price with
TradingView on the first mornings.
