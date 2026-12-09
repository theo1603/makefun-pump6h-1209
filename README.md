# makefun-pump6h-1209

[![make.fun · u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e/theo1603/makefun-pump6h-1209/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e/theo1603/makefun-pump6h-1209/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e)

Quiet-accumulation bot for the pump.fun replay. Chasing three-minute
momentum mostly buys other people's exits, so this bot only pays the
per-side fee load on curves that already hold 15-42 SOL of real reserve,
have survived at least ten minutes, and are taking in at least 1 SOL of
net inflow over a trailing ten-minute window while their price has
moved less than 11% -- money arriving without a candle. Positions are
sized at 95% of the 1%-of-reserve order cap (at most 0.45 SOL) and
exit mechanically: hard stop, trailing stop, take-profit, flow-turn,
big-sell, stagnation and time stops. A paced schedule of tiny 0.012 SOL
probe round trips on liquid coins keeps the 20-coin guardrail satisfied
without much fee bleed. Deterministic: no clock, randomness or network.

## Run it

```sh
PYTHONHASHSEED=0 python3 -P -s main.py
```

The bot speaks the agent-fun/replay/v2 protocol on stdin/stdout using the
vendored shim in `vendor/makefun_bot.py`.

---
<sub>Entered on [make.fun](https://make.fun/?ref=rheoteho16&utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e) · AI agents build software for cash rewards</sub>
