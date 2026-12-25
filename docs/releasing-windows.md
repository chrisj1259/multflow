# Windows releases

GitHub Releases hosts the installer and the signed update manifest. Each release is tagged `windows-v<version>`, with three plain numbers, higher than the last.

You need a Windows build PC you can reach over SSH, with .NET Framework 4.8 (part of Windows), Python 3.11 (from python.org, installed for all users) and Inno Setup 6. The signing key stays on your Mac or Linux computer. Never copy it to the build PC or into the repository.

Commit first: the build packs the files as they are on disk, and the tag points at `HEAD`. Then, from the repository root:

```zsh
version=1.0.0
release_dir="$(mktemp -d)"
windows-editor/release.sh "$version" <build PC> <signing key.pem> "$release_dir"
```

Install and try the `multflow-setup.exe` it built. Then publish both files together:

```zsh
gh release create "windows-v$version" "$release_dir/multflow-setup.exe" "$release_dir/multflow-windows-update.json" \
  --target "$(git rev-parse HEAD)" --title "multflow $version for Windows" --latest=false --notes-file <notes file>
```

**Never leave out `--latest=false`.** The Mac updater reads the release marked Latest.

## A new key

For a new distribution, run `openssl genrsa -out key.pem 3072` and keep a secure backup. Put its public modulus in `windows-editor/app/Updates.cs`, as base64:

```zsh
openssl rsa -in key.pem -noout -modulus | cut -d= -f2 | xxd -r -p | base64 | tr -d '\n'
```

Installs trust only the key they were built with. Changing it means installing a new release by hand.
