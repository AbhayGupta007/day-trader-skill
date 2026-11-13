# 5. Chart patterns

Chart patterns are shapes made by swing highs and lows over many bars. Our code finds them
objectively: a **swing high** is a bar whose high is the highest of the 5 bars on each side, and it
only counts once those 5 later bars exist (so the detector never peeks into the future).

Measured on 5 coins of 4h Binance history: every breakout the detector found, its own stop and
measured-move target, and what came first within 60 bars (10 days). Before fees.

| pattern | breakouts | target first | stop first | neither | average R |
| --- | --- | --- | --- | --- | --- |
| double top bottom | 534 | 60% | 31% | 8% | +0.04 |
| head and shoulders | 438 | 44% | 40% | 16% | +0.03 |
| triangle | 1,292 | 27% | 52% | 21% | -0.05 |
| flag | 28 | 50% | 32% | 18% | +0.79 |

**How to read this:** the targets here are often 2-3R away, so a pattern can win fewer than half
its trades and still average positive R. Fees, slippage and tax then take roughly 0.1-0.3R a trade.

In the example charts: dark triangles mark the swing points the detector used, the dotted line is
the breakout bar, red dashes the stop, green dashes the target. The title says what happened next.

## Double Top Bottom

- **What it looks like:** Double bottom: price falls to a low, bounces to a peak (the neckline), falls back to about the same low, then closes above the neckline. Double top is the mirror.
- **The story behind it:** The second test failed to make a new extreme, so the side pushing price ran out of force.
- **How it is traded:** Entry on the close beyond the neckline; stop beyond the two tests; target = the pattern's height projected from the neckline (the measured move).

![double_top_bottom](img/pattern_double_top_bottom.png)

## Head And Shoulders

- **What it looks like:** Three highs: a left shoulder, a higher head, a lower right shoulder at about the left shoulder's height. The lows between them form the neckline. Inverse head and shoulders is the mirror, at lows.
- **The story behind it:** The trend made one last higher high (head), then failed to (right shoulder): buyers are tiring.
- **How it is traded:** Entry on the close through the neckline; stop above the right shoulder; target = head-to-neckline height projected from the neckline.

![head_and_shoulders](img/pattern_head_and_shoulders.png)

## Triangle

- **What it looks like:** Highs falling and/or lows rising until the range narrows (symmetrical, ascending or descending).
- **The story behind it:** Buyers and sellers agree on an ever narrower range; the break shows who gave up.
- **How it is traded:** Entry on the first close outside; stop at the opposite side of the triangle; target = the triangle's height at its widest.

![triangle](img/pattern_triangle.png)

## Flag

- **What it looks like:** A sharp move (the pole), then a short, tight pause against it (the flag), then a break in the direction of the pole.
- **The story behind it:** The pause is profit-taking, not reversal; once it ends, the trend resumes.
- **How it is traded:** Entry on the close beyond the flag; stop at the other side of the flag; target = the pole's length.

![flag](img/pattern_flag.png)
