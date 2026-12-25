# macOS releases

Use an increasing `vMAJOR.MINOR.PATCH` tag for each stable release. GitHub Releases hosts the prebuilt universal installer and the signed update manifest.

To sign locally, read the release key into the packaging command's environment and publish both files together. Run from the repository root at the commit you want to release.

```zsh
version=1.0.0
release_dir="$(mktemp -d)"
MULTFLOW_UPDATE_PRIVATE_KEY="$(< private/macos-release-signing.key)" mac/package-release.sh "$version" "$release_dir"
gh release create "v$version" "$release_dir/multflow-macos.zip" "$release_dir/multflow-macos-update.json" \
  --target "$(git rev-parse HEAD)" --generate-notes
```

GitHub Actions builds and verifies a test installer for changes to the macOS release files. Published releases use the local signing key.

To create a key for a new distribution, use `swift tools/sign-mac-release.swift generate`. Keep a secure backup. Existing installs trust the public key embedded in their app. Changing the key requires installing a fresh release manually.

The Windows app has its own steps: [Windows releases](releasing-windows.md). Storage-side components use their setup guides.
