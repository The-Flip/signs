# Architecture

Signs manages the printed signs for The Flip museum.

`signs render` turns a template into a PDF, `signs render-machines` merges machine data into a template to print many signs, and `signs crt-61` fills in an official form. In the [web app](#web), sign editors change what machine signs say, and passes print in sheets with serials.

## Kinds of Sign

- **Static signs**: fixed text rendered to a PDF.
- **Merged signs**: a layout combined with a data source to generate many printable pages.

Both kinds of sign should go through the same rendering path. A static sign is the simple case, not a separate system.

## Rendering

Templates are Inkscape SVG and Scribus SLA files, and those apps do the rendering: no other renderer reproduces their layouts reliably. `render()` in `render.py` picks an exporter by file suffix, and moves the PDF to `dest` in one step only once everything has passed. That move, and the check that the output is a `.pdf` so a mistyped `-o` can't replace a template, live in `output.py`, along with the one-page check and PDF joining. Machine signs, passes and forms share them.

Headless export has no safety net, so we check templates ourselves. A failed check raises `TemplateCheckError` and produces no PDF.

| Check          | SVG                                                | SLA                                                  |
| -------------- | -------------------------------------------------- | ---------------------------------------------------- |
| Missing fonts  | `fc-match` on the families that text actually uses | Fonts that `getFontNames()` gains on opening the doc |
| Cut-off text   | Not checked                                        | Visible text missing from the frame                  |
| Missing images | Linked files that don't exist                      | Linked files that don't exist                        |

Things that aren't obvious:

- **Both apps silently substitute missing fonts** and still report success.
- **Don't trust Scribus's font reporting.** After a document opens, `getFontNames()` and `getFont()` report missing fonts as present. Only the list from before opening is accurate.
- **Don't compare template fonts with the PDF's fonts for SLA files.** Templates declare DejaVu Sans as a default, and DejaVu is also what Scribus substitutes, so a substituted PDF would pass. The integration tests use `pdffonts` to prove the real checks work.
- **`textOverflows()` isn't enough.** It also fires for blank trailing paragraphs, which lose nothing on the sign.
- **Scribus's Preflight Verifier isn't reachable in 1.6.x.** A newer `exportDocumentCheck` command will expose it, so recheck when upgrading Scribus. It doesn't cover substituted fonts, so the font check stays either way.

`scribus_scripts/` runs inside Scribus's own Python, so it can only use the standard library and `scribus`, and it reports back through a JSON file. It has its own directory because Python puts a script's directory on `sys.path`, and nothing there may shadow `scribus`.

Rendering sees fonts from three places, through a temporary fontconfig file:

- **Bundled:** open fonts in `src/signs/fonts/`, one folder per family with its license. Keep every weight: a sign can use any of them, and the checks work at family level.
- **Licensed:** fonts we can use but not redistribute, such as Arial. The repo is public, so these live outside it, in `~/.local/share/signs/fonts` or wherever `SIGNS_LICENSED_FONT_DIR` points. The web app's image doesn't have them: see [Deployment](#deployment).
- **System:** whatever the machine has installed.

Known limits:

- No cut-off text check for SVG flowed text, so those signs need a visual look.
- No check for characters a font lacks, or for a missing weight of an available SVG font family.
- The cut-off text check assumes frames aren't linked. No current template links frames.
- SVG fonts set in `<style>` blocks aren't seen, and SVG text with no font set uses Inkscape's default. No current template does the former.
- SLA checks skip master pages. No current template has images there.
- SLA templates with grouped frames are refused, because Scribus doesn't list the frames inside a group, so they can't be checked.
- An empty SLA image frame passes, because it may be a deliberate placeholder.

All external programs run through `run_tool` in `tools.py`, which handles timeouts and interrupts by killing the whole process group.

## Templates

Templates aren't kept in this repo, apart from test fixtures. They live outside it for now and will eventually become data rather than checked-in files.

## Machine Data

Each physical machine gets its own sign, so two machines of the same model need two signs. Content is joined to FlipFix's machines on `asset_id`, and two machines of one model each have their own.

- **FlipFix** says which machines exist and where they are. A machine is on the floor when its location is `Museum` or `Coin-op`. Read it through `GET /api/v1/machines/`, with the key in `FLIPFIX_API_KEY` in `mise.local.toml`. That file is git-ignored; never commit the key.
- **The web app** holds what the sign says, including for machines that are off the floor now, and is the source of truth. Sign editors change it there (see [Machine signs](#machine-signs)). The CLI reads it from `GET /api/v1/sign-content/` on the app at `SIGNS_URL`, which must be https unless it is a development server on this computer, with the service token in `SIGNS_API_TOKEN`, through `content_api.py`. Each sign comes keyed by column, as templates name them.

The content started in a Google Sheet, then `data/machines.csv`, which was imported into the app once, in December 2026, and removed. Git history still has both the CSV and the import command.

`signs check-machines` compares FlipFix with the sign content. A floor machine is incomplete if it has no sign content, no `MainText`, or placeholder `MainText` in square brackets. It also reports machines at a location it doesn't recognize, so a renamed location can't hide a machine, and content whose `asset_id` FlipFix doesn't know, since those are probably typos. It lists everything it finds and exits 1 if there's anything to list.

`signs render-machines` prints signs into one PDF using one template, so a run covers either a single changed sign or a whole batch. With no asset ids it prints everything ready on the floor. A named machine prints wherever it is, so a sign can be ready before the machine comes back. Machines that need another template get their own run with `--template`.

Each sign is filled in and goes through `render()` separately, so every check applies and a failure names the machine. A sign that fails is left out and listed, and the rest still print. Machines without finished content are listed too. Either way the PDF is written and the command exits 1. A rendered sign must be exactly one page, so one bad sign can't shift the rest of a print run.

Filling a template (`sla_fill.py`):

- The `%Heading%` line repeats for each `HeadingN` with a non-blank `InfoN`.
- A line whose placeholders are all blank is dropped.
- `%MainText%` must be alone on its line, so it always gets its markup turned into fonts.
- A template placeholder that isn't a sign content column stops the sign, as does a template with no `%MainText%`, an `InfoN` with no heading, or `MainText` markup that doesn't parse. Raw markup can't reach a printed sign.
- Bold and italic in `MainText` become the matching font in the family, such as `Bai Jamjuree SemiBold Italic`. The template's font must be named `Family Weight`, and the font checks catch a family without that face.

`sign_text.py` checks what a sign says without a template, so editing and filling share one set of rules. `MainText` is markdown limited to `*italic*`, `**bold**`, `***bold italic***` and blank lines between paragraphs, with `\` escaping a literal `*` or `\`. Other columns are plain text. A blank `Produced`, or a blank `Info` with its `Heading`, drops that line from the sign.

## Passes

`print_passes()` in `passes.py` prints full sheets of passes into one PDF, each pass with its own serial on both ticket and stub, and an expiry date. The web app's [Passes page](#passes-page) is where they print. Serials are six digits, zero-padded, such as `000117`. They exist so a pass can't be copied unnoticed, so a run never hands out a serial twice. A reprint, from a given first serial, is the one deliberate exception, for a jammed sheet.

The template is an Inkscape SVG, not Scribus, whose page is one sheet of stock with a single pass drawn in its top left ticket. `passes.py` copies that pass into every ticket, so the design lives in one place. The stock's grid is a fact about the paper, so it's a `SheetLayout` in code. `AVERY_16431` is 4 × 2 tickets of 2-1/8" × 5-1/2", edge to edge on a letter page.

Each copy:

- Is everything the template draws, apart from `defs`, `metadata` and Inkscape's view settings, which stay on the sheet once.
- Has the next serial in place of the text in the `<text>` labeled `serial`.
- Has the run's expiry date in place of the `M/D/YYYY` date in the text or tspan labeled `expires`. Only the date changes, so the words around it stay in the template.
- Gets a suffix on every id, and its links, `url(#...)` references and path effects follow, so clones of the serial, such as the stub's, show the copy's own serial. References to shared definitions are left alone.

The template is checked first:

| Check      | What it catches                                                                                                                                            |
| ---------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Page       | A page that isn't the stock's size, or a viewBox that isn't in px, which the grid is in                                                                    |
| Serial     | No text labeled `serial`, more than one, or one with its digits split across styles                                                                        |
| Expiry     | No text labeled `expires`, more than one, or one without exactly one date, or with the date split across styles                                            |
| References | CSS in `<style>`, or a shared definition such as a path effect, naming an id on the pass. Copies rename those ids, so the reference would point at nothing |

Then each sheet goes through `render()`, so the usual font and image checks apply, and Inkscape measures every pass on it. A pass that runs outside its ticket, onto the next, is refused. It's measured with its real serial, since a serial can be wider than the template's sample. Any failure stops the run, since every sheet comes from the same template.

Passes expire at the end of the same month a year after the run, by the local date, so a run on 7 December 2026 prints `12/31/2027`. The date is zero-padded, `01/31/2028`, so it always takes the room the design left for it. A date given with the order overrides it. A reprint takes the date the log shows those serials were last printed with, so a replacement matches the pass it replaces. If the log can't say, because a serial isn't logged or the serials were last printed with different dates, the reprint needs a date given. A reprint can only cover serials already handed out, so it can't skip serials or log new passes as reprints. Passes that have already expired are refused.

A serial counter holds the next serial and a log of each run: its first and last serial, expiry date, who it was for, when it was printed, an optional message, and whether it was a reprint. `serials.py` says what a counter must do, as the `SerialCounter` protocol, and `logged()` works out the ledger after a run, refusing if it changed since the run read it. The web app's counter is in its database. The order of a run keeps serials from repeating:

1. Read the counter, and work out the serials and expiry date. Serials past 999999 are refused.
2. Render and check every sheet. A failure here uses no serials.
3. Log the run and advance the counter in one step, unless the ledger changed since step 1, which means another run may have used the same serials. Other runs are held off from that check until the write. A reprint never moves the counter back.
4. Write the PDF. A failure or interruption here leaves a harmless gap in the serials, and the failure names the serials to reprint. The output is checked before step 1, so a bad one doesn't get this far.

The CLI kept its counter in `data/passes.toml` until passes moved to the web app. `read_ledger_file()` reads that file once, for `manage.py import_pass_counter`, and refuses keys it doesn't know rather than drop them.

Known limits:

- The checks can't see where the stock perforates, so artwork straddling the tear between ticket and stub needs a visual look.

## Forms

Some printed paperwork is an official PDF form rather than a sign, such as Illinois Form CRT-61. `pdf_form.py` fills these with pypdf, not Inkscape or Scribus, and flattens the result. The recipient's viewer then can't edit the values or redraw them differently. Like the sign exporters, pypdf reports success on a wrong form, so `fill_form()` checks first and raises `TemplateCheckError` listing every problem:

| Check          | What it catches                                                                                    |
| -------------- | -------------------------------------------------------------------------------------------------- |
| Revised form   | The form's fields differ from the ones the code lists, so a new revision is refused, not misfilled |
| Unknown field  | A value for a field the form lacks, text for a checkbox, or a choice a checkbox doesn't have       |
| Blank value    | Text that's empty or only spaces, so a form can't go out missing something                         |
| Cut-off text   | Text wider than its field at the field's font size, or longer than its maximum length              |
| Missing glyphs | Characters outside the Helvetica that forms use, which is printable Latin-1                        |
| Missing stamp  | A stamp image, such as a signature, that's missing, unreadable or truncated                        |

After writing, it reads the PDF back to confirm every value shows.

Things that aren't obvious:

- **Bundle each blank form.** `src/signs/forms/` holds the revision the code was written for. Official forms are public, and fetching one at run time would break when the state revises it.
- **Forms name Helvetica without embedding it,** so `helvetica.py` holds Adobe's widths. Text width uses the field's own font size, less pypdf's 2pt padding on each side.
- **pypdf's `flatten=True` draws the values but keeps the fields,** so they'd show twice. `filled()` removes the widgets and the AcroForm afterward.
- **pypdf misplaces text in a widget whose corners are stored upside down,** as CRT-61's ZIP fields are. `filled()` orders every widget's corners first.
- **Comb fields take the characters alone.** CRT-61's date is `MMDDYYYY`, and the form prints the slashes.
- **Stamps are drawn in the Multiply blend mode,** so a scan's white paper leaves the form's lines showing, and its anti-aliased edges stay smooth. A soft mask would do the same, but pypdf has no public way to add one.
- **Help text and Print or Reset buttons don't print,** and flattening leaves out fields that weren't filled, so they don't appear.

Known limits: only Helvetica fields are measured, and multiline fields are refused rather than checked.

### CRT-61

`signs crt-61` fills a full blanket certificate (Step 4) for a registered Illinois purchaser. Only the seller and the date change. The purchaser's details live in `data/purchaser.toml`, and a value of `TODO` stops the form. Its `signature` is the path to an image kept outside the repo. It's scaled into the bottom left of the signature line. The form is dated the day it's filled, so there's no date option.

## Interfaces

The app has a CLI and a web interface, which share the library. To keep that cheap:

- Keep sign logic in library modules under `src/signs/`.
- Keep `cli.py` and the web views thin: parse input, call library code, report results.
- Don't let library code print, prompt, or exit. Return values and raise exceptions, so a web view can call the same code.
- Library modules never import Django. `signs.web` imports the library, never the other way round.

## Web

`src/signs/web/` is a Django app, rendered on the server, with one stylesheet (`static/signs/styles.css`) and as little JavaScript as possible. It's laid out to work on a phone, a tablet and a desktop. It follows FlipFix's conventions, since the same people work on both. Juice's React app exists because Juice shows live power data, and Signs has nothing live.

`SIGNS_ENVIRONMENT` picks `development` (the default) or `production` in the one settings module, `signs/web/settings.py`. Production refuses to start without `DJANGO_SECRET_KEY`, `DATABASE_URL`, `ALLOWED_HOSTS`, `SIGNS_API_TOKEN`, `FLIPFIX_API_KEY` and FlipFix's OAuth settings. Development uses `data/web.sqlite3`, and a secret key it makes once in `data/web-secret-key`; git ignores both.

### Signing in

FlipFix signs people in over OpenID Connect, as it does for Juice, through Authlib's Django client with PKCE. FlipFix's endpoints are written into `accounts/flipfix_oidc.py` rather than discovered. Each sign-in creates or updates a `User` keyed by FlipFix's `sub`, with no usable password, and stores the person's capabilities in their session. Sessions last 30 days, so a capability FlipFix takes away lasts until the person signs in again or the session ends, except on routes that ask for a fresh sign-in. The session keeps when the person signed in for those.

Without FlipFix's OAuth settings in development, `/login/` goes to a development sign-in instead, where you pick the capabilities to sign in with. Production can't enable it.

### Access

What a person may do in Signs is a FlipFix `AppCapability` for the Signs application:

| Capability      | Allows                                     | Granted to             |
| --------------- | ------------------------------------------ | ---------------------- |
| `edit_signs`    | Editing machine sign content               | The sign editors group |
| `manage_assets` | Managing uploaded files, such as templates | William                |
| `print_passes`  | Printing passes, and their run log         | William                |
| `fill_crt61`    | Filling CRT-61 (not yet a page)            | William                |

Every route is declared with `path()` from `signs/web/routing.py`, which requires an `access`:

| Access                                   | Who                                                                               |
| ---------------------------------------- | --------------------------------------------------------------------------------- |
| `ALWAYS_PUBLIC`                          | Anyone. Only signing in and out, and `/healthz`                                   |
| `AUTHENTICATED`                          | Anyone signed in                                                                  |
| `capability(Capability)`                 | Someone signed in with that capability; others get a 403                          |
| `capability(Capability, fresh_within=…)` | The same, signed in within that long; an older sign-in goes through FlipFix again |
| `SERVICE`                                | A program with `SIGNS_API_TOKEN` as its bearer token                              |

`AccessMiddleware` enforces it, and refuses a view that declares nothing, so a forgotten declaration fails closed. A test also fails for any route without one. A signed-in browser is never a service: service routes look only at the bearer token.

### Machine signs

`signs.web.machines` holds each machine's sign content in the database, which is Postgres in production. Editors with `edit_signs` find a machine in a list of FlipFix's machines, grouped by where they are, and edit its sign on one page with a live preview of the main text.

- **Columns stay the contract.** `SignContent` has a snake_case field for each column of the spreadsheet the content started in, and `columns()` gives the content keyed by column, `MainText`, `Sources/Notes` and so on, since those are what templates name. A test pins the columns, so renaming a field can't break templates.
- **Content that wouldn't print can't be saved.** The form checks with `sign_text_problems()` from `sign_text.py`, the rules filling a template uses, and marks the field to fix. The preview runs the same parser on the server, so there's no second copy in JavaScript.
- **Every save is a revision.** `save_sign()` in `editing.py` is the only way content changes. It saves a `SignRevision` holding every column, who saved it and an optional note. The history page shows what each revision changed, and restoring one loads it into the form, so it's checked and saved as a new revision. A save that changes nothing makes no revision.
- **Edits can't overwrite each other unknowingly.** The form carries the version it started from, and `save_sign()` locks the row and refuses a save from an older version. The page then shows what the other editor changed, and saving again overwrites it deliberately.
- **The PDF preview is the sign as it would print.** Once the template named by `SIGNS_MACHINE_TEMPLATE_ASSET` is uploaded on the Files page, the edit page's Preview PDF button posts the form, saved or not, to `sign.pdf`, which opens in a new tab. The view checks the form, copies the template's folder out of storage, then calls `preview_sign()` in `machine_signs.py`, which fills the template and renders it with the same checks as `render-machines`. If anything would spoil the sign, such as text cut off, a missing font or a missing image, the tab lists the problems instead of showing a PDF. A failure the editor can't fix, such as Scribus failing, is logged and the tab says only that. Each preview holds a web worker while Scribus runs. Without the template, the page offers no PDF preview. The CLI doesn't use uploaded files: its `SIGNS_MACHINE_TEMPLATE` is a path on your computer.
- **FlipFix's machine list is cached for a minute.** If FlipFix can't be reached, the list still shows every sign that has content, and existing signs can still be edited. A sign can only be started for a machine FlipFix knows, so starting one waits for FlipFix.

### Passes page

`signs.web.passes` prints passes for people with `print_passes`, at `/passes/`. The page shows the next serial, a form for the next run, and every run, newest first, with its PDF and a Reprint link. A reprint starts from its run's serials, cut down to the sheets to replace.

- **The counter is one row.** `PassCounter` holds the next serial, and `LoggedRun` each run, with who printed it; imported runs have no one. `DatabaseCounter` in `counting.py` is the library's `SerialCounter`: it locks the counter's row while it checks and logs a run, so two runs can't take the same serials. Without a counter, nothing prints, since starting again from 1 would reissue serials.
- **Each run's PDF is kept.** It goes into storage under `passes/`, and the log links to it, so a failed download costs nothing. If storage won't take it, the page hands the PDF over at once instead, since its serials are used.
- **A fresh sign-in.** Its routes need a FlipFix sign-in within 12 hours, so a revoked `print_passes` stops working within that, not when the 30-day session ends.
- **Runs are kept short.** A run is at most 10 sheets, each two Inkscape runs, so it finishes well inside a web worker's timeout. If a worker is killed anyway, the run used no serials, or used them without keeping a PDF, which a reprint replaces.
- **The template is an upload.** `SIGNS_PASS_TEMPLATE_ASSET` names it on the Files page, and its folder is copied out to render from, as a machine sign template's is.

### Files

`signs.web.assets` keeps files the public repo can't hold, such as templates and their images. Its Files page, at `/assets/`, lists them by folder, and uploads, downloads and deletes them, for people with `manage_assets`.

- **The database keeps the record; storage keeps the bytes.** An `Asset` has the path pages and settings name it by, its size, SHA-256, and who uploaded it when. Its bytes go to Django's default storage under a random name of their own, never shared with another file, so replacing or deleting one file can't take bytes another still uses. Images can be megabytes, which would bloat database backups and copies. Development keeps the bytes in `data/media/`, which git ignores, and tests in memory. Production keeps them in a Railway bucket, through django-storages' S3 storage.
- **Nothing serves files without a check.** There's no `MEDIA_URL`: downloads go through a view that requires `manage_assets`, and rendering reads storage directly.
- **Paths can't lead anywhere else.** Each folder and file name starts with a letter or digit, so no `..` or hidden file gets in, and a file and a folder can't share a name. The model validates paths too, and copying out refuses anything that would land outside its folder.
- **Uploads are all or nothing.** If one of several files can't be kept, none are.
- **A template takes its folder with it.** A Scribus template links images by paths relative to itself, so `copy_with_folder()` copies the template's folder and everything below it into a temporary directory to render from. Keep each template in a folder of its own: one at the top would take every file with it.

### Deployment

Railway builds the `Dockerfile` and runs `migrate` before each deploy. Gunicorn serves the app, and WhiteNoise its static files. The image is Debian trixie, whose Scribus is 1.6, with Scribus, Inkscape, a virtual display and DejaVu, so it renders the PDF preview and passes. Fonts come from the bundled ones and DejaVu, so a template that needs a licensed font fails its font check there, and prints from the CLI instead.

Two Gunicorn workers mean at most two Scribus renders at once, which bounds memory. Their timeout outlasts a render's own plus the 30 seconds a preview may spend copying its template's folder out of the bucket, whose client also gives up quickly, so a stuck Scribus or a slow bucket reports as a failure rather than a killed worker. A file missing from the bucket is a 404. A bucket that can't be reached is logged, a preview says it failed, and a download or upload answers 503, keeping nothing. CI's `integration` job runs the integration tests on the same Debian.

`.railway/railway.ts` describes the Railway project, `signs`: the Postgres database, the `files` bucket, and the `web` service with its build, pre-deploy command, `/healthz` healthcheck, domain `signs.theflip.museum`, and variables. All three are in Virginia, Railway's nearest region to the museum in Chicago, and together, since every page reads the database. It's Railway's Infrastructure as Code, which replaced `railway.toml`. Railway generated `DJANGO_SECRET_KEY` and `SIGNS_API_TOKEN` once, and the file keeps them with `preserve()`, since a new value would sign everyone out and break the CLI's token; a new environment needs them set by hand. The file wires `DATABASE_URL` to the database and `BUCKET`, `BUCKET_ENDPOINT`, `BUCKET_REGION`, `BUCKET_ACCESS_KEY_ID` and `BUCKET_SECRET_ACCESS_KEY` to the bucket's credentials. Production refuses to start without them. It leaves `ALLOWED_HOSTS`, every `FLIPFIX_*` variable and `SIGNS_MACHINE_TEMPLATE_ASSET` alone, so their values stay on Railway, never in the repo, and the template can change without a commit. To change the project, run `npm install` in `.railway/` once (mise provides Node), edit the file, then run `railway config plan` from the repo root. It should list only the change you made; apply nothing else. Then run `railway config apply`. Production can be reached only through `railway ssh --service web`, with an SSH key registered with Railway: Postgres has no public address.

To set it up from nothing, as was done in December 2026, an admin:

1. From the repo root, runs `railway login`, then `railway link --project signs` to pick the Railway project, which already exists in The Flip's workspace.
2. Sets `DJANGO_SECRET_KEY` and `SIGNS_API_TOKEN` to long random values, or briefly gives them `generator: "${{secret(64)}}"` in the file, then runs `railway config apply` to create the database, bucket and service. It adds the DNS records `railway domain status signs.theflip.museum --service web` lists: a CNAME and a TXT record that proves ownership.
3. Sets `ALLOWED_HOSTS` (the domain), `FLIPFIX_OAUTH_CLIENT_ID`, `FLIPFIX_OAUTH_CLIENT_SECRET` and `FLIPFIX_API_KEY` on the service, and `FLIPFIX_URL` only to use another FlipFix. The file leaves these to Railway, so `railway config plan` warns that they match nothing until they're set.
4. Registers Signs as an application in FlipFix's admin, as FlipFix's `docs/Auth.md` describes, with `https://<domain>/login/callback/` as its redirect URI. Then creates the capabilities above for it and grants them.
5. Signs in with `manage_assets`, uploads the machine sign template and its images into one folder on the Files page, and sets `SIGNS_MACHINE_TEMPLATE_ASSET` on the service to the template's path there. Likewise uploads the pass template and sets `SIGNS_PASS_TEMPLATE_ASSET`.
6. Starts the serial counter, once: copies the CLI's `data/passes.toml` into the service, such as by piping it through `railway ssh` into a file, and runs `python manage.py import_pass_counter <that file>` there. For a first counter, it creates a `PassCounter` with `next_serial` 1 instead.
