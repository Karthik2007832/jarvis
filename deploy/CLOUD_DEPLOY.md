# Deploying JARVIS + AgentRing 24/7 on a Cloud VPS

This setup runs **Caddy (automatic HTTPS)**, **AgentRing Relay**, **JARVIS FastAPI + APScheduler**, and **`agentring serve --ai`** together in Docker so your scheduled calls and phone connection work 24/7 even when your laptop is closed.

## 1. Provision an Ubuntu VPS
- **Recommended free/low-cost options:** Oracle Cloud Always Free (Ubuntu 22.04/24.04), Hetzner, DigitalOcean, or AWS EC2.
- In your VPS firewall / security group, open **TCP ports 80 and 443** (for Caddy HTTPS).

## 2. Install Docker on the VPS
```bash
curl -fsSL https://get.docker.com | sh
sudo usermod -aG docker $USER
```
(Log out and back in if needed.)

## 3. Copy `jarvis` and build `agentring/relay` on the VPS
Upload or `git clone` both `jarvis` and `agentring` side by side on the VPS (e.g. `~/jarvis` and `~/agentring`), and build the relay once:
```bash
cd ~/agentring/relay
npm install && npm run build
```

## 4. Configure `deploy/.env.cloud`
```bash
cd ~/jarvis
cp deploy/.env.cloud.example deploy/.env.cloud
```
Edit `deploy/.env.cloud`:
- Set `RELAY_DOMAIN=relay.<YOUR_VPS_IP>.sslip.io` and `JARVIS_DOMAIN=jarvis.<YOUR_VPS_IP>.sslip.io` (no domain purchase required — Caddy automatically gets Let's Encrypt HTTPS certificates).
- Fill in your `AGENTRING_API_KEY`, `GEMINI_API_KEY`, `JARVIS_API_TOKEN`, `API_SECRET_KEY`, and LiveKit Cloud credentials (`LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET`).

## 5. Start all services 24/7
```bash
docker compose -f deploy/docker-compose.cloud.yml --env-file deploy/.env.cloud up -d --build
```

## 6. Pair your phone once
```bash
docker compose -f deploy/docker-compose.cloud.yml --env-file deploy/.env.cloud exec agentring-daemon agentring pair
```
Scan the QR code in the AgentRing Android app. Your phone will now stay paired to `https://relay.<YOUR_VPS_IP>.sslip.io` permanently, and JARVIS will place scheduled calls 24/7 even when your laptop is off.

> **Optional (for ringing when the phone is locked/app closed):** Follow `agentring/docs/firebase.md` to add FCM push credentials to the relay container.
