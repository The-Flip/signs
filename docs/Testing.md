# Testing

Tests use [pytest](https://docs.pytest.org/) and live in `tests/`.

```bash
mise run test                       # Run the suite, without integration tests
mise run test tests/test_cli.py     # Run one file, class, or function
mise run test-all                   # Run everything, including integration tests
```

Integration tests are marked `integration` and drive the real Inkscape and Scribus, so they need the system packages in the README. The pre-push hook runs them. CI (`.github/workflows/ci.yml`) runs on each pull request and push to main: one job runs the pre-commit hooks, a check for missing migrations, and `mise run test`, and another runs the integration tests on Debian trixie, the web app image's base, whose Scribus is 1.6. Tests that need fonts other than the bundled ones and DejaVu would fail there, so keep test fixtures to those.

## Patterns

- Name tests for the behavior they verify, e.g. `test_version_flag_prints_installed_version`.
- Test CLI commands through Typer's `CliRunner`, and keep detailed behavior tests against the library code.
- Prefer real inputs and real output over mocks. Write generated files to pytest's `tmp_path`.
- Don't mock without a clear reason, such as a slow or unavailable external service. FlipFix and the Signs web app are the services we fake: pass `httpx.MockTransport` to `fetch_machines` or `fetch_sign_content`, and replace `cli.fetch_machines` or `cli.fetch_sign_content` in CLI tests. Faking a failure that can't be caused for real, such as an interrupted copy, is also fine. Library pass tests use `MemoryCounter` from `tests/counters.py`, which reserves serials as the database's counter does; the web tests use the real one.
- Put fixtures that several test files share, such as a generated signature image, in `tests/conftest.py`.
- Keep rendering fixtures in `tests/fixtures/` as real templates, and build failure cases by editing a copy in `tmp_path`.
- Test web views through pytest-django's `client`. `tests/web/conftest.py` gives every web test FlipFix settings at an address nothing answers, and a `sign_in` fixture that signs the client in with the capabilities you name.
- Fake FlipFix's machine list in web tests by replacing `listing.fetch_machines`, as `tests/web/test_web_machines.py` does, and clear Django's cache around it.
- Web tests keep uploaded files in Django's `InMemoryStorage`, which `tests/web/conftest.py` sets. Upload what a test needs with `save_asset()`, and sign in with `Capability.MANAGE_ASSETS` to reach the Files page.
- Test production settings by running the settings file as a module of its own, with the environment monkeypatched, as `tests/web/test_web_settings.py` does., so a test can't change the settings Django is running with.
- Fake Scribus in web view tests by replacing `views.preview_sign`, as the `rendered` fixture in `tests/web/test_web_machines.py` does, so they run in milliseconds. One integration test there renders a preview for real.
- Fake FlipFix's sign-in by replacing `views.flipfix_client` with an object that answers `authorize_access_token` and `userinfo`, as `tests/web/test_web_accounts.py` does.
- A new route needs no access test of its own unless it does something unusual: `test_every_route_declares_who_may_reach_it` covers the declaration, and the access tests cover each kind.
- When testing that a check does NOT fire, confirm the test reaches the check: temporarily make the check report a problem for that input, and see the test fail.
