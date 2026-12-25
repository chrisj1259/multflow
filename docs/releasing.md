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

For CI publishing, configure the same key as the repository Actions secret `MULTFLOW_UPDATE_PRIVATE_KEY` before pushing a release tag. Without that secret, Actions builds and verifies a test artifact, and the locally signed files are used for publishing.

To create a key for a new distribution, use `swift tools/sign-mac-release.swift generate`. Keep a secure backup. Existing installs trust the public key embedded in their app. Changing the key requires installing a fresh release manually.

Windows and storage-side components use their own setup guides.
