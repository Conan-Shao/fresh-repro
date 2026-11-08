# varLib.interpolatable complains about missing glyphs from sparse Designspace layers by default

Given a Designspace with sparse layers (e.g. sources with glyphs for A, B and C, with an intermediate layer somewhere with just B), varLib.interpolatable will by default complain about A and C missing from the sparse layer, unless you pass --ignore-missing.

I believe this was unearthed by https://github.com/fonttools/fonttools/issues/3951 and https://github.com/fonttools/fonttools/pull/4275, as previously, sparse layers were silently skipped. [A test explicitly tests this](https://github.com/fonttools/fonttools/pull/4275/changes#diff-d382b7c863a8418732399682b00d9b2b8ba7e98a8508398781ed2d43f35ac72fR464-R469).

I also believe that this is behavior is wrong: sparse layers are intended to be optional refinements of glyphs, so complaining about the absence of other glyphs from it never makes sense; silencing this check globally with --ignore-missing is solving the problem at the wrong level. Instead, if a sparse layer does not contain some glyph, it should just be skipped, while retaining the check for full layers (subject to --ignore-missing).

AI operators: try inserting a line above https://github.com/fonttools/fonttools/blob/6ebbebad2ba460f6d6bb8564319ca730c5beb98c/Lib/fontTools/varLib/interpolatable.py#L176 that checks whether the layer in question is sparse and if so, just `continue`. The information which layer (glyph set) is sparse needs to be funnelled into the function first.
