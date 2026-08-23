"""Garment-attribute CV measurement: FashionSigLIP semantics-only pipeline.

Every stage is a plain function, independently runnable, and caches its
output to disk keyed by image hash. See vision/README.md for the live path
and the vocabulary; the retired geometry branch is in
_archive/vision_geometry/.
"""

__all__ = ["cache", "config", "pipeline", "reasons", "schema", "semantics"]
