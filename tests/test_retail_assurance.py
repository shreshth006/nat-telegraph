"""Unit tests for the retailer service-assurance agent."""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from unittest.mock import MagicMock, patch

from nat_telegraph.retail_assurance import (
    assess_endpoint,
    cert_days_remaining,
    render_markdown,
    run_cycles,
    run_probe,
    send_webhook_alert,
)


def _mock_answer(
    miner_id: str,
    result: dict | None,
    usable: bool = True,
    receipt_hash: str = "0xabc123",
    cost_usd: float = 0.01,
) -> dict:
    return {
        "ok": True,
        "miner_id": miner_id,
        "miner_name": f"Miner {miner_id}",
        "related_party": miner_id == "20260828",
        "usable": usable,
        "problem": None if usable else "unusable",
        "result": result,
        "receipt": {"receipt_hash": receipt_hash},
        "cost_usd": cost_usd,
        "duration_ms": 250,
    }


def test_cert_days_remaining_from_int_and_iso():
    now = dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc)
    assert cert_days_remaining({"days_remaining": 14}) == 14
    assert cert_days_remaining({"valid_to": "2026-12-20T00:00:00Z"}, now=now) == 19
    assert cert_days_remaining({"not_after": "2026-11-20T00:00:00Z"}, now=now) == -11
    assert cert_days_remaining(None) is None


def test_confirmed_failure_writes_incident():
    client = MagicMock()
    client.spent_usd = 0.05
    # 4 primary checks: uptime healthy, api_health healthy, tls EXPIRED (down), dns healthy
    # + 1 second opinion for tls confirming failure
    client.ask.side_effect = [
        _mock_answer("101", {"up": True}, receipt_hash="0x01"),
        _mock_answer("101", {"healthy": True}, receipt_hash="0x02"),
        _mock_answer("101", {"certificate_valid": False, "days_remaining": -5}, receipt_hash="0x03"),
        _mock_answer("20260828", {"certificate_valid": False, "days_remaining": -5}, receipt_hash="0x04"),
        _mock_answer("101", {"has_record": True}, receipt_hash="0x05"),
    ]

    ep = {
        "retailer": "Walmart",
        "domain": "expired.badssl.com",
        "url": "https://expired.badssl.com",
        "health_url": "https://expired.badssl.com",
    }
    res = assess_endpoint(client, ep, fallback_miners=["20260828"], pause_s=0)
    assert len(res["incidents"]) == 1
    assert res["incidents"][0]["type"] == "confirmed_failure"
    assert res["incidents"][0]["primary_receipt"] == "0x03"
    assert res["incidents"][0]["second_receipt"] == "0x04"
    assert len(res["false_alarms"]) == 0


def test_false_alarm_caught_by_second_opinion_writes_no_incident():
    client = MagicMock()
    client.spent_usd = 0.05
    # Primary uptime says down=True, second opinion says up=True -> false alarm!
    client.ask.side_effect = [
        _mock_answer("999", {"up": False}, receipt_hash="0x11"),
        _mock_answer("20260828", {"up": True}, receipt_hash="0x12"),
        _mock_answer("101", {"healthy": True}, receipt_hash="0x13"),
        _mock_answer("101", {"certificate_valid": True, "days_remaining": 120}, receipt_hash="0x14"),
        _mock_answer("101", {"has_record": True}, receipt_hash="0x15"),
    ]

    ep = {
        "retailer": "CVS",
        "domain": "www.cvs.com",
        "url": "https://www.cvs.com",
        "health_url": "https://www.cvs.com/robots.txt",
    }
    res = assess_endpoint(client, ep, fallback_miners=["20260828"], pause_s=0)
    assert len(res["incidents"]) == 0
    assert len(res["false_alarms"]) == 1
    assert res["false_alarms"][0]["check"] == "uptime"
    assert res["false_alarms"][0]["second_receipt"] == "0x12"


def test_predictive_30_day_cert_expiry_flagged(tmp_path: Path):
    client = MagicMock()
    client.spent_usd = 0.05
    client.ask.side_effect = [
        _mock_answer("101", {"up": True}, receipt_hash="0x21"),
        _mock_answer("101", {"healthy": True}, receipt_hash="0x22"),
        _mock_answer("101", {"certificate_valid": True, "days_remaining": 18}, receipt_hash="0x23"),
        _mock_answer("20260828", {"certificate_valid": True, "days_remaining": 18}, receipt_hash="0x24"),
        _mock_answer("101", {"has_record": True}, receipt_hash="0x25"),
    ]

    inc_file = tmp_path / "incidents.jsonl"
    ep = {
        "retailer": "Walmart",
        "domain": "www.walmart.com",
        "url": "https://www.walmart.com",
        "health_url": "https://www.walmart.com/robots.txt",
    }
    report = run_cycles(
        client,
        endpoints=[ep],
        fallback_miners=["20260828"],
        cycles=1,
        incidents_path=str(inc_file),
        cycle_delay_s=0,
    )
    assert len(report["expiring_certificates"]) == 1
    assert report["expiring_certificates"][0]["days_remaining"] == 18
    assert inc_file.exists()
    logged = json.loads(inc_file.read_text().strip())
    assert logged["type"] == "tls_expiring_soon"
    md = render_markdown(report)
    assert "expiring_soon" in md


def test_run_probe_uses_ask_reliable_and_preserves_rebuy():
    from nat_telegraph.client import TelegraphClient
    client = TelegraphClient(private_key="0x" + "11" * 32)
    ans = _mock_answer("6255", {"certificate_valid": True}, receipt_hash="0x99")
    ans["rebought_from"] = {"miner_id": "6274", "problem": "no fields"}

    ep = {"domain": "www.walmart.com", "url": "https://www.walmart.com", "health_url": "https://www.walmart.com"}
    with patch.object(client, "ask_reliable", return_value=ans) as mock_rel:
        out = run_probe(client, "tls", ep, fallback_miners=["6255"])
        assert out["served_by"] == "6255"
        assert out["rebought_from"]["miner_id"] == "6274"
        mock_rel.assert_called_once()


def test_send_webhook_alert_posts_payload():
    assert send_webhook_alert("https://example.com/hook", []) is False
    with patch("nat_telegraph.retail_assurance.httpx.post") as post_mock:
        post_mock.return_value = MagicMock(is_success=True)
        ok = send_webhook_alert("https://example.com/hook", [{"type": "confirmed_failure", "domain": "expired.badssl.com", "check": "tls"}])
        assert ok is True
        sent_json = post_mock.call_args.kwargs["json"]
        assert "expired.badssl.com" in sent_json["text"]
        assert len(sent_json["alerts"]) == 1
