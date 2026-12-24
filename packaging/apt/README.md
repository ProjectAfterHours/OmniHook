# OmniHook's apt repository

After someone installs OmniHook once from a release's `.deb`, new versions
arrive in Ubuntu's **Software Updater**, signed with ProjectAfterHours' key.

- `omnihook.sources` → `/etc/apt/sources.list.d/`: where apt looks
  (`https://projectafterhours.github.io/OmniHook/apt/`).
- `omnihook-archive-keyring.gpg` → `/usr/share/keyrings/`: the public key apt
  checks signatures against. The package includes both only once this file
  exists.
- `../omnihook-rollback` (in the package as `/usr/lib/omnihook/omnihook-rollback`):
  Settings › About › "Go back to X" runs it through `pkexec`. It installs the
  previous version, then writes `/etc/apt/preferences.d/omnihook-skip` so apt
  doesn't offer the version you left (earlier skips are kept); installing
  any OmniHook removes it.

## Fix releases

A fix for a release gets a fourth number: `2.0.12.1`, `2.0.12.2`. apt,
GitHub and OmniHook all order it 2.0.12 < 2.0.12.1 < 2.0.13, so Software
Updater offers it to everyone on 2.0.12, and to anyone who went back from
2.0.12 (only 2.0.12 itself is skipped). OmniHook and the release title call it
"a fix for 2.0.12". Don't use letters (`2.0.12-fix1`, `2.0.12~fix1`): apt
orders some of those *below* 2.0.12.
- `../apt-repo.sh` builds and signs the repository; the release workflow's
  `apt` job runs it on every release and publishes it with GitHub Pages.

## Setting up the key (once)

1. Make the key (choose no passphrase: the release build signs unattended;
   the secret is protected by GitHub instead):

       gpg --batch --passphrase '' --quick-gen-key "ProjectAfterHours OmniHook packages" ed25519 sign never

2. Commit the public half here:

       gpg --export "ProjectAfterHours OmniHook packages" > packaging/apt/omnihook-archive-keyring.gpg

3. Give the private half to GitHub as the `APT_SIGNING_KEY` secret (it never
   appears on screen or on disk):

       gpg --armor --export-secret-keys "ProjectAfterHours OmniHook packages" | gh secret set APT_SIGNING_KEY -R ProjectAfterHours/OmniHook

4. Keep an offline backup of the private key (for example in a password
   manager). Losing it means everyone has to trust a new key.

5. On GitHub: Settings › Pages › Build and deployment › Source: **GitHub Actions**.

The next tagged release then publishes the repository. Until the secret is
set, the `apt` job only leaves a note and the release is unaffected.
