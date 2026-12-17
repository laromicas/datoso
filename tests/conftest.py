"""Shared test setup."""
import os

# Typer forces a color terminal on GitHub Actions, which splits option names in help output with ANSI codes.
os.environ['_TYPER_FORCE_DISABLE_TERMINAL'] = '1'
