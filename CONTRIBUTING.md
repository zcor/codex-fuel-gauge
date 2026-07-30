# Contributing

Issues and pull requests are welcome.

## Ground rules

- Keep runtime code standard-library-only unless a dependency has a compelling,
  documented benefit.
- Do not add browser automation, credential access, session cookies, private
  endpoints, or account-usage discovery.
- Public-source adapters must be bounded, time-limited, cached, and covered by
  synthetic fixtures.
- Do not commit copied announcement or social-post bodies. Parse them
  transiently and retain only classifications and timestamps.
- Forecast signals must not affect the target until their forward performance
  is measured against a named baseline.
- Label assumptions and unofficial sources plainly.

## Validation

```bash
make check
```

Network calls are not part of the unit test suite. If an adapter changes, test
it against a synthetic fixture and then run one manual `codex-fuel snapshot`
smoke test.
