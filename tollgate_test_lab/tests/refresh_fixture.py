"""Synthetic validator input only; never denomination/payment evidence."""
from copy import deepcopy


def build():
    balance = {"available": "TESTKUDOS:0.36", "pending_incoming": "TESTKUDOS:0", "pending_outgoing": "TESTKUDOS:0"}
    pending = {"refresh_pending_count": 1, "refresh_done_count": 2, "balance": balance}
    def purchase(amount, refresh):
        return {"amount": amount, "amount_raw": amount, "amount_effective": amount,
                "payment_evidence": {"receipt_verified": True, "merchant_private_paid": {"order_status": "paid"}},
                "refresh": refresh}
    return deepcopy({
        "ok": True, "case": "T18-T20", "covered_ids": ["T18", "T19", "T20"],
        "same_wallet_state": True, "same_pending_refresh_completed": True, "additional_funding": False,
        "restricted_routes_unchanged": True, "merchant_tls_control": {"tls_verified": True},
        "denied_probes": {"ok": True}, "restored_probes": [{"status": "allowed"}],
        "initial_balance": {"available": "TESTKUDOS:2"},
        "exact_coin_value": "TESTKUDOS:0.64", "partial_coin_value": "TESTKUDOS:1.28",
        "initial_coins": [{"value": v, "status": "fresh"} for v in ("TESTKUDOS:0.64", "TESTKUDOS:1.28")],
        "denomination_fees": [{"value": v, **{k: "TESTKUDOS:0" for k in
            ("fee_withdraw", "fee_deposit", "fee_refresh", "fee_refund")}} for v in ("TESTKUDOS:0.64", "TESTKUDOS:1.28")],
        "exact": purchase("TESTKUDOS:0.64", {"refresh_pending_count": 0}),
        "partial": purchase("TESTKUDOS:1", pending), "retained_spend": purchase("TESTKUDOS:0.36", {}),
        "pending": pending, "pending_after_settlement": pending,
        "recovered": {"observation": {"refresh_pending_count": 0, "refresh_done_count": 3}},
        "recovered_balance": balance, "final_balance": {"available": "TESTKUDOS:0"},
        "retained_units": 36000000, "untouched_material_units": 8000000, "partial_residual_units": 28000000,
        "recovered_coins": [{"from_refresh": True, "status": "fresh"}],
        "settlement": {"step_exit_codes": {"transfer": 0}, "order_details_after_settlement": {
            "exact": {"wired": True, "refunded": False}, "partial": {"wired": True, "refunded": False}}},
        "distinction": "refresh_recovers_coin_residual_not_refund_or_service_credit",
    })
