"""Fail-closed T16–17 extension validation, without duplicating baseline schema."""


def validate(value, fail):
    def require(condition, label):
        if not condition:
            fail(f"T16-T17 {label}")

    require(isinstance(value, dict), "missing wallet TLS evidence")
    require(value.get("ok") is True, "not ok")
    require(value.get("case") == "T16-T17", "case mismatch")
    require(value.get("covered_ids") == ["T16", "T17"], "covered IDs")
    for key in ("probe_evidence_is_not_wallet_evidence", "no_insecure_flags_or_trust_bypass"):
        require(value.get(key) is True, key)
    cases = value.get("negative_cases", {})
    require(set(cases) == {"untrusted_chain", "wrong_hostname"}, "negative cases")
    control = value.get("trusted_control", {})
    route = control.get("routes")
    require(isinstance(route, str) and "2001" in route, "trusted restricted routes")
    payment = control.get("payment", {})
    require(control.get("real_checkout") is True and payment.get("ok") is True, "trusted purchase")
    require(payment.get("payment_evidence", {}).get("receipt_verified") is True, "trusted receipt")
    require(payment.get("merchant_order", {}).get("order_status") == "paid", "trusted paid status")
    require(payment.get("wallet_balance", {}).get("available") == "TESTKUDOS:2", "trusted balance")
    require(payment.get("wallet_db", {}).get("status_done") is True, "trusted wallet done")
    for name, case in cases.items():
        require(case.get("real_checkout") is False, f"{name} checkout semantics")
        require(case.get("wallet_attempt_executed") is True, f"{name} wallet attempt")
        require(case.get("prepare_exit_code") == 0, f"{name} prepare")
        require(case.get("routes_unchanged") is True and case.get("routes") == route, f"{name} routes")
        probe = case.get("probe_tls", {})
        require(probe.get("ok") is False and probe.get("verify_code") == (20 if name == "untrusted_chain" else 62), f"{name} separate probe")
        markers = case.get("wallet_tls_error_markers", {})
        require((markers.get("ERR_TLS_CERT_ALTNAME_INVALID") is True if name == "wrong_hostname" else markers.get("UNABLE_TO_VERIFY_LEAF_SIGNATURE") is True or markers.get("UNABLE_TO_GET_ISSUER_CERT_LOCALLY") is True), f"{name} actual wallet TLS error")
        retry = case.get("retry", {})
        seconds = retry.get("observation_seconds")
        require(retry.get("bounded") is True and retry.get("max_wait_seconds") == 35 and isinstance(seconds, (float, int)) and 0 < seconds <= 40, f"{name} bounded retry")
        task = retry.get("task_snapshot", {})
        require(task.get("task_present") is True and type(task.get("retry_counter")) is int and task["retry_counter"] >= 1 and task.get("last_error", {}).get("code") == 7003, f"{name} retry evidence")
        db = case.get("wallet_db", {})
        require(db.get("status_name") == "PendingDownloadingProposal" and db.get("download_present") is False and db.get("merchant_pay_sig_present") is False and db.get("timestamp_successful_pay_present") is False, f"{name} no wallet receipt")
        abort = case.get("abort", {})
        require(abort.get("abort_exit_code") == 0 and abort.get("state_after", {}).get("major") == "aborted" and abort.get("state_after", {}).get("minor") == "refused" and abort.get("task_after", {}).get("task_present") is False and abort.get("task_after", {}).get("matching_task_count") == 0, f"{name} retry cleanup")
        before, after = case.get("balance_before", {}), case.get("balance_after", {})
        require(before == after and after.get("available") == "TESTKUDOS:3" and after.get("pending_incoming") == after.get("pending_outgoing") == "TESTKUDOS:0", f"{name} no spend")
        require(case.get("claim_requests_delta") == case.get("pay_requests_delta") == 0, f"{name} no HTTP claim/pay")
        require(case.get("entitlement_grants") is None and case.get("grant_assessment") == "no_entitlement_adapter_installed_no_grant_authority", f"{name} no grant authority")
    orders = [case.get("order", {}) for case in cases.values()] + value.get("negative_orders_final", [])
    require(len(orders) == 4, "final negative order observations")
    for order in orders:
        require(order.get("order_status") == "unpaid" and order.get("deposit_total") == "TESTKUDOS:0" and order.get("last_payment_present") is False and order.get("wired") is False and order.get("order_detail_unauthorized_status") in (401, 403), "negative order unpaid")
    require(value.get("final_balance", {}).get("available") == "TESTKUDOS:2", "final balance")
    require(value.get("final_orders", {}).get("order_status_counts") == {"paid": 2, "unpaid": 2}, "final orders")
    require(value.get("transfer_count") == 1 and value.get("bank_credit", {}).get("exchange_credit_count") == 1, "no negative settlement")
