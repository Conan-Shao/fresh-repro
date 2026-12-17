# [subset] Composite bitmap glyphs in EBDT/CBDT keep their old component glyph IDs

When subsetting a font whose `EBDT` or `CBDT` has composite glyphs (image formats 8 and 9), the components keep the glyph IDs of the original font. In the subset font they point to the wrong glyphs, or past the end of the glyph order. `CBDT`/`CBLC` are not in the default `--drop-tables`, so this happens with default options; for `EBDT`/`EBLC` it needs `--drop-tables-=EBDT,EBLC`.

Example: a font with glyphs `.notdef a b c … l` (gids 0–12), where `f` (gid 6) is a format 8 composite of `a`, `c` and `l` (gids 1, 3, 12). The font is built with FontBuilder; I can share the script.

| Glyphs kept | New glyph order | Components of `f` after subsetting (gid → name) |
|---|---|---|
| 0, 3, 6, 9, 12 | `.notdef c f i l` | 1 → `c`, 3 → `i`, 12 → out of range |
| 0, 1, 3, 6, 12 (all components kept) | `.notdef a c f l` | 1 → `a`, 3 → `f` (itself), 12 → out of range |

Expected in the second case: 1 → `a`, 2 → `c`, 4 → `l`. `pyftsubset` with and without `--no-lazy` gives the same results for `CBDT`.

**Cause.** Two things:

1. `ComponentBitmapGlyph` is decompiled lazily. `decompile()` turns `glyphCode` into a name with `ttFont.getGlyphName()` (`E_B_D_T_.py`, around lines 809 and 833), but by the time a glyph is first decompiled, which is during `save()`, the subsetter has already set the new glyph order. The old IDs are therefore named after the new order, and `compile()` turns those names back into the same numbers.
2. `EBDT` has no `closure_glyphs`, so components of kept glyphs are not added to the subset (`EBDT.subset_glyphs` only filters `strikeData` by `s.glyphs`).

If the bitmap glyphs are decompiled before subsetting, (1) goes away: with all components kept the result is correct. Without (2), components that weren't kept make `save()` fail with `KeyError: 'a'`.

**Why an issue rather than a PR.** A fix needs both parts, and the first one depends on how you want lazy loading of bitmap glyphs to interact with glyph order changes: decompiling composite glyphs (or just their component names) before the glyph order changes in the subsetter, or resolving names at load time in `EBDT.decompile`. I'm happy to prepare a PR once the direction is clear.

Found while porting fontTools to Rust; reproduced on `main` (a20b16ea3).
