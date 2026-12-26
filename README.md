# Signs

Manages the signs for The Flip museum. Some signs are static text rendered to PDF; others merge data to generate many printable pages.

It has a CLI and a web interface. See [`docs/Architecture.md`](docs/Architecture.md).

## Setup

Requires [mise](https://mise.jdx.dev/), which installs Python and [uv](https://docs.astral.sh/uv/), plus these system packages:

```bash
sudo apt install inkscape scribus xvfb xauth fontconfig fonts-dejavu-core
```

The integration tests also need `poppler-utils`, for `pdffonts`.

Scribus must be 1.6.x. Then:

```bash
mise run bootstrap
uv run signs --help
```

## Rendering a sign

```bash
uv run signs render tests/fixtures/staff-only.svg
uv run signs render tests/fixtures/donation-box.sla -o sign.pdf
```

If a template has a missing font or image, or cut-off text in a Scribus file, `signs render` lists the problems and writes no PDF. See the known limits in [`docs/Architecture.md`](docs/Architecture.md).

## Checking machine signs

Sign content lives in the web app, and the CLI reads it from there. Under `[env]` in `mise.local.toml`, which git ignores, set:

- `FLIPFIX_API_KEY` to a [FlipFix API key](https://github.com/The-Flip/flipfix/blob/main/docs/API.md#obtaining-a-key)
- `SIGNS_URL` to the web app's address, `https://signs.theflip.museum`
- `SIGNS_API_TOKEN` to the web app's service token, from the `web` service's variables on Railway

Then, from the repo root, list the floor machines that aren't ready for a sign:

```bash
uv run signs check-machines
```

It exits 1 if it finds any.

## Printing machine signs

Set `SIGNS_MACHINE_TEMPLATE` to the default Scribus template, under `[env]` in `mise.local.toml`. Then, from the repo root:

```bash
uv run signs render-machines                # Everything ready on the floor
uv run signs render-machines M0017          # One changed sign
uv run signs render-machines --template portrait.sla M0012 M0014 -o portrait.pdf
```

It reads sign content from the web app, as `check-machines` does, so it needs the same settings.

Signs go into one PDF, `machine-signs.pdf` by default. Any sign that can't be printed is listed and left out, and the command exits 1, though the PDF of the rest is still written.

## Filling in a CRT-61

`signs crt-61` fills in a signed Illinois CRT-61 Certificate of Resale for a seller. It's a full blanket certificate with The Flip as purchaser, dated today:

```bash
uv run signs crt-61 --name "Marco Specialties" --address "1 Main St" --city Chicago --zip 60601
```

`--state` defaults to IL. The PDF is named for the seller and date unless you pass `-o`. Any value that wouldn't fit the form is listed, and nothing is written.

The Flip's details are in `data/purchaser.toml`, including `signature`, the path to an image of the signature. The path may start with `~` or be relative to that file. Keep the image out of this repo, which is public. A scan of dark ink on white paper works, since white is treated as see-through. Crop it tight to the ink, since it's scaled to fit the signature line.

## Printing passes

Passes print from the web app's Passes page, for people with `print_passes`, on Avery 16431 sheets: eight 2-1/8" x 5-1/2" tickets with tear-off stubs. Pick the sheets, who they're for and an optional message, and print. Each run takes the next serials, logs the run, and keeps its PDF, which the log links to. Passes are good until the end of the same month next year, unless you give another date. To replace a sheet that jammed, choose Reprint on its run and set the first serial and sheets to the ones to replace; a reprint keeps the date its passes were printed with.

The template is an Inkscape SVG uploaded on the Files page, named by `SIGNS_PASS_TEMPLATE_ASSET`. Label the text holding the serial `serial`, and the text holding the date `expires` (Inkscape's XML editor, `inkscape:label`).

Print one sheet on plain paper and hold it against the stock before printing on it, since printers feed paper slightly off.

## The web app

Run it on your own computer:

```bash
uv run python manage.py migrate
uv run python manage.py runserver
```

Then open <http://localhost:8000>. Without FlipFix's OAuth settings, signing in lets you choose who you are and what you may do. To sign in through FlipFix, set `FLIPFIX_OAUTH_CLIENT_ID` and `FLIPFIX_OAUTH_CLIENT_SECRET` under `[env]` in `mise.local.toml`, for a FlipFix application whose redirect URIs include `http://localhost:8000/login/callback/`.

To preview signs as PDFs from the edit page, sign in with `manage_assets` and upload the machine signs' Scribus template and its images into one folder on the Files page. Then set `SIGNS_MACHINE_TEMPLATE_ASSET` under `[env]` in `mise.local.toml` to the template's path there, such as `machine-signs/template.sla`, and restart. It's a different setting from the CLI's `SIGNS_MACHINE_TEMPLATE`, which is a path on your computer. Rendering needs the same system packages and fonts as the CLI.

Deploying it is covered in [`docs/Architecture.md`](docs/Architecture.md#deployment).

## Fonts

Open fonts are included. Fonts that can't be redistributed, such as Arial, must never be committed, because this repo is public. Put your licensed copies in `~/.local/share/signs/fonts`, or set `SIGNS_LICENSED_FONT_DIR` to another directory.

Run `mise tasks` to list the development commands.
