# Security policy

## Reporting a vulnerability

Please report security problems privately, not in a public issue.

- Use GitHub's **Report a vulnerability** button (Security tab > Advisories), or
- email **<SECURITY-CONTACT-EMAIL>**.

Include what you found, how to reproduce it, and the version (`disnuts --version`).
We aim to reply within 7 days and to fix confirmed issues before disclosing them.

## Supported versions

Only the latest release gets security fixes.

## Scope

Disnuts is meant to run on a private network (a WireGuard VPN), not on the open
internet. Reports about the server, the web app, logins and sessions, the built-in
HTTPS certificate authority and clip uploads are all in scope.
