# Contributing to Melli

Thanks for helping! Issues and pull requests are welcome in German or English.

## Getting started

```bash
git clone https://github.com/strhwste/melli && cd melli
cp .env.example .env        # put long random values into it
docker compose -p melli --env-file .env up -d --build
```

Run the tests (the same ones GitHub runs on every push):

```bash
pip install pytest -r requirements.txt
python -m pytest tests -q
```

The web console (`melli/static/ui/`) is Preact with htm and needs no build step; reload the page after a change.

## Ground rules

- **The console is in German and for people who are not technicians.** Short sentences, explain instead of using jargon, settings belong in the app rather than in files.
- **Be honest about what was tested.** Say in the pull request whether a change was tried against real machines or only has automated tests.
- **No secrets and no addresses from your own network** in commits, issues or screenshots. Passwords live only in `.env`.
- **Hook changes** (`litellm/custom_callbacks.py`) only take effect after restarting the LiteLLM container.
- Keep pull requests small and focused; describe what changes and why.

## Releases

Add your change under `## [Unreleased]` in [CHANGELOG.md](CHANGELOG.md). For a release, rename that section to the new version, then tag it (`git tag v0.2.0 && git push origin v0.2.0`); the release workflow builds the agent for every system and publishes the release.

By contributing you agree that your contribution is licensed under the [AGPL-3.0](LICENSE).
