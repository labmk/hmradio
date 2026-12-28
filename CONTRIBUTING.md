# Contributing

Thank you for helping. Small, focused changes are easiest to review.

## What you can do

- **Use it**: run, change, share and sell it under the [MIT licence](LICENSE). Keep the licence text with it.
- **Report a problem or ask for a feature**: open an issue. Remove names, addresses and keys from logs first.
- **Send a change**: fork the repository and open a pull request. For a larger change open an issue first.
- **Report a security problem**: privately, as [SECURITY.md](SECURITY.md) describes, never in an issue.

Only the maintainers merge. The checks of a first pull request start after a maintainer allows them; a pull
request is merged when they are green and the change fits the project, or closed with the reason. What you
send is published under the same licence.

## Run the tests

    PYTHONPATH=. python3 -m pytest -q tests

The web page has a render check in two browsers: `python3 tests/ui/render_check.py`.
The Home Assistant integration has its own steps in `docs/development.md`.

## Rules for every change

- Move `VERSION` one step (`x.yy.z`): `z` for a fix, `yy` for a feature, `x` for a change of technology.
- Add one line to `CHANGELOG.md`, in plain words.
- Update the docs that the change touches, in the same change.
- Use invented data only: no real names, addresses, accounts or tokens in code, tests or pictures.
- Check the licence of any code, font, picture or service before adding it. It must allow
  redistribution and commercial use, as MIT does. Name it in the pull request.

## More

Setup, tests, packages and release are in [docs/development.md](docs/development.md).
