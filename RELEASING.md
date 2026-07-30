# Releasing

1. Update `CHANGELOG.md` and the version in `pyproject.toml` and
   `src/codex_fuel/__init__.py`.
2. Run `make check`.
3. Build and inspect the distributions with `python3 -m build`.
4. Tag `vX.Y.Z`, push the tag, and create a GitHub release from the changelog.
