"""Declarative plugin metadata. No plugin code is loaded by this package."""
from .manifest import ManifestError, PluginManifest, load_manifest

__all__ = ["ManifestError", "PluginManifest", "load_manifest"]
