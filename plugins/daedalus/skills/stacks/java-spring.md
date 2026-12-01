---
name: java-spring
detect:
  # Strong: Spring config / starters — not bare **/*.java (plain JVM libs would false-positive).
  files: ["**/application*.yml", "**/application*.properties", "**/application*.yaml"]
  weak: ["**/*.java", "**/*.kt", "**/*.xml", "pom.xml", "build.gradle", "build.gradle.kts"]
  signals: ["spring-boot", "spring-boot-starter-web", "springframework", "jakarta.persistence", "javax.persistence"]
evidence: seed — unvalidated
---

# Java / Spring (Spring Boot, Kotlin Spring, workers)

JVM services built with Spring Boot (Java or Kotlin). Load with `sql-migrations` when Flyway/Liquibase/JPA migrations are present.

## Build

- **Language and build:** Java/Kotlin version from `pom.xml`, `build.gradle*` or toolchain config; use the repo's Maven or Gradle conventions.
- **When Spring Boot is detected:**
  - thin controllers / WebFlux handlers → `@Service` → repositories;
  - constructor injection; avoid field injection on new code;
  - validate request bodies with Bean Validation (`@Valid`, constraints) at the edge;
  - authorize with Spring Security (`@PreAuthorize`, filter chains) — never rely on client-supplied roles alone;
  - map errors through `@ControllerAdvice` to a stable problem body; no stack traces to clients in prod;
  - use `RestTemplate`/`WebClient`/`RestClient` with explicit timeouts; prefer the repo's HTTP client pattern.
- **Data:** Spring Data JPA or JDBC with parameter binding; short `@Transactional` boundaries; UTC timestamps (`Instant` / `OffsetDateTime`).
- **Config:** `application*.yml` plus env overrides; secrets from env or a secret manager — never hardcoded defaults in committed config.
- **Async / messaging:** `@Async`, listeners and scheduled tasks must be idempotent and respect cancellation where available.

## Review

### How the failure modes show up
- **FM-01 Partial failure:** a batch job that rolls back or fails the whole page on one bad record without per-item reporting.
- **FM-02 Unknown outcome:** HTTP clients without read/connect timeouts; treating `SocketTimeoutException` after a POST as safe to retry without idempotency.
- **FM-04 Duplicates:** `@Scheduled` or MQ listeners without dedupe; at-least-once delivery assumed exactly-once.
- **FM-06 Budgets:** blocking I/O on a WebFlux event loop; unbounded `findAll()` on large tables.
- **FM-07 Concurrency:** shared mutable singleton state; `@Transactional` self-invocation bypassing the proxy.
- **FM-09 Scoped writes:** JPA bulk `update`/`delete` with a missing predicate.
- **FM-13 Authz:** endpoints missing security config that siblings have; trusting `principal` fields copied from the request body.
- **FM-14 Secrets:** passwords in `application.yml`; `log.info("{}", entity)` dumping tokens or PII.
- **FM-16 Perf:** JPA N+1 (lazy loads in a loop); missing indexes called out by the migration pack.

### Stack-only checks
- **Nullability:** prefer explicit Optional / Kotlin nullability over silent NPEs on error paths.
- **Entity equals/hashCode** based on mutable fields or database ids before persist — raise when it breaks Sets/Maps.
- **Flyway/Liquibase** changes ship with the model change (see `sql-migrations`).

## Test

- **Runner:** JUnit 5 via Maven (`mvn test`) or Gradle (`./gradlew test`).
- **Slice / integration:** `@SpringBootTest`, `@WebMvcTest` or `@DataJpaTest` matching the repo; Testcontainers when present.
- **Mocks:** Mockito at the edges; don't mock the class under test.
- **Cases:** validation 400, 401/403, 404, conflict, and the regression.

## Commands

- **install / build:** `mvn package` or `./gradlew build` (detector derives from `pom.xml` / Gradle files).
- **test:** `mvn test` or `./gradlew test`.
- **dev:** `mvn spring-boot:run` or `./gradlew bootRun` when Spring Boot is present (inferred — confirm in `/setup`).
- **Unsafe:** Flyway/Liquibase migrate, deploy, publish — never auto-run against shared environments.

## Entry points (scan mode)
- `@SpringBootApplication` main class;
- `@RestController` / `@Controller` mappings;
- `@Scheduled`, message listeners, and `@Async` methods;
- `application*.yml` / `application*.properties`;
- `pom.xml` / `build.gradle*`.
