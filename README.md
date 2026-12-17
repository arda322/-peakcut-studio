# Clipify Video Editor — Stable

Start your existing Codespace. In a new terminal, run:

```bash
cd /workspaces/-peakcut-studio && git pull --ff-only origin main && bash fix-and-start.sh
```

The repair checks Python dependencies and the real Whisper audio decoder, then starts the private server on port 8765. Open the complete HTTPS link printed after `PEAKCUT STABLE SERVER READY`. Keep its key private. The private link opens the animated Clipify homepage. Select **Start editing** to open the existing editor at `/editor`; its interface must say `STABLE · CAPTION FIX + CHUNK UPLOAD`. The homepage's memberships are proposed, and checkout is not enabled. The first caption job downloads its selected Whisper model; the website does not wait for that download to start. Start with one 720p clip and Tiny Whisper. Use videos you own or have permission to edit. YouTube retrieval and replay metadata may be unavailable; use the original authorized video upload instead. Files up to 2 GB are uploaded in chunks, subject to storage and forwarding limits.

Save your clips before restarting. Stop your Codespace when finished to conserve included usage. Do not enable paid usage without permission from the account's responsible adult. Keep the forwarded port private and do not commit videos or credentials.
