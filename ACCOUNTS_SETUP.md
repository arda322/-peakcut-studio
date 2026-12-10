# Private studio account setup

PeakCut remains a private single-user editor. Account sign-in identifies an optional profile; it does not isolate clips, authorize access to the server, or provide a public multi-user service. Keep the Codespaces port private and use HTTPS. Do not expose this development server publicly or collect customers' personal information with it.

## Email and password

Use a transactional email provider with an authorized sender address. A parent or guardian should help with service agreements if the owner is under 18. Put credentials in the private Codespaces secrets or server environment, never in HTML, GitHub commits, screenshots, or chat.

Required environment variables:

- PEAKCUT_SMTP_HOST: SMTP server hostname
- PEAKCUT_SMTP_PORT: 465 (implicit TLS) or 587 (STARTTLS)
- PEAKCUT_SMTP_USER: provider-issued username
- PEAKCUT_SMTP_PASSWORD: provider-issued SMTP credential
- PEAKCUT_SMTP_FROM: authorized sender email address

The provider must allow the sender and outbound delivery from the host. If SMTP is unavailable, use an appropriate supported relay. Private email signup does not require a verification code or SMTP setup. Email ownership is not verified at signup; use only an address you own. Password recovery requires SMTP settings. Do not use unverified signup for a public service. Verification codes expire after 10 minutes; old passwords are never sent by email.

## Google, YouTube and Apple

YouTube uses Google accounts. The YouTube option initiates the same Google sign-in; it does not request channel access, upload permissions, or other YouTube data.

Use a Supabase Auth project with the desired social provider configured. Follow the official guides:

- https://supabase.com/docs/guides/auth/social-sign-in/auth-google
- https://supabase.com/docs/guides/auth/social-sign-in/auth-apple
- https://supabase.com/docs/guides/auth/redirect-urls

Configure the provider-specific credentials in the Supabase dashboard. The providers require their own developer registration and approval where applicable. Apple setup may require paid developer membership. Enable only the providers you have configured.

Private environment variables:

- PEAKCUT_AUTH_URL: project URL (https://PROJECT.supabase.co)
- PEAKCUT_AUTH_KEY: project publishable or legacy anon key. Never use a service-role or secret admin key.
- PEAKCUT_AUTH_ORIGIN: exact HTTPS origin of the private PeakCut site (without a path or access key). In a default Codespace, the app derives the port-8765 origin if this variable is absent.
- PEAKCUT_SOCIAL_PROVIDERS: google,apple (or just google or apple, as configured)

In Supabase Auth URL configuration, allow exactly the PeakCut HTTPS origin followed by /api/account/oauth/callback. Register the Supabase callback URL shown by its dashboard at each identity provider. Do not include the private PeakCut access key in OAuth redirect URLs. Keep the project restricted to supported sign-in providers and enforce email verification. The account implementation refuses unverified provider identities and does not automatically link an existing email-password account to a social identity.

Reload/restart the Codespace so the environment variables are available, then run bash fix-and-start.sh. Unconfigured social providers are disabled in the interface. Configured providers can still fail if provider settings or callback routing are incorrect. Test signup, sign-in, recovery and sign-out privately before relying on them.

## Data and scope

Account records, password hashes, recovery secrets and session records are stored under jobs/accounts/ (ignored by Git). Do not commit or share that directory. A server restart keeps these records; deleting the Codespace can delete them. Use secure storage and backups if needed. Signing out of an account does not revoke the separate private studio access cookie. Before any public deployment, replace the single-user architecture with a professionally reviewed multi-tenant backend and appropriate privacy, security and retention controls.

## Private bug reports

Set PEAKCUT_SUPPORT_EMAIL as a private Codespaces secret containing the studio support inbox. Do not put a personal email address in the public HTML or repository. Configure the SMTP settings above with an authorized sender and restart the Codespace to load the secrets. The Report a problem form sends only the category and submitted description to this fixed inbox; it does not attach account information, video files or logs. Do not include sensitive information. Reports are rate limited. If delivery is unavailable, the interface displays an error rather than claiming success. Test delivery privately with a non-sensitive sample report. Keep the Codespace private.
