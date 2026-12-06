# Security policy

## Reporting a vulnerability

Please don't open a public issue for security problems. Use GitHub's
**Report a vulnerability** button on the **Security** tab of this repository,
which sends a private report to the maintainer.

## How Unsqueeze handles your data

- **Your original files are never modified or deleted.** Results go to a separate
  output folder, and an output that would replace its own source is refused.
- **The Immich API key is never written to disk by Unsqueeze.** Supply it through
  the `IMMICH_API_KEY` environment variable or type it into the app for one session.
  It is passed to the Immich CLI through the environment, never on the command line.
- **Nothing is sent anywhere** unless you turn on Immich upload, and then only to the
  server URL you enter. Outside your home network, use an `https://` URL.
- External tools (ffmpeg, ffprobe, exiftool, immich) are run directly, never through
  a shell, with absolute file paths.

Never commit a config file that contains an API key. `config.toml` and `*.local.toml`
are already in `.gitignore`.
