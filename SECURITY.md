# Security and privacy

Codex Fuel Gauge intentionally does not acquire personal quota data. Do not
submit patches that read browser state, credentials, cookies, keychains,
private APIs, or local Codex account/session data.

The local state file contains public forecast observations and public reset
events only. It should still be treated as an application-owned file and not
executed or trusted as code.

Please report security concerns privately through GitHub's security-advisory
interface rather than a public issue.
