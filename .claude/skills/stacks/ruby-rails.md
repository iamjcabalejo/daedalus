---
name: ruby-rails
detect:
  # Strong: Gemfile / Rails config — not bare **/*.rb (Homebrew formulas false-positive, e.g. ripgrep).
  files: ["Gemfile", "Gemfile.lock", "**/config/application.rb", "**/config/routes.rb", "**/config.ru"]
  weak: ["**/*.rb", "**/*.rake", "**/Rakefile", "**/*.erb", "**/*.haml", "**/*.slim"]
  signals: ["rails", "rspec", "rspec-rails", "sidekiq", "puma", "activerecord", "actionpack"]
evidence: seed — unvalidated
---

# Ruby / Rails

Rails apps, Sidekiq workers and plain Ruby gems. Load together with `sql-migrations` when `db/migrate` is present.

## Build

- **Ruby version:** take it from `.ruby-version`, `Gemfile` or `Gemfile.lock`; don't use syntax newer than that.
- **Style:** follow the repo's RuboCop config; prefer idiomatic Ruby over clever metaprogramming on request paths.
- **When Rails is detected:**
  - thin controllers → models / service objects → ActiveRecord;
  - strong parameters on every write; never `params.permit!` in production code;
  - authorize in controllers or a policy layer (Pundit/CanCanCan) before mutating;
  - use `find` / scoped queries with tenant or owner constraints — never trust client ids alone;
  - prefer `ActiveRecord` query interface and binds; no string-interpolated SQL;
  - wrap multi-step writes in `ActiveRecord::Base.transaction`;
  - jobs (Active Job / Sidekiq) must be idempotent; use unique job keys when the gem supports them.
- **Errors:** rescue at controller or job boundaries; map to HTTP status; never send backtraces to clients in production.
- **Config and secrets:** credentials / ENV via Rails credentials or dotenv — never commit plaintext secrets in `config/*.yml` or the repo.
- **Time:** `Time.zone` / `ActiveSupport::TimeWithZone`; store UTC in the DB.

## Review

### How the failure modes show up
- **FM-01 Partial failure:** a Sidekiq batch or `find_each` loop that aborts the whole run on one bad row without recording per-item failure.
- **FM-02 Unknown outcome:** Faraday/Net::HTTP calls with no timeout; treating a timeout after a write as safe to retry without idempotency.
- **FM-03 Irreversible:** charge or email side effects outside a transaction or without an idempotency key on retry.
- **FM-04 Duplicates:** Sidekiq retries or `perform_later` without dedupe; overlapping cron that double-processes.
- **FM-06 Budgets:** unbounded `each` over large relations instead of `find_each` / `in_batches`; sync HTTP inside a request with no timeout.
- **FM-07 Concurrency:** check-then-act across `save!` without a lock or uniqueness constraint; shared class variables across threads in Puma.
- **FM-09 Scoped writes:** `update_all` / `delete_all` with a missing or empty scope.
- **FM-13 Authz:** a controller action missing `before_action :authenticate_*` or a policy check; mass assignment of role/owner fields.
- **FM-14 Secrets:** API keys in `config/secrets.yml`, committed `.env`, or `Rails.logger.info(params)`.
- **FM-16 Perf:** N+1 queries (missing `includes` / `preload`); loading whole tables with `Model.all`.

### Stack-only checks
- **CSRF / authenticity tokens** on cookie-session HTML forms; API-only apps document their auth scheme.
- **Callback chains** (`before_save`, `after_commit`) that hide side effects — prefer explicit service calls for irreversible work.
- **Schema changes** belong in migrations (`db/migrate`); see `sql-migrations`.

## Test

- **Runner:** RSpec when `rspec` / `rspec-rails` is present; otherwise `bin/rails test` (Minitest).
- **Layout:** `spec/` or `test/`; request/system specs for HTTP; model and service unit tests.
- **Fixtures:** FactoryBot or fixtures; database cleaner or transactional tests per the repo.
- **Cases:** happy path, validation, 401/403, 404, and the regression; assert on response and side effects, not private methods.
- **Jobs:** test job perform logic with a test adapter; don't hit production Redis.

## Commands

- **install:** `bundle install` (from `Gemfile`).
- **test:** `bundle exec rspec` when RSpec is present; else `bin/rails test`.
- **lint:** `bundle exec rubocop` when `.rubocop.yml` exists.
- **dev:** `bin/rails server` when Rails is present.
- **Unsafe:** `rails db:migrate`, `db:setup`, `db:reset`, `db:seed`, deploy and publish — never auto-run against shared DBs.

## Entry points (scan mode)
- `config/routes.rb` and controllers;
- `app/jobs`, Sidekiq workers;
- `app/models` and service objects;
- rake tasks under `lib/tasks`;
- `config/application.rb` / environment configs.
