"""Run from the project directory: python -m unittest discover -s tests -v"""
import json
import os
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET

from fastapi.testclient import TestClient
from twilio.request_validator import RequestValidator
from app.main import app

BASE = "https://test.invalid"

class IntakeTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, dict(PUBLIC_BASE_URL=BASE, TWILIO_AUTH_TOKEN="fixture",
            HUMAN_HANDOFF_NUMBER="+12025550123", LLM_MODEL="", LLM_BASE_URL=""))
        env.start()
        self.addCleanup(env.stop)
        self.client = self.enterContext(TestClient(app, base_url=BASE))

    def chat(self, text, sid="case"):
        r = self.client.post("/api/demo/chat", json={"text":text, "session_id":sid})
        r.raise_for_status()
        return r.json()

    def headers(self, path, data):
        return {"X-Twilio-Signature": RequestValidator("fixture").compute_signature(BASE+path, data)}

    def voice(self, path, data):
        r = self.client.post(path, data=data, headers=self.headers(path,data))
        r.raise_for_status()
        return ET.fromstring(r.text)

    def test_conditions(self):
        for n,(text,urgent) in enumerate([
            ("No smoke, fuel smell, or brake failure.", False),
            ("No smoke, and now I smell fuel.", True),
            ("No smoke but I can't steer.", True),
            ("My brake pedal went to the floor.", True),
            ("The brakes don’t work.", True),
            ("I smell fuel leaking near the car.", True),
            ("2018 Toyota Corolla shakes when idling. P0301.", False),
        ]):
            with self.subTest(text=text):
                case=self.chat(text,str(n))["case"]
                self.assertEqual(case["urgency"]=="urgent",urgent)
                self.assertEqual(case["human_handoff"],urgent)

    def test_correct_one_of_two_codes(self):
        self.chat("2018 Toyota Corolla, P zero three zero one and P0420")
        case=self.chat("Replace P0301 with P0302")["case"]
        self.assertEqual(case["dtc_codes"],["P0420","P0302"])
        self.assertIn("P zero three zero one",case["transcript"][0]["text"])

    def test_no_scanner(self):
        self.chat("2018 Toyota Corolla shakes when idling")
        reply=self.chat("No scanner")
        self.assertTrue(reply["case"]["scanner_unavailable"])
        self.assertIn("When", reply["reply"])

    def test_mixed_turn_priority(self):
        self.chat("2018 Toyota Corolla shakes at idle")
        case=self.chat("Now I smell fuel")["case"]
        self.assertIn("shakes",case["symptom"])
        self.assertEqual(case["urgent_report"],"Now I smell fuel")
        self.assertEqual(self.chat("Human please")["case"]["handoff_reason"],"urgent-safety")

    def test_voice_handoffs(self):
        self.assertEqual(self.voice("/twiml",{}).find("./Connect/ConversationRelay").get("url"),"wss://test.invalid/ws")
        for prompt,reason in [("Now I smell fuel","urgent-safety"),("A human please","human-request")]:
            with self.subTest(reason=reason), self.client.websocket_connect("/ws",headers=self.headers("/ws",{})) as ws:
                ws.send_json({"type":"setup","sessionId":reason})
                for turn in ("2018 Toyota Corolla shakes when idling. P0301.",prompt):
                    ws.send_json({"type":"prompt","voicePrompt":turn,"last":True})
                    self.assertEqual(ws.receive_json()["type"],"text")
                end=ws.receive_json()
                self.assertEqual(json.loads(end["handoffData"])["reason"],reason)
                number=self.voice("/handoff",{"HandoffData":end["handoffData"]}).find("Dial/Number")
                self.assertEqual(number.text,"+12025550123")
                url=urlsplit(number.get("url"))
                words=self.voice(url.path+"?"+url.query,{}).findtext("Say")
                self.assertIn("P0301",words)
                if reason=="urgent-safety":
                    self.assertIn(prompt,words)
                else:
                    self.assertNotIn("urgent",words.lower())
