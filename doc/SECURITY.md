# Security Policy

Security measures implemented in the Year Grid Calendar Generator.

## Overview

This application generates PDF calendars based on user input. While the functionality is relatively simple, we implement multiple layers of security to protect against common web vulnerabilities.

## Security Measures Implemented

### 1. Input Validation

#### Year Validation
- **Range**: 1900-2200
- **Type**: Integer only
- **Purpose**: Prevents overflow, unrealistic dates, and processing issues

#### Title Sanitization
- **Max Length**: 200 characters
- **Filtering**: Removes control characters, null bytes
- **XSS Protection**: Blocks `<script>`, `javascript:`, `onerror=`, `onclick=`
- **Normalization**: Strips to single line, removes excessive whitespace

#### Font Validation
- **Allowlist**: Only fonts discovered at startup are allowed
- **Path Traversal**: Blocks `../`, absolute paths
- **Basename Only**: Strips directory components

#### Events File and Typed Events Validation
- **Extension**: Must be `.txt`
- **Size Limit**: 1MB maximum for the file, and 1MB (UTF-8 bytes) for events
  typed in the form (`events_text`); both still sit under the whole-request cap
  (`MAX_REQUEST_BYTES`, 1MB + 64KB by default), so together they cannot exceed it.
  A multipart text field over 1MB is refused by Starlette's own part limit
  (400) before the handler's check runs
- **Encoding**: Must be valid UTF-8
- **Path Traversal**: Blocks suspicious filenames
- **Content**: Parsed safely with regex patterns. Typed and file events are
  parsed as one text, so one set of bounds covers both: at most
  `MAX_EVENT_LINES` (1000) event lines, `MAX_EVENTS_PER_DAY` (10) events per
  day and `MAX_EVENT_LENGTH` (200) characters per description. A date range
  expands to at most 366 days, so even a megabyte of ranges stays bounded
- **Privacy**: Event text is never logged; only line numbers and counts

### 2. Rate Limiting

**Per client address, `POST /generate` only:**
- 10 requests per 60-second sliding window by default
  (`RATE_LIMIT_REQUESTS`, `RATE_LIMIT_WINDOW` environment variables)
- Keyed on the ASGI client host. Behind a reverse proxy this is only the real
  visitor address when uvicorn trusts that proxy (`FORWARDED_ALLOW_IPS`);
  otherwise every visitor shares the proxy's address
- Rejected requests are not counted, so waiting out the window always works
- Over the limit: `429 Too Many Requests` with a JSON `detail` message and a
  `Retry-After` header (seconds until the oldest counted request expires)
- Bounded memory: an address is forgotten as soon as its window is empty, and
  at most `RATE_LIMIT_MAX_TRACKED_IPS` (default 10,000) addresses are tracked;
  past that the least recently active addresses are dropped
- State is in-process: each worker process/replica counts separately

**Render concurrency:**
- PDF rendering runs in a worker thread, so it never blocks the event loop
  (health checks and other requests stay responsive)
- At most `MAX_CONCURRENT_RENDERS` (default 2) renders run at once; further
  requests wait for a free slot
- At most `MAX_QUEUED_RENDERS` (default 8) requests may wait. Beyond that
  (more than `MAX_CONCURRENT_RENDERS + MAX_QUEUED_RENDERS` rendering or
  waiting) the server answers `503 Service Unavailable` with `Retry-After: 5`
  and the detail "Server busy, please retry shortly", so a burst cannot pile
  up unbounded waiting requests in memory

**Why:**
- Prevents abuse/DoS
- Protects server resources (PDF generation is CPU-intensive)
- Prevents spam/flooding

### 3. File Upload Security

**Checks:**
- ✅ Request size cap enforced before the body is parsed:
  `MAX_REQUEST_BYTES` (default 1 MB + 64 KB). A larger `Content-Length` is
  refused with `413` before the app runs; bodies without a length (chunked)
  are counted as they stream in and refused with `413` once over the cap.
  Every `413` carries `Connection: close`, so the server drops the connection
  instead of reading and discarding the rest of an endless body
- ✅ The Caddy reverse proxy also caps request bodies at 1100 KB, in line
  with `MAX_REQUEST_BYTES` (defence in depth)
- ✅ Events file size limit (1 MB), checked again after parsing (`400`)
- ✅ Extension validation (.txt only)
- ✅ UTF-8 encoding validation (`400` otherwise)
- ✅ Filename sanitization
- ✅ Path traversal prevention
- ✅ Events longer than 200 characters are truncated at parse time

**Safe Handling:**
- The application creates no temporary files: the upload is decoded and
  parsed in memory, and the PDF is rendered into memory and returned directly
- The multipart parser (Starlette) may spool a large upload to its own
  temporary file while parsing; the request size cap bounds that, and FastAPI
  closes (and so deletes) it when the request finishes
- No user-controlled file paths
- No arbitrary file execution

### 4. Security Headers

Applied by middleware to every HTTP response, including static files, errors,
`413` and `429`:
```
X-Content-Type-Options: nosniff
X-Frame-Options: DENY
Referrer-Policy: strict-origin-when-cross-origin
X-XSS-Protection: 0
Permissions-Policy: camera=(), microphone=(), geolocation=()
Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'
```
Over HTTPS (as seen by the app) it also sends:
```
Strict-Transport-Security: max-age=31536000; includeSubDomains
```

**Purpose:**
- Prevent MIME sniffing attacks
- Prevent clickjacking (`X-Frame-Options`, `frame-ancestors`)
- Restrict scripts to same-origin files: the page has no inline JavaScript
  (the client code is `/static/app.js`; the only inline `<script>` is the
  non-executable JSON-LD data block)
- Disable the legacy browser XSS auditor (`X-XSS-Protection: 0`), which is
  deprecated and could itself be abused; CSP replaces it
- Deny camera, microphone and geolocation access
- Control referrer information

**API docs disabled:** FastAPI's `/docs`, `/redoc` and `/openapi.json` are
turned off (they return `404`). They are not needed publicly, and their CDN
and inline scripts would be blocked by this Content-Security-Policy.

**Limitation:** a truly unhandled exception is answered by Starlette's
outermost error handler, outside this middleware, so that bare `500` carries
no security headers. Errors raised as `HTTPException` (including the
handler's own `500`) do carry them.

### 5. Dependency Security

**Python Dependencies:**
- ReportLab: PDF generation (sandboxed, no code execution)
- FastAPI: Modern web framework with built-in protections
- Uvicorn: ASGI server with security best practices
- Python-multipart: Safe file upload handling

**Updates:**
- Regular dependency updates recommended
- Use `pip list --outdated` to check
- Monitor security advisories

### 6. Container Security

**Docker Best Practices:**
- ✅ Non-root user (`appuser`, uid 1000); application files root-owned
- ✅ Multi-stage builds on Alpine (`Dockerfile.do`) / Debian slim (`web/Dockerfile`); no uv or build tools at runtime
- ✅ Runtime dependencies installed from `uv.lock` (`uv sync --frozen --no-dev`); pinned uv binary
- ✅ Fonts downloaded over HTTPS (`curl -fsSL`) from versioned URLs and verified against `fonts/SHA256SUMS`; a mismatch fails the build
- ✅ App port 8080 bound to `127.0.0.1` in compose; reachable only through Caddy (2MB request body cap)
- ✅ `FORWARDED_ALLOW_IPS=*` so per-IP rate limiting sees real client IPs. Safe only while the port is not public and the proxy overwrites `X-Forwarded-For`
- ✅ Health checks for monitoring (note: `restart: unless-stopped` does not restart unhealthy containers; see DEPLOYMENT.md)

### 7. Logging and Monitoring

**What's Logged (operational data only):**
- Calendar generation requests: year, font names, number of events and the
  title's length
- Size of the generated PDF
- Error types (the exception class name, not its message)
- Number of skipped lines in an events file (line numbers at debug level)
- Rate limit violations, with the client address that hit the limit

**What the application does NOT log:**
- Title text
- Event file contents, including unparseable lines (privacy)
- Exception messages, which could echo user input
- IP addresses of requests within the limit
- User-identifiable information

These statements cover the application's own logger. The ASGI server's
access log (uvicorn, enabled by default) records the client address, method,
path and status of every request; disable it (`--no-access-log`) if that is
not wanted.

### 8. HTTPS/TLS

**Deployment:**
- Digital Ocean App Platform: Automatic HTTPS via Let's Encrypt
- Self-hosted: Automatic HTTPS via Caddy
- Local dev: HTTP only (not exposed to internet)

## Known Limitations

### What We DON'T Protect Against

1. **Advanced DDoS**: Rate limiting helps but isn't enterprise-grade
   - **Mitigation**: Use Cloudflare or similar CDN in front

2. **Resource Exhaustion**: Very large PDFs could consume memory
   - **Mitigation**: Instance size limits, monitoring

3. **Sophisticated Attacks**: Not designed for high-security environments
   - **Mitigation**: Don't use for sensitive/classified data

## Threat Model

### Attack Vectors Considered

| Attack | Protection | Severity |
|--------|------------|----------|
| XSS (Cross-Site Scripting) | Title sanitization, headers | Medium |
| Path Traversal | Filename validation | High |
| Code Injection | No eval/exec, safe parsing | High |
| File Upload Abuse | Size limits, type validation | Medium |
| DoS (Denial of Service) | Rate limiting | Medium |
| CSRF | Not applicable (no sessions) | Low |
| SQL Injection | Not applicable (no database) | N/A |

### What's NOT a Concern

- **SQL Injection**: No database
- **Authentication Bypass**: No authentication required
- **Session Hijacking**: No sessions
- **Password Attacks**: No passwords

## Reporting Security Issues

If you discover a security vulnerability:

1. **DO NOT** open a public GitHub issue
2. Email security concerns to: andrei@ceesaxp.org
3. Include:
   - Description of vulnerability
   - Steps to reproduce
   - Potential impact
   - Suggested fix (if any)

**Response Time:** Within 48 hours

## Security Best Practices for Deployment

### Production Deployment

1. **Use HTTPS**: Always deploy behind HTTPS/TLS
2. **Keep Updated**: Regular updates of dependencies
3. **Monitor Logs**: Watch for unusual patterns
4. **Set Limits**: Configure appropriate instance sizes
5. **Backup**: Regular backups of configuration

### Environment Variables

No secrets are currently required, but if adding API keys:

```bash
# GOOD - Use environment variables
export API_KEY=secret_value

# BAD - Never hardcode in code
API_KEY = "secret_value"  # Don't do this!
```

### Firewall Rules

**Recommended:**
- Allow only HTTPS (443) to public
- Block direct access to application port (8080)
- Use reverse proxy (Caddy/nginx/DO App Platform)

### Rate Limiting Enhancement

For high-traffic deployments, consider:
- Redis-backed rate limiting
- Per-user API keys with higher limits
- CAPTCHA for web interface
- IP allowlists for trusted clients

## Compliance

### Data Privacy

- **No PII Collected**: App doesn't store personal information
- **No Tracking**: No analytics, cookies, or tracking
- **Temporary Storage**: Uploaded files deleted after processing
- **Logs**: Contain only operational data

### GDPR Compliance

- ✅ No personal data stored
- ✅ No cookies or tracking
- ✅ Data minimization (only process what's needed)
- ✅ Right to erasure (nothing to erase)

## Security Checklist

Before deploying to production:

- [ ] HTTPS enabled
- [ ] Rate limiting configured
- [ ] Log monitoring set up
- [ ] Dependencies updated
- [ ] Security headers verified
- [ ] File size limits appropriate
- [ ] Non-root user in container
- [ ] Backup strategy in place
- [ ] Incident response plan

## Updates

This security policy should be reviewed quarterly or:
- After major feature additions
- Following security incidents
- When new threats emerge
- Based on security audits

## Additional Resources

- [OWASP Top 10](https://owasp.org/www-project-top-ten/)
- [FastAPI Security](https://fastapi.tiangolo.com/tutorial/security/)
- [ReportLab Security](https://www.reportlab.com/docs/reportlab-userguide.pdf)
- [Docker Security Best Practices](https://docs.docker.com/develop/security-best-practices/)

## Version

- **Last Updated**: 2024-01-08
- **Version**: 1.0
- **Review Date**: 2024-04-08

---

**Remember**: Security is a process, not a product. Stay vigilant, keep updated, and monitor continuously.
