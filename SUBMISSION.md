# Twilio Voice AI Hackathon — Entry Draft

## Project

**AutoCall Assist — Voice service intake with safe human escalation**

## Track

**Track 1: The Voice AI Agent**

## Short description

AutoCall Assist turns a vehicle service call into a concise, structured case. It asks for the vehicle, reported symptoms, warning lights, and diagnostic trouble codes, then routes urgent safety reports or caller requests to a human service advisor. The agent does not diagnose faults or prescribe repairs.

## Problem

Service teams often receive incomplete, inconsistent symptom descriptions by phone. A caller may not know which details matter, while workshop staff need the vehicle, symptom, warning-light, and DTC information before they can respond. A generic phone bot can make the experience slower and may overstate what it knows.

## Solution

AutoCall Assist uses Twilio Conversation Relay for real-time speech transcription and speech playback. An AI assistant asks one concise intake question at a time and records only caller-reported facts. A small deterministic safety layer detects configured urgent phrases, stops routine intake, and can transfer the call to a human advisor with a whispered case summary. It never tells the caller how to repair safety-critical vehicle systems.

## What the prototype demonstrates

- A working text demo with a structured service-case panel.
- A Twilio TwiML endpoint and Conversation Relay WebSocket endpoint.
- An optional external OpenAI-compatible model endpoint, with a local deterministic fallback for development.
- Detection of common DTC formats, including spoken digit forms such as “P zero three zero one.”
- Urgent-case handling and human transfer when a destination number is configured.
- Docker packaging without embedding provider credentials in the image.

## Why it is different

The agent is designed around a bounded job: collect a reliable service intake, surface the caller's exact words, and escalate when appropriate. It separates caller-provided evidence from model-generated language, keeps calculations and safety triggers outside the model, and gives the human advisor a short spoken handoff summary.

## Human impact and safety

The system avoids repair advice, does not infer a fault from a DTC, and does not claim that phrase matching covers every hazard. It asks callers to seek local emergency or roadside help for immediate danger. The human advisor remains responsible for diagnosis and service decisions.

## Architecture

```mermaid
flowchart LR
  Caller --> Twilio["Twilio Voice + Conversation Relay"]
  Twilio --> App["FastAPI voice agent"]
  App --> Model["External AI endpoint"]
  App --> Safety["Safety and intake rules"]
  Safety --> Handoff["Human advisor transfer"]
```

## Demo plan

1. Start with a live phone call and show the agent asking for the vehicle and symptom.
2. Provide a sample DTC and show the case summary.
3. Make a separate call and report smoke, fuel smell, brake failure, or another configured urgent phrase.
4. Show the safety response and the human advisor receiving a whispered case summary.
5. Close by showing the public repository and noting the model's limits.

## Submission facts to confirm before publishing

- Twilio number can receive calls and Conversation Relay is enabled for the account.
- The live call and handoff work with the deployed HTTPS/WSS application.
- AI endpoint configuration is authorized and responsive during the demo.
- Public source repository includes the final code, license, and reproducible setup steps.
- Public YouTube demo is shorter than three minutes and shows the live call in its opening seconds.
- Entrant has reviewed the current official rules, code, privacy implications, and any required AI-assistance disclosure.
- The entrant has validated the prototype and personally contributed domain decisions, evaluation examples, and the final demonstration.

**Do not submit this draft as evidence of tests, customer outcomes, or a completed live deployment. Fill in only facts demonstrated by the final build.**
