"""Garment-attribute CV pipeline (Depop flat-lay branch + retailer on-model branch).

Every stage is a plain function, independently runnable, and caches its output
to disk keyed by image hash — see vision/README.md for the stage map.
"""

__all__ = ["config", "cache", "reasons", "maskops", "geometry_common"]
