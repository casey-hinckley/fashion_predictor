"""Pattern-prevalence pipeline — polka-dot trend track.

A sibling of the baggy-denim geometry pipeline that shares its semantic layer
(FashionSigLIP embedding + zero-shot) and disk cache, but does NO geometry:
surface pattern is fully visible in any product photo, so detection is a pure
zero-shot classification over a closed pattern vocabulary
(``pattern_banks_v1.json``), softmaxed within one category.

Reuses, never modifies, ``vision.semantics`` / ``vision.cache`` /
``vision.routing``. Emits its own per-image rows to
``vision_data/patterns/rows/`` and its own trend/validation, so the two
studies are analyzed entirely separately. The only shared state is the
image-embedding cache — which is a pure win: any image the baggy pipeline
already embedded is classified here for free.
"""

__all__ = ["config", "detect", "schema", "pipeline", "analysis", "validate"]
