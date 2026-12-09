# AutoCall Assist

AutoCall Assist is a voice-first service-intake prototype for the Twilio Voice AI Hackathon. It turns a caller's report into a structured case for a human service advisor, detects a small set of urgent risk phrases, and avoids remote repair diagnosis.

## What is included

- A responsive text demo for the intake flow and case summary.
- A Twilio Conversation Relay webhook (`POST /twiml`) and WebSocket (`/ws`).
- A Twilio Connect action that can transfer a call to a configured human number and whisper the captured summary to the advisor.
- Optional OpenAI-compatible chat-completions endpoint configuration. Without it, the app uses a deterministic fallback for local demos.
- In-memory call cases only. No transcript database or call recording is configured.
- Safety-oriented prompt and escalation boundaries.

## Run locally

Use Python 3.11 or later.

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env       # Windows: copy .env.example .env
uvicorn app.main:app --reload --port 8000
```

Open `http://127.0.0.1:8000` to use the text demo. The built-in fallback works without API credentials.

## Run with Docker

Copy `.env.example` to `.env`, set the values you need, and run:

```bash
docker compose up --build
```

The application image contains only the web app. It can call an external OpenAI-compatible AI endpoint configured by `LLM_BASE_URL` and `LLM_MODEL`; add `LLM_API_KEY` when the provider requires authentication. Credentials stay in `.env` and are not copied into the image. This also allows a separately hosted or network-attached model container to serve the endpoint. The deterministic fallback remains available when the endpoint URL or model is unset.

## Connect a real Twilio number

1. Create a Twilio account and a voice-capable number. Complete Twilio Conversation Relay onboarding and accept its AI/ML feature terms; confirm availability for the account and region.
2. Expose the local server using a secure public HTTPS tunnel or deploy it to a host that supports WebSockets.
3. Set `PUBLIC_BASE_URL` in `.env` to the public HTTPS URL (no trailing slash). Set `TWILIO_AUTH_TOKEN` and `TWILIO_ACCOUNT_SID` for request-signature validation before public use.
4. Set `HUMAN_HANDOFF_NUMBER` to the authorized service advisor number in E.164 format if live transfer is required.
5. In the Twilio number's voice configuration, set the incoming-call webhook to `https://YOUR_PUBLIC_HOST/twiml` using HTTP POST.
6. Call the Twilio number. Conversation Relay connects to `wss://YOUR_PUBLIC_HOST/ws`.

For an AI-backed conversation, configure an authorized OpenAI-compatible streaming chat-completions endpoint in `.env`:

```dotenv
LLM_BASE_URL=https://provider.example/v1
LLM_API_KEY=your-provider-key
LLM_MODEL=your-model-name
```

Keep `.env` private and never commit API keys. `LLM_API_KEY` may be blank for a trusted local endpoint that does not use authentication. The model integration is optional for the local demo, but a real hackathon submission should demonstrate the chosen AI provider working in the live call.

## Conversation Relay behavior

- `setup` creates a temporary case keyed by the Twilio session ID.
- Final `prompt` messages are sent through the configured model or local fallback.
- `interrupt` events are accepted so callers can barge in; the next caller turn continues the intake.
- Urgent phrases set `urgency=urgent`, preserve the caller phrase as a safety flag, and produce a safety response plus human handoff marker.
- With `HUMAN_HANDOFF_NUMBER` configured, urgent reports and caller requests for a human end the AI session, route the call to that number, and whisper a short case summary to the advisor.
- Cases remain in memory until the server restarts. Add an authenticated, privacy-reviewed case store before production deployment.

## Demo path

1. Share a vehicle issue, such as “My 2020 Toyota Corolla shows P0301 and the engine shakes.”
2. Show the captured issue and DTC in the case panel.
3. Start a new case and say “I smell fuel and see smoke.”
4. Show the urgent priority, safety flag, and handoff message.
5. Call out the non-diagnostic boundary and how a human advisor receives the summary.

For the contest, the live call, human transfer, and provider-backed AI path still need to be configured and demonstrated using the entrant's Twilio account and authorized AI endpoint. Do not claim those paths work until a real call confirms them.

## Before public release

- Configure Twilio request-signature validation and HTTPS/WSS.
- Add authenticated access controls for any case dashboard.
- Review model-provider retention and regional processing terms.
- Test transcription behavior for accents and noisy workshop environments.
- Verify all DTCs and safety flags against real test conversations; do not present the phrase matcher as complete safety coverage.
- Add a secure case persistence and human escalation destination only after deciding what caller data is needed.

## Contest submission checklist

- Publish this repository with its MIT license after the entrant reviews the code and rules.
- Provide a public call number or an outbound-call trigger for judges.
- Record a public YouTube demo shorter than three minutes that shows a live call early.
- Include repository setup instructions and a concise architecture diagram in the Devpost entry.
- Confirm the current official deadline and rules on the [Twilio Voice AI Hackathon page](https://twilio.devpost.com/).

## Demo: a case changes during the call

Send these three turns in one session:
1. "My 2018 Toyota Corolla shakes at idle. P zero three zero one and P0420."
2. "Replace P0301 with P0302." The case should show P0420 and P0302. The original transcript remains available in the case data.
3. "No smoke, and now I smell fuel." The case should keep the initial symptom, show the latest urgent report, and flag the case for a human. The advisor whisper uses the new urgent report.

Reset and try "A human please" for a routine transfer. If a caller reports "No scanner" after supplying a symptom, the deterministic demo continues without requesting a code again on that turn. The English phrase rules cover specific examples and require human review.

To run the offline tests with the packaged Docker configuration from the extracted project directory:
```powershell
docker compose run --rm --no-deps -v "${PWD}/tests:/app/tests:ro" autocall-assist python -m unittest discover -s tests -v
```
The test client exercises the HTTP and WebSocket routes in process, with a fictional advisor number, without placing calls.
