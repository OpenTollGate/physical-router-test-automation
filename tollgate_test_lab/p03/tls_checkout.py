"""T16–17 wallet TLS comparison; reuse the lab's funding, claim and pay seams."""
from __future__ import annotations

import time


def run(stack):
    # Imported lazily to avoid a second owner for runtime addresses/constants.
    from tollgate_test_lab.p03.lab import (
        LabError, MERCHANT_HOST, MERCHANT_IP, TEST_CURRENCY,
    )

    tls = stack.root / "tls"
    cert = tls / f"{MERCHANT_HOST}.crt"
    key = tls / f"{MERCHANT_HOST}.key"
    original_cert, original_key = cert.read_bytes(), key.read_bytes()
    bad_cert = tls / "untrusted-merchant.crt"
    stack._run([
        "openssl", "x509", "-req", "-in", str(tls / f"{MERCHANT_HOST}.csr"),
        "-CA", str(stack.untrusted_ca), "-CAkey", str(tls / "untrusted-ca.key"),
        "-CAcreateserial", "-out", str(bad_cert), "-days", "30",
        "-extfile", str(tls / f"{MERCHANT_HOST}.ext"),
    ], timeout=60)
    stack._stop_dns_servers()
    stack.configure_local_names()
    stack.apply_buyer_restriction()

    def routes():
        return stack._nft_route_text_without_counter_values(
            stack._nft_chain_snapshot()["text"]
        )

    route = routes()

    def switch(cert_bytes, key_bytes):
        stack._stop_wallet_serve()
        stack._stop_named_process("nginx")
        cert.write_bytes(cert_bytes)
        key.write_bytes(key_bytes)
        stack.start_nginx()
        stack._wait_tcp_port(MERCHANT_IP, 8443)
        stack._start_wallet_serve()

    cases = {}
    negative_ids = []
    for name in ("untrusted_chain", "wrong_hostname"):
        order = stack._create_t03_order()
        oid = str(order["order_id"])
        negative_ids.append(oid)
        before = stack._wallet_balance()
        pay_before = stack._merchant_pay_log_stats()
        claim_before = stack._nginx_merchant_claim_stats()
        if name == "untrusted_chain":
            selected_cert, selected_key = bad_cert.read_bytes(), original_key
        else:
            selected_cert = (tls / "bank.taler.test.crt").read_bytes()
            selected_key = (tls / "bank.taler.test.key").read_bytes()
        try:
            switch(selected_cert, selected_key)
            probe = stack._ssl_probe(
                host=MERCHANT_IP, cafile=None, server_hostname=MERCHANT_HOST,
                expect_success=False,
            )
            started = time.monotonic()
            prep = stack._wallet_prepare_claim(str(order["pay_uri"]), f"tls-{name}")
            tx = str(prep["transaction_id"])
            retry = stack._wait_for_claim_retry(
                tx, label=name, target_retry_counter=1, max_wait_seconds=35,
                poll_interval=0.25, started_monotonic=started,
                timeline_origin_monotonic=started,
            )
            db = stack._wallet_db_claim_evidence_snapshot(oid)
            abort = stack._abort_claim_transaction(tx, label=name)
            # Keep raw wallet output inside the disposable container. Only exact
            # TLS error markers are exported, never URLs, IDs or signed material.
            log = stack._tail(str(stack.root / "wallet-serve.log"), limit=20000)
            markers = {
                marker: marker.lower() in log.lower()
                for marker in (
                    "UNABLE_TO_VERIFY_LEAF_SIGNATURE", "UNABLE_TO_GET_ISSUER_CERT_LOCALLY",
                    "ERR_TLS_CERT_ALTNAME_INVALID", "certificate", "hostname",
                )
            }
            pay_after = stack._merchant_pay_log_stats()
            claim_after = stack._nginx_merchant_claim_stats()
            negative_routes = routes()
        finally:
            switch(original_cert, original_key)
        after = stack._wallet_balance()
        detail = stack._merchant_order_final_evidence(oid)
        task = retry["task_snapshot"]
        result = {
            "real_checkout": False, "wallet_attempt_executed": True,
            "prepare_exit_code": prep["cli_exit_code"], "probe_tls": probe,
            "wallet_tls_error_markers": markers, "retry": retry,
            "wallet_db": db, "abort": abort, "order": detail,
            "balance_before": before, "balance_after": after,
            "routes": negative_routes, "routes_unchanged": route == negative_routes == routes(),
            "claim_requests_delta": claim_after["claim_requests"] - claim_before["claim_requests"],
            "pay_requests_delta": pay_after["pay_requests"] - pay_before["pay_requests"],
            "entitlement_grants": None,
            "grant_assessment": "no_entitlement_adapter_installed_no_grant_authority",
        }
        if not (
            probe.get("ok") is False
            and probe.get("verify_code") == (20 if name == "untrusted_chain" else 62)
            and prep["cli_exit_code"] == 0 and retry["bounded"] is True
            and task["last_error"]["present"] is True
            and task["retry_counter"] >= 1
            and before == after and after["available"] == f"{TEST_CURRENCY}:3"
            and detail["order_status"] == "unpaid"
            and detail["deposit_total"] == f"{TEST_CURRENCY}:0"
            and detail["last_payment_present"] is False
            and db["merchant_pay_sig_present"] is False
            and db["timestamp_successful_pay_present"] is False
            and result["claim_requests_delta"] == result["pay_requests_delta"] == 0
            and result["routes_unchanged"] is True
            and (markers["ERR_TLS_CERT_ALTNAME_INVALID"] if name == "wrong_hostname"
                 else markers["UNABLE_TO_VERIFY_LEAF_SIGNATURE"] or markers["UNABLE_TO_GET_ISSUER_CERT_LOCALLY"])
        ):
            raise LabError(f"wallet TLS negative failed closed checks: {name}: {result!r}")
        cases[name] = result

    # Fresh trusted order after both failures, same wallet funds and exact routes.
    order = stack._create_t03_order()
    oid = str(order["order_id"])
    claim_before = stack._nginx_merchant_claim_stats()
    pay_before = stack._merchant_pay_log_stats()
    prep = stack._wallet_prepare_claim(str(order["pay_uri"]), "tls-trusted")
    tx = str(prep["transaction_id"])
    stack._t06_wait_dialog_proposed(
        transaction_id=tx, order_id=oid, label="tls-trusted", max_wait=30,
    )
    claim_after = stack._wait_merchant_claim_increase(claim_before, timeout=5)
    confirm = stack._t06_confirm_pay(transaction_id=tx, order_id=oid, label="tls-trusted")
    payment = stack._t06_capture_payment(
        label="tls-trusted", transaction_id=tx, order_id=oid, confirm=confirm,
        pay_before=pay_before, claim_before=claim_after,
        expected_balance="TESTKUDOS:2", expected_pay_200=2, expected_claim_requests=2,
    )
    if payment.get("ok") is not True or routes() != route:
        raise LabError("trusted wallet TLS purchase control failed")
    return {
        "ok": True, "case": "T16-T17", "covered_ids": ["T16", "T17"],
        "probe_evidence_is_not_wallet_evidence": True,
        "no_insecure_flags_or_trust_bypass": True,
        "negative_cases": cases,
        "trusted_control": {"real_checkout": True, "payment": payment, "routes": routes()},
        "negative_orders_final": [stack._merchant_order_final_evidence(oid)
                                  for oid in negative_ids],
        "final_balance": stack._wallet_balance(),
        "final_orders": stack._merchant_private_orders_summary(),
        "transfer_count": stack._merchant_wire_transfers()[0],
        "bank_credit": stack._bank_credit_history(),
    }
