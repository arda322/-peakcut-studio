# Clipify full-editor production preparation

This branch is a staged security upgrade, not a deployable public video processing service. `main` and its private editor are unchanged. The static preview remains the only supported public deployment. Keep port 8765 private.

## Completed in this branch
- New email/password registrations require a valid, single-use, short-lived email signup code; the editor displays this flow. Existing development accounts must not be imported as verified accounts.
- Cross-origin browser POSTs are rejected in LAN mode unless their exact origin is configured. Connections have an inactivity timeout.
- Source media preflight checks file size (512 MiB), video length (30 minutes), dimensions (up to 4K), frame rate, and format; the editor uses a local-file-only FFmpeg protocol/format allowlist for source inputs. These checks are not a sandbox.
- Real MP4, oversize-file and non-video playlist tests passed (`python3 -m unittest -v test_media_safety`).
- Existing demo checkout remains unchanged; no real payments or payment credentials are accepted.
- `python3 -m unittest -v test_signup_verification` tests the isolated signup flow using mocked delivery, including missing/wrong/reused code rejection. Python and extracted inline JavaScript syntax checks passed locally.

## Remaining public release blockers
- Configure and test actual transactional email delivery without putting credentials in Git. Confirm domain and account ownership; use fresh production account storage. Keep the GitHub repository private.
- Implement the public server mode with HTTPS-only account sessions and no shared URL access key; use a bounded production HTTP server and strict request validation. Do not simply expose the development server.
- Complete upload-abuse protections, isolate FFmpeg/Whisper workers, enforce output disk, CPU and job quotas; use durable job state and retention/deletion. Source validation alone is not sufficient to safely process untrusted media.
- Configure durable data storage, backups, monitoring, privacy information and a measured capacity plan. Run integration/load and malicious-input tests.
- Prepare a production container and Render configuration after these requirements are met. Do not provision paid hosting without approval. Verify HTTPS and the custom domain; don't point it at Codespaces.

This is only the first development stage. Do not merge or deploy the branch as a full public editor until the remaining release blockers have been resolved and tested.
