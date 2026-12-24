# Mandatory PostgreSQL integration coverage (#187)

The existing PostgreSQL 16 `postgres-reservation-integration` job discovers
**all PostgreSQL-only** `tests/test_postgres*.py` modules, including the
dedicated-connection lifecycle regressions and future driver/admin repositories.
The normal isolated-service guard must make missing required DSN or unavailable
database a failure, not a skip.

Run locally only against a disposable loopback `rideguru_test` database:

```sh
RIDEGURU_REQUIRE_PG_TESTS=1 python -m unittest discover -s tests -p 'test_postgres*.py' -v
```

Supply `RIDEGURU_TEST_PG_DSN` through the isolated test harness/environment.
Do not use production connection strings, accounts or data. Use a fresh
synthetic schema per test and clean up after testing. Report the test module IDs,
pass/fail/skip counts and real server version. The ordinary general CI suite may
skip service-dependent cases without a DSN; that is not real database evidence.

## Combined services

The PostgreSQL-only job does not provide a Redis-compatible service. Do not
add mixed PostgreSQL/Redis service tests to this pattern with optional skips:
coordinate their paths and a dedicated mandatory combined-service CI job
before merging them (e.g. `tests/test_pg_redis_*.py`, requiring both services).
Issue #186's proposed test path must be agreed/adjusted or the mixed-service
job must be provisioned by a separately reviewed change. Until then, report
actual local combined-service results separately, not PostgreSQL-only CI as
proof of integrated dispatch. No workflow permissions, service credentials,
dependencies, or deployment settings are changed by this increment.
