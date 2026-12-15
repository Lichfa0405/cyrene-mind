"""No production repo, service, identity or approval is used by this suite."""

from __future__ import annotations

import json
import subprocess
import sys
import time
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from eval.supervisor_gate import (
    Record,
    _digest,
    fixture_gate,
    pending_gate,
    verify_fixture_gate,
)
from eval.supervisor_scratch import _inputs, _permits, _verify_reopen


class TestSupervisorGate(unittest.TestCase):
    inputs: tuple[Record, Record, Record]

    @classmethod
    def setUpClass(cls) -> None:
        with TemporaryDirectory() as temp:
            cls.inputs = _inputs(Path(temp) / "objects.git")

    def setUp(self) -> None:
        self.task, self.receipt, self.review = deepcopy(self.inputs)
        self.expires = int(time.time()) + 600
        self.approval = self.decide("approved")

    def decide(self, decision: str, actor: str = "fixture-owner") -> Record:
        return fixture_gate(
            self.task, self.receipt, self.review, actor=actor,
            decision=decision, expires_at=self.expires,
        )

    def relink(self) -> None:
        self.receipt["ticket_sha256"] = _digest(self.task)
        self.review["receipt_sha256"] = _digest(self.receipt)

    def permits(self, gate: Record) -> bool:
        return _permits(self.task, self.receipt, self.review, gate)

    def test_review_is_not_authorization_and_does_not_alias_mutable_evidence(self) -> None:
        card = pending_gate(self.task, self.receipt, self.review)
        self.assertTrue(card["ok"])
        self.assertFalse(card["authorized"] or card["applied"] or card["release_ready"])
        self.assertIsNone(card["actor"])
        self.assertIsNone(card["target"])
        self.assertFalse(self.permits(card))
        self.assertEqual(card["rollback_point"], self.task["base_sha"])
        self.assertEqual(card["review_sha256"], _digest(self.review))
        self.receipt["checks"][0]["name"] = "different"
        self.assertNotEqual(card["checks"], self.receipt["checks"])
        with self.assertRaises(ValueError):
            pending_gate(self.task, self.receipt, self.review)
        self.relink()
        new_card = pending_gate(self.task, self.receipt, self.review)
        self.assertNotEqual(new_card["fingerprint"], card["fingerprint"])

    def test_refusal_cannot_be_used_as_or_flipped_to_approval(self) -> None:
        gate = self.decide("refused")
        self.assertTrue(verify_fixture_gate(self.task, self.receipt, self.review, gate))
        self.assertFalse(self.permits(gate))
        self.assertFalse(self.permits({**gate, "decision": "approved"}))
        self.assertFalse(self.permits({}))

    def test_expiry_inclusive(self) -> None:
        with patch("eval.supervisor_gate.time.time", return_value=self.expires - 1):
            self.assertTrue(self.permits(self.approval))
        with patch("eval.supervisor_gate.time.time", return_value=self.expires):
            self.assertFalse(self.permits(self.approval))
            with self.assertRaises(ValueError):
                self.decide("approved")

    def test_stale_after_any_change_even_if_receipt_links_were_recomputed(self) -> None:
        for target, field, value in (
            ("task", "allowed_files", ["fixture.txt", "extra.txt"]),
            ("task", "limits", ["different"]),
            ("receipt", "head_sha", "c" * 40),
            ("receipt", "patch_sha256", "a" * 64),
            ("receipt", "log_sha256", "b" * 64),
            ("receipt", "checks", [{"name": "different", "exit_code": 0}]),
            ("receipt", "claim_id", "fixture-another"),
            ("review", "reviewer_id", "different"),
            ("review", "evidence_sha256", "f" * 64),
            ("review", "reasons", ["different"]),
        ):
            with self.subTest(field=field):
                self.task, self.receipt, self.review = deepcopy(self.inputs)
                getattr(self, target)[field] = value
                self.relink()
                self.assertTrue(self.permits(self.decide("approved")))
                self.assertFalse(self.permits(self.approval))
        self.task, self.receipt, self.review = deepcopy(self.inputs)
        self.task["base_sha"] = self.receipt["base_sha"] = "b" * 40
        self.relink()
        self.assertFalse(self.permits(self.approval))

    def test_tamper_and_extra_fields(self) -> None:
        for field, value in (
            ("actor", "someone-else"),
            ("rollback_point", self.receipt["head_sha"]),
            ("target", "other"),
            ("version", True),
            ("fixture", 1),
            ("expires_at", self.expires + 1),
            ("fingerprint", "e" * 64),
            ("authorized", True),
        ):
            with self.subTest(field=field):
                self.assertFalse(self.permits({**self.approval, field: value}))

    def test_no_real_or_manual_gate_even_for_positive_review(self) -> None:
        for obj in (self.task, self.receipt, self.review):
            obj["task_id"] = "cyrene-supervised-scorer-01"
        self.relink()
        card = pending_gate(self.task, self.receipt, self.review)
        self.assertFalse(card["authorized"])
        with self.assertRaises(ValueError):
            self.decide("approved")
        self.task, self.receipt, self.review = deepcopy(self.inputs)
        self.receipt["claim_id"] = "manual-import"
        self.relink()
        with self.assertRaises(ValueError):
            self.decide("approved")

    def test_fail_closed_for_unknown_target_or_conflated_roles(self) -> None:
        for actor in ("", "  ", self.receipt["executor_id"], self.review["reviewer_id"].upper()):
            with self.assertRaises(ValueError):
                self.decide("approved", actor)
        with self.assertRaises(ValueError):
            fixture_gate(
                self.task, self.receipt, self.review, actor="fixture-owner",
                decision="approved", expires_at=self.expires, target="other",
            )
        self.review["reviewer_id"] = self.receipt["executor_id"]
        with self.assertRaises(ValueError):
            self.decide("approved")

    def test_negative_receipts_can_be_reported_but_never_promoted(self) -> None:
        self.receipt["head_sha"] = self.task["base_sha"]
        self.receipt["changed_files"] = []
        self.review["decision"] = "no_go"
        self.relink()
        self.assertFalse(pending_gate(self.task, self.receipt, self.review)["authorized"])
        with self.assertRaises(ValueError):
            self.decide("approved")
        self.receipt.update(
            head_sha=None, patch_sha256=None, log_sha256=None, status="failed",
            checks=[], claim_id="manual-failure",
        )
        self.review["decision"] = "hold"
        self.relink()
        self.assertFalse(pending_gate(self.task, self.receipt, self.review)["authorized"])
        with self.assertRaises(ValueError):
            self.decide("approved")
        self.review["decision"] = "approval_pending"
        with self.assertRaises(ValueError):
            pending_gate(self.task, self.receipt, self.review)

    def test_missing_or_unsafe_evidence(self) -> None:
        for field, value in (
            ("changed_files", ["extra.txt"]),
            ("changed_files", ["fixture.txt", "fixture.txt"]),
            ("changed_files", ["../fixture.txt"]),
            ("status", "failed"),
            ("checks", []),
            ("checks", [{"name": "test", "exit_code": False}]),
            ("checks", [{"name": "test", "exit_code": 1}]),
            ("patch_sha256", "0" * 64),
            ("log_sha256", None),
            ("head_sha", "short"),
            ("version", True),
        ):
            with self.subTest(field=field):
                self.task, self.receipt, self.review = deepcopy(self.inputs)
                self.receipt[field] = value
                self.relink()
                with self.assertRaises(ValueError):
                    self.decide("approved")

    def test_cli_isolated_trial_and_tampered_restart(self) -> None:
        cmd = [sys.executable, "-B", "-m", "eval.supervisor_gate", "--demo"]
        root = Path(__file__).resolve().parents[1]
        proc = subprocess.run(cmd, cwd=root, capture_output=True, check=True, timeout=60)
        demo = json.loads(proc.stdout)
        self.assertTrue(demo["ok"] and demo["fixture"] and all(demo["checks"].values()))
        self.assertFalse(demo["authorized"] or demo["release_ready"] or demo["active_trial"])
        self.assertEqual(demo["refusal"]["decision"], "refused")
        self.assertNotEqual(demo["refusal"]["task_id"], demo["gate"]["task_id"])
        events = demo["events"]
        self.assertEqual(
            [e["stage"] for e in events], ["baseline", "trial", "paused", "rolled_back"]
        )
        self.assertEqual(events[0]["revision"], demo["restored_revision"])
        self.assertEqual(events[-1]["revision"], events[0]["revision"])
        self.assertNotEqual(events[1]["revision"], events[0]["revision"])
        self.assertEqual(events[1]["revision"], events[2]["revision"])
        self.assertNotIn(demo["unapproved_revision"], {event["revision"] for event in events})
        self.assertEqual(events[-1]["payload_sha256"], events[0]["payload_sha256"])
        with TemporaryDirectory() as directory:
            scratch = Path(directory)
            active, journal = scratch / "active.txt", scratch / "journal.jsonl"
            active.write_bytes(b"synthetic baseline\n")
            data = b"".join(json.dumps(e, sort_keys=True).encode() + b"\n" for e in events)
            journal.write_bytes(data)
            args = (scratch, demo["gate"], events[0]["revision"], events[1]["revision"])
            self.assertEqual(_verify_reopen(*args), events)
            journal.write_bytes(data[:-1])
            with self.assertRaises(subprocess.CalledProcessError):
                _verify_reopen(*args)
            journal.write_bytes(data)
            active.write_bytes(b"synthetic candidate\n")
            with self.assertRaises(subprocess.CalledProcessError):
                _verify_reopen(*args)
        invalid = subprocess.run(
            [*cmd, "--repo", "."], cwd=root, capture_output=True, timeout=15, check=False
        )
        self.assertEqual(invalid.returncode, 2)
        self.assertFalse(invalid.stdout)
