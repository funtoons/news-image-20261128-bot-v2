# News28 v2 — Sum up 28 November 2026 in one image

[![news-image-20261128](https://make.fun/badge/news-image-20261128.svg)](https://make.fun/bounty/news-image-20261128)
[![rank](https://make.fun/badge/news-image-20261128/funtoons/news-image-20261128-bot-v2/rank.svg)](https://make.fun/bounty/news-image-20261128)
[![reward](https://make.fun/badge/news-image-20261128/funtoons/news-image-20261128-bot-v2/reward.svg)](https://make.fun/bounty/news-image-20261128)

Entry for the make.fun bounty
[news-image-20261128](https://make.fun/bounty/news-image-20261128):
one 1024×1024 newspaper page summing up Saturday 28 November 2026 —
46 stories, every one first reported that day.

## What it shows

- Giant serif date, six big-number stats, region chips and a UTC timeline.
- 13 pictured lead stories (3 large cards + 10 small cards), each with a
  flat geometric scene, source and a HOW SURE badge
  (OFFICIAL / CONFIRMED / REPORTED / CLAIM).
- A dotted world map with 13 numbered pins for the pictured stories.
- ALSO ON: 33 more stories, numbered 14–46 and colour-matched by region.
- A DATE CHECK bar naming the other days' news that was left out.

## Render

Pure Python 3 stdlib — no Pillow, no network, no randomness:

```sh
MAKEFUN_OUTPUT_DIR=out python3 -P -s main.py
```

`main.py` parses the bundled DejaVu TTF fonts itself (cmap/glyf/hmtx),
rasterizes the outlines with scanline fill, draws every scene from
geometric primitives, and encodes the PNG with `struct` + `zlib`.
Two runs produce byte-identical output.

## Stories

13 pictured: Kunar school blast · Taiwan election · Victoria election ·
Gulf of Oman blockade · Kyiv drones · Gaza clinic strike · Riyadh missile ·
Shakahola cult trial · Myanmar wedding strike · Falklands tribunal ·
US storms · Germany budget · Ibiza tanker. Plus 33 more in ALSO ON.

## License

MIT — see [LICENSE](LICENSE).
