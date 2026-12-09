"""Safe, lightweight vehicle service intake and escalation helpers."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any


URGENT_PATTERNS = (
    re.compile(r"\b(brake failure|(?:brakes? (?:do not|don't) work)|brake pedal (?:goes|went) to the floor|brakes? (?:failed|not working|aren't working|gone)|no brakes)\b", re.I),
    re.compile(r"\b(steering (?:failed|locked|not working|isn't working)|cannot steer|can't steer|lost steering)\b", re.I),
    re.compile(
        r"\b(smoke|burning smell|(?:smell|smells|smelled|smelling)(?:\s+like)?\s+(?:gas|fuel)|"
        r"fuel\s+(?:smell|odor|odour|leak(?:ing)?)|(?:leak(?:ing)?\s+)?fuel\s+leak|"
        r"leaking\s+fuel|fire|flames)\b",
        re.I,
    ),
    re.compile(r"\b(airbag deployed|airbag warning after crash|crash|collision|accident)\b", re.I),
    re.compile(r"\b(vehicle (?:is )?stuck on railway|on railway tracks)\b", re.I),
)

DTC_PATTERN = re.compile(r"\b([PBCU][0-9A-Fa-f]{4})\b", re.I)
HUMAN_REQUEST_PATTERN = re.compile(r"\b(human|real person|service advisor|service technician|talk to someone|talk to a person)\b", re.I)
SPOKEN_DTC_PATTERN = re.compile(
    r"\b([PBCU])\s+(zero|oh|o|one|two|three|four|five|six|seven|eight|nine)"
    r"(?:\s+(?:zero|oh|o|one|two|three|four|five|six|seven|eight|nine)){3}\b",
    re.I,
)
SPOKEN_DIGITS = {"zero": "0", "oh": "0", "o": "0", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9"}
VEHICLE_PATTERN = re.compile(
    r"\b(?:(?P<year>(?:19|20)\d{2})\s+)?(?P<make>toyota|honda|jcb|volvo|bmw|tata|mahindra|maruti|hyundai|ford|kia|mg)\s+(?P<model>[a-z0-9-]+)",
    re.I,
)
SYMPTOM_PATTERN = re.compile(r"\b(shak(?:e|es|ing)|stall(?:s|ed|ing)?|won't start|not starting|warning light|check engine|overheat(?:ing)?|noise|vibrat(?:e|es|ing)|smoke|leak|brake|steer|power loss|limp mode|fault code)\b", re.I)

SAFE_STOP_MESSAGE = (
    "This may involve an immediate safety risk. If you are driving, move to a safe "
    "place only if you can do so safely, switch on hazard lights, and contact local "
    "emergency or roadside assistance. I will flag this for a human service advisor."
)


@dataclass
class IntakeSession:
    session_id: str
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    vehicle: str = ""
    symptom: str = ""
    dtc_codes: list[str] = field(default_factory=list)
    urgency: str = "routine"
    urgent_report: str = ""
    scanner_unavailable: bool = False
    safety_flags: list[str] = field(default_factory=list)
    handoff_reason: str = ""
    transcript: list[dict[str, str]] = field(default_factory=list)
    next_question: int = 0
    human_handoff: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def detect_urgent_risk(text: str) -> str | None:
    for pattern in URGENT_PATTERNS:
        for match in pattern.finditer(text):
            # Only extend a denial through an enumerated list of hazard nouns.
            # A new subject or verb ("and now I see smoke") starts a new report.
            prefix = text[:match.start()].replace("’", "'")
            denial = re.search(
                r"\b(?:no|without|no sign of|do not see|don't see|do not smell|don't smell|"
                r"do not|don't|cannot see|can't see)\s+"
                r"(?:(?:smoke|fire|flames|fuel smell|fuel leak|brake failure)"
                r"(?:\s*,\s*(?:(?:and|or)\s+)?|\s+(?:and|or)\s+))*$",
                prefix, re.I,
            )
            if denial:
                continue
            return match.group(0)
    return None


def update_intake(session: IntakeSession, text: str) -> None:
    """Extract only caller-provided intake facts; never infer a repair diagnosis."""
    clean = text.strip()
    if not clean:
        return

    normalized_text = SPOKEN_DTC_PATTERN.sub(
        lambda match: match.group(1).upper() + "".join(SPOKEN_DIGITS.get(part.lower(), part) for part in match.group(0).split()[1:]),
        clean,
    )
    codes = [code.upper() for code in DTC_PATTERN.findall(normalized_text)]
    correction = re.search(r"\b(?:replace|change)\s+([PBCU][0-9A-F]{4})\s+(?:with|to)\s+([PBCU][0-9A-F]{4})\b", normalized_text, re.I)
    if correction:
        old, new = (code.upper() for code in correction.groups())
        session.dtc_codes = [code for code in session.dtc_codes if code != old]
        codes = [code for code in codes if code != old or code == new]
    if re.search(r"\b(?:no scanner|no scan tool|no code reader|no codes?|don't have a scanner)\b", clean, re.I):
        session.scanner_unavailable = True
    session.dtc_codes = list(dict.fromkeys([*session.dtc_codes, *codes]))

    risk = detect_urgent_risk(clean.replace("’", "'"))
    if risk:
        session.urgent_report = clean[:280]
        session.urgency = "urgent"
        session.human_handoff = True
        session.handoff_reason = "urgent-safety"
        session.safety_flags = list(dict.fromkeys([*session.safety_flags, risk.lower()]))
    elif not session.urgent_report and HUMAN_REQUEST_PATTERN.search(clean):
        session.human_handoff = True
        session.handoff_reason = "human-request"

    vehicle_match = VEHICLE_PATTERN.search(clean)
    if not session.vehicle and vehicle_match:
        year = f"{vehicle_match.group('year')} " if vehicle_match.group("year") else ""
        session.vehicle = f"{year}{vehicle_match.group('make').title()} {vehicle_match.group('model')}"
    if not session.symptom and (risk or SYMPTOM_PATTERN.search(clean) or codes) and len(clean) >= 5:
        session.symptom = clean[:280]

    caller_turn = {"role": "caller", "text": clean[:1000]}
    if not session.transcript or session.transcript[-1] != caller_turn:
        session.transcript.append(caller_turn)


def deterministic_reply(session: IntakeSession, text: str) -> str:
    """Fallback demo conversation used when no LLM endpoint is configured."""
    update_intake(session, text)
    if session.handoff_reason == "urgent-safety":
        return SAFE_STOP_MESSAGE
    if session.handoff_reason == "human-request":
        return "I will try to connect you to a human service advisor now."

    session.next_question += 1
    if session.next_question == 1 and not session.vehicle:
        return "I can help create a clear service case. What is the vehicle make, model, and year?"
    if session.next_question <= 2 and not session.symptom:
        return "Thanks. What is the main symptom, and when did it begin? Please mention any warning lights."
    if session.scanner_unavailable and not session.dtc_codes:
        return "I’ve recorded that no code was supplied. When did you first notice the issue?"
    if not session.dtc_codes:
        return "Do you have a diagnostic trouble code from a scan? If yes, please read it exactly, for example P zero three zero one."
    return "I have the details for the service team. I will not guess at a repair over the phone. Is there anything else about when the issue occurs that the technician should know?"


def make_system_prompt() -> str:
    return """You are AutoCall Assist, a concise automotive service-intake assistant for callers and field service teams.

Your job is to gather facts for a human technician, not diagnose or prescribe repairs.
Ask one short question at a time. Capture vehicle make/model/year, symptoms and when they began, warning lights, and exact diagnostic trouble codes (DTCs).
Never invent a diagnosis, fault code, repair, recall, or safety claim. Do not give instructions to work on brakes, steering, airbags, high-voltage systems, fuel systems, or a moving vehicle.
If the caller reports brake failure, loss of steering, smoke/fire/burning smell, fuel leak, crash/airbag deployment, or another immediate danger: stop ordinary intake, tell them to move to safety only if they can do so safely, contact local emergency or roadside help, and mark for immediate human handoff.
Do not ask for payment data, passwords, or unnecessary personal information. Keep responses under 45 words and use simple spoken language. Confirm any captured DTC exactly before adding it to the case."""
