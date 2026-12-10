"""S3-21 memory evaluation harness.

The package is deliberately outside ``src/``: it measures the Core, it is not
part of it. Nothing under ``eval`` is imported by production code.
"""

__all__ = ["__version__"]

__version__ = "0.1.0"
