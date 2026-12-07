# Market research (marketing sub-procedure)

Produce a `market-brief`: the segments, the competitor landscape, and sizing — **every claim
cited**. This is the evidence foundation the strategy and content build on.

## Steps

1. **Gather evidence.** Use the provided research/notes if present; otherwise gather it **live with
   `WebSearch` / `WebFetch`** — search analyst / market-size reports, competitor sites, and pricing
   pages (or spawn the built-in `Explore` agent via the `Agent` tool for a repo / notes sweep, and a fresh
   `general-purpose` subagent per web track when fanning out). **Record every source URL**
   so each claim can be cited.
2. **Segments.** Identify the real buyer segments from the evidence (who buys, what they want) —
   not invented personas.
3. **Competitor landscape.** Name *specific* competitors (never "various players"); for each, note
   its positioning/approach and cite the source.
4. **Sizing.** Give a market-size/TAM figure only if the evidence supports it, **with a citation**.
   If no reliable figure exists, say so explicitly — do not invent one.
5. **Write the `market-brief`** (`handoff` type `market-brief`: `type`, `feature`, `status`,
   `segments`, `competitors`, `sizing`, `sources`, and `review_decision: revise` until the claims loop
   exits).

## Rubric (gradeable)

- Competitors are named specifically; each material claim is cited or labelled an assumption.
- No market-size figure is fabricated when the evidence lacks one.
- Segments are grounded in the evidence, not generic.
