---
name: php-laravel
detect:
  files: ["**/*.php", "composer.json", "composer.lock", "**/artisan", "**/bootstrap/app.php"]
  weak: ["**/*.blade.php"]
  signals: ["laravel/framework", "illuminate/", "phpunit", "pestphp", "symfony/"]
evidence: seed — unvalidated
---

# PHP / Laravel

Laravel (and Illuminate-based) apps, plus plain PHP packages detected via Composer. Load with `sql-migrations` when database migrations are present.

## Build

- **PHP version:** from `composer.json` `require.php` or platform config; don't use syntax newer than that.
- **When Laravel is detected:**
  - thin controllers / Form Requests → actions or services → Eloquent;
  - authorize with policies, gates or middleware before mutating;
  - validate at the edge (`FormRequest` or `$request->validate`);
  - mass assignment: use `$fillable` / `$guarded` deliberately; never unguarded user input into privileged fields;
  - wrap multi-step writes in `DB::transaction`;
  - queue jobs must be idempotent; use unique / withoutOverlapping where appropriate;
  - use Eloquent / query builder bindings — no interpolated SQL.
- **Errors:** report via the exception handler; generic client messages in production; log context without secrets.
- **Config:** `.env` + `config/*.php`; never commit real `.env` secrets; use `config()` not `env()` outside config files.
- **Time:** app timezone from config; store UTC in the database when the team does.

## Review

### How the failure modes show up
- **FM-01 Partial failure:** a queued batch that fails entirely on one bad item without per-item status.
- **FM-02 Unknown outcome:** HTTP client calls (Guzzle) without timeout; retrying POSTs after timeout without an idempotency key.
- **FM-04 Duplicates:** queue retries or overlapping schedulers double-processing the same work.
- **FM-06 Budgets:** loading huge collections with `Model::all()`; sync HTTP on the request path with no timeout.
- **FM-07 Concurrency:** check-then-act without locks or unique constraints; shared static mutable state.
- **FM-09 Scoped writes:** `Model::query()->update([...])` / `delete()` with a missing `where`.
- **FM-13 Authz:** routes missing `auth` middleware; policies not called on update/delete; trusting `user_id` from the request body.
- **FM-14 Secrets:** committed `.env`; `Log::info($request->all())` with tokens or passwords.
- **FM-16 Perf:** Eloquent N+1 (missing `with()`); unbounded pagination.

### Stack-only checks
- **CSRF** on web middleware groups; API token / Sanctum scheme documented and enforced.
- **Blade / views:** escape output by default; `{!! !!}` only with sanitized HTML.
- **Migrations** live under `database/migrations` — see `sql-migrations`.

## Test

- **Runner:** PHPUnit (`./vendor/bin/phpunit`) or Pest when present; Laravel often uses `php artisan test`.
- **Layout:** `tests/Feature`, `tests/Unit`; RefreshDatabase or DatabaseTransactions per the repo.
- **Cases:** happy path, validation, 401/403, 404, and the regression; assert HTTP status and side effects.
- **Fakes:** Mail, Queue, Event fakes at the edges; don't hit production services.

## Commands

- **install:** `composer install` (from `composer.json`).
- **test:** `php artisan test` when Laravel + artisan exist; else `./vendor/bin/phpunit` or Pest.
- **dev:** `php artisan serve` when Laravel is present.
- **Unsafe:** `php artisan migrate`, `migrate:fresh`, `db:seed`, deploy and publish — never auto-run against shared DBs.

## Entry points (scan mode)
- `routes/web.php`, `routes/api.php` and controllers;
- Form Requests and policies;
- Jobs, listeners and scheduled commands;
- `app/Models`;
- `artisan` console commands;
- `composer.json`.
