# Free ($0/month) Cloud Deployment Guide — Project ASCEND 2

Project ASCEND 2 includes built-in password login protection (`ASCEND_AUTH_USER` / `ASCEND_AUTH_PASSWORD`), an optional in-process hourly research loop (`ASCEND_AUTO_REFRESH=1`), and a lean `Dockerfile` so you can host a live HTTPS link accessible from any browser without keeping your home PC turned on.

> **Security & PII Rule:** Never commit personal email, phone numbers, passwords, or API keys to Git. Enter them ONLY in your cloud host's Environment Variables panel (or server-local `keys/ascend.env`).

---

## Option A — Fastest Free Link (2 Minutes, No Credit Card): Render Free Blueprint

Best if you want a live HTTPS URL right now with zero server setup.

1. Open Render's Blueprint deploy link for this repository:  
   `https://render.com/deploy?repo=https://github.com/filmandmm/projectascend2`
2. Sign in to Render with GitHub and click **Apply** (it reads `render.yaml` automatically with `plan: free`).
3. Wait ~2–3 minutes for the Docker build to finish. Render gives you a live HTTPS URL like:  
   `https://projectascend2.onrender.com`
4. In Render Dashboard -> **projectascend2** -> **Environment**:
   - View or change `ASCEND_AUTH_PASSWORD` (default username is `admin`).
   - Optionally add `ASCEND_CANDIDATE_EMAIL`, `ASCEND_CANDIDATE_PHONE`, `GEMINI_API_KEY`, `GROQ_API_KEY`, `USAJOBS_API_KEY`, `USAJOBS_EMAIL`, and `JOOBLE_API_KEY`.
5. Open your Render URL in any browser and sign in! On a fresh start, `ASCEND_AUTO_REFRESH=1` automatically runs an initial job sync in the background within a few seconds of boot.

**Render Free Tier Caveats (Important):**
- Sleeps after 15 minutes of inactivity (~30–50s cold wake-up on next visit).
- Ephemeral disk: SQLite resets when the container redeploys or spins down (the app automatically re-syncs fresh postings on startup, but tracked application history won't persist across sleeps on Render Free).

---

## Option B — True 24/7 Always-On + Permanent SQLite Disk ($0/month Forever): Always-Free Linux VM

Best if you want **zero sleep**, **permanent SQLite storage** (applications, dismissals, taste learning, calibration labels), and **automatic Let's Encrypt HTTPS** at $0/month forever.

Works on either:
- **Oracle Cloud Always Free** (Ubuntu VM — ARM Ampere A1 or AMD Micro, up to 200 GB persistent boot volume)
- **Google Cloud Always Free** (`e2-micro` in `us-west1`, `us-central1`, or `us-east1`, 30 GB persistent standard disk)

### Steps
1. Create a free Ubuntu 22.04/24.04 VM and open inbound firewall ports **80** and **443** (TCP).
2. SSH into your VM and run one command:
   ```bash
   curl -fsSL https://raw.githubusercontent.com/filmandmm/projectascend2/main/deploy/cloud/setup_free_vps.sh | bash
   ```
3. The script installs Docker, clones the repo, generates a strong login password in `keys/ascend.env`, launches ASCEND 2 + Caddy HTTPS, and prints your permanent live URL:
   ```text
   https://<your-vm-ip>.sslip.io
   ```
4. To add your optional candidate contact info or free-tier API keys later, edit `~/projectascend2/keys/ascend.env` on the VM and restart:
   ```bash
   cd ~/projectascend2/deploy/cloud && sudo docker compose restart ascend2
   ```
