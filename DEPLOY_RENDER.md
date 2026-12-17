# Clipify on Render — safe public preview

This configuration publishes the existing animated homepage and clearly labelled,
no-payment membership demo. It intentionally does not start server.py, expose the
editor, accept uploads, create accounts, store customer data, or accept payments.
Your original private Codespaces editor is unchanged.

## Before publishing

1. Confirm the GitHub repository is Private in GitHub Settings → General →
   Danger Zone → Change repository visibility. At the time of preparation the
   repository metadata reported Public; configuration files alone cannot change
   this setting. Making a repo private does not remove copies/forks previously
   made public. Rotate any credential that was ever committed publicly.
2. Review the generated pages locally:
   `python3 build_public_site.py`
   `python3 -m http.server 8000 --bind 127.0.0.1 --directory public-site`
   Keep any forwarded development port private.
3. In the Render dashboard choose New → Blueprint and authorize access to this
   specific GitHub repository only. Select the main branch and render.yaml.
   Review the plan: it should create exactly one static site, no paid compute,
   databases, or disks. Stop if the displayed cost is not acceptable. No hosting
   has been purchased by this preparation. Alternatively create a Static Site
   with Build Command `python3 build_public_site.py`, Publish Directory
   `public-site`, and SKIP_INSTALL_DEPS=true; reproduce the security headers
   from render.yaml. The Blueprint is preferred.
4. Open the Render-provided URL and verify the homepage, demo checkout and
   editor-preview notice. Do not continue if real payment or upload controls
   appear.

## Connect clipify.world

After the preview is deployed and verified, open the service's Settings → Custom
Domains, add clipify.world and review any displayed charges before proceeding.
Render will display the required DNS records. In GoDaddy Manage DNS, enter only
the records Render provides for the apex and www. Preserve unrelated MX, TXT,
and verification records. Do not point DNS at a Codespaces URL. Verify the domain
in Render and wait for HTTPS certificate provisioning. No DNS edits were made.

## Security and full-editor release gates

The current application uses a private shared access key, unverified signup emails,
local SQLite and an in-memory job queue. It is a private development service, not
a public multi-user video processing backend. Existing owner/admin authorization
and per-job ownership checks are useful but do not make the application production
ready. The static build excludes server.py, index.html (the real editor), .git,
jobs, keys, environment files, Python modules, account databases and other
repository contents. Static CSP blocks outbound scripts, connections and form
submissions. The demo never collects payment or account data.

Before the real editor can be published, implement and test:
- Verified account registration, recovery and owner authorization; secure sessions
  and production HTTPS, CSRF and origin checking; no shared query-string key.
- Per-account/API rate limits, authenticated upload limits, source validation,
  concurrency bounds, job queue and worker isolation for untrusted video files.
- Durable job/account state, retention/deletion policy, backups and disk quotas.
- Production monitoring, abuse reporting and tested incident/recovery procedures.
- Docker image with a supported Python runtime, FFmpeg/FFprobe, fonts and pinned
  dependencies; scan dependencies and test FFmpeg processing with sample videos.
- A Render web server binding to 0.0.0.0 and the PORT environment variable,
  health/readiness checks, a separate processing worker and persistent storage.
  Render free web services do not have persistent disks, and heavy video/Whisper
  processing needs measured CPU, RAM, storage and bandwidth. Obtain approval for
  any paid services before provisioning; do not promise a 2 GB upload or 4K
  processing capacity until load tests demonstrate it.
- Document privacy/retention and verify account recovery email delivery; free
  web services restrict common SMTP ports.
- Keep all real payments disabled; the demo is only a UI simulation.

Official docs: https://render.com/docs/blueprint-spec
https://render.com/docs/static-sites
https://render.com/docs/static-site-headers
https://render.com/docs/custom-domains
https://render.com/docs/web-services
https://render.com/docs/disks
https://render.com/docs/free

The build is a staged safe public launch, not a production-ready video editor.
