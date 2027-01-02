"""Small synthetic TLS extension, never real-wallet evidence."""
from copy import deepcopy


def build():
    balance = {"available": "TESTKUDOS:3", "pending_incoming": "TESTKUDOS:0", "pending_outgoing": "TESTKUDOS:0"}
    order = {"order_status": "unpaid", "deposit_total": "TESTKUDOS:0", "last_payment_present": False, "wired": False, "order_detail_unauthorized_status": 401}
    route = "meta skuid 2001 ip daddr 127.0.0.13 tcp dport 8443 accept; meta skuid 2001 drop"
    cases = {}
    for name, code, marker in (("untrusted_chain", 20, "UNABLE_TO_VERIFY_LEAF_SIGNATURE"), ("wrong_hostname", 62, "ERR_TLS_CERT_ALTNAME_INVALID")):
        cases[name] = {
            "real_checkout": False, "wallet_attempt_executed": True, "prepare_exit_code": 0,
            "routes": route, "routes_unchanged": True,
            "probe_tls": {"ok": False, "verify_code": code},
            "wallet_tls_error_markers": {marker: True},
            "retry": {"bounded": True, "max_wait_seconds": 35, "observation_seconds": 4,
                      "task_snapshot": {"task_present": True, "retry_counter": 2, "last_error": {"code": 7003}}},
            "wallet_db": {"status_name": "PendingDownloadingProposal", "download_present": False, "merchant_pay_sig_present": False, "timestamp_successful_pay_present": False},
            "abort": {"abort_exit_code": 0, "state_after": {"major": "aborted", "minor": "refused"}, "task_after": {"task_present": False, "matching_task_count": 0}},
            "balance_before": deepcopy(balance), "balance_after": deepcopy(balance), "order": deepcopy(order),
            "claim_requests_delta": 0, "pay_requests_delta": 0, "entitlement_grants": None,
            "grant_assessment": "no_entitlement_adapter_installed_no_grant_authority",
        }
    return {
        "ok": True, "case": "T16-T17", "covered_ids": ["T16", "T17"],
        "probe_evidence_is_not_wallet_evidence": True, "no_insecure_flags_or_trust_bypass": True,
        "negative_cases": cases,
        "trusted_control": {"real_checkout": True, "routes": route, "payment": {
            "ok": True, "payment_evidence": {"receipt_verified": True},
            "merchant_order": {"order_status": "paid"}, "wallet_balance": {"available": "TESTKUDOS:2"}, "wallet_db": {"status_done": True},
        }},
        "negative_orders_final": [deepcopy(order), deepcopy(order)],
        "final_balance": {"available": "TESTKUDOS:2"},
        "final_orders": {"order_status_counts": {"paid": 2, "unpaid": 2}},
        "transfer_count": 1, "bank_credit": {"exchange_credit_count": 1},
    }
