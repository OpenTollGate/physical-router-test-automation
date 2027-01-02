"""Fail-closed deferred refresh evidence extension."""
from tollgate_test_lab.p03.refresh_checkout import units


def validate(value, fail):
    def require(condition, label):
        if not condition:
            fail(f"T18-T20 {label}")
    require(isinstance(value, dict) and value.get("ok") is True, "missing evidence")
    require(value.get("case") == "T18-T20" and value.get("covered_ids") == ["T18", "T19", "T20"], "case")
    require(value.get("same_wallet_state") is True and value.get("additional_funding") is False, "same wallet/no prefunding")
    require(value.get("same_pending_refresh_completed") is True, "same pending refresh completion")
    require(value.get("restricted_routes_unchanged") is True, "routes")
    fees = value.get("denomination_fees", [])
    require(bool(fees), "observed denomination fees")
    for denomination in fees:
        require(all(units(denomination[k]) == 0 for k in
                    ("fee_withdraw", "fee_deposit", "fee_refresh", "fee_refund")), "zero fixture fees")
    for name in ("exact_coin_value", "partial_coin_value"):
        require(any(c.get("status") == "fresh" and c.get("value") == value.get(name)
                    for c in value.get("initial_coins", [])), f"actual {name}")
        require(any(d.get("value") == value.get(name) for d in fees), f"exchange {name}")
    require(value["exact"]["amount"] == value["exact_coin_value"], "exact denomination spend")
    require(units(value["partial_coin_value"]) > units(value["partial"]["amount"]), "partial denomination spend")
    require(value["retained_units"] == value["untouched_material_units"] + value["partial_residual_units"], "material versus pending value")
    require(value.get("merchant_tls_control", {}).get("tls_verified") is True, "TLS")
    require(value.get("denied_probes", {}).get("ok") is True, "denied exchange")
    require(bool(value.get("restored_probes")) and all(p.get("status") == "allowed" for p in value["restored_probes"]), "restored reachability")
    for key in ("exact", "partial", "retained_spend"):
        purchase = value.get(key, {})
        require(purchase.get("payment_evidence", {}).get("receipt_verified") is True, f"{key} receipt")
        require(purchase.get("payment_evidence", {}).get("merchant_private_paid", {}).get("order_status") == "paid", f"{key} paid")
        require(purchase.get("amount_raw") == purchase.get("amount_effective") == purchase.get("amount"), f"{key} fees")
    require(value["exact"]["refresh"]["refresh_pending_count"] == 0, "exact no pending refresh")
    require(value["partial"]["refresh"]["refresh_pending_count"] > 0, "paid while refresh pending")
    for key in ("pending", "pending_after_settlement"):
        require(value[key]["refresh_pending_count"] > 0, f"{key} refresh pending")
    require(value["recovered"]["observation"]["refresh_pending_count"] == 0, "refresh completion")
    require(value["recovered"]["observation"]["refresh_done_count"] > value["pending"]["refresh_done_count"], "refresh done increment")
    require(value["pending"]["balance"] == value["recovered_balance"], "available includes pending residual")
    require(value["retained_units"] > value["untouched_material_units"], "spend requires recovered residual")
    require(units(value["retained_spend"]["amount"]) == value["retained_units"], "all retained value spent")
    require(units(value["final_balance"]["available"]) == 0, "final zero")
    require(value["retained_units"] == units(value["initial_balance"]["available"]) - units(value["exact_coin_value"]) - units(value["partial"]["amount"]), "exact arithmetic")
    require(value["partial_residual_units"] == units(value["partial_coin_value"]) - units(value["partial"]["amount"]), "residual arithmetic")
    require(any(c["from_refresh"] and c["status"] == "fresh" for c in value["recovered_coins"]), "real recovered coins")
    require(all(rc == 0 for rc in value["settlement"]["step_exit_codes"].values()), "seller settlement")
    require(all(d["wired"] is True and d["refunded"] is False for d in value["settlement"]["order_details_after_settlement"].values()), "settled not refunded")
    require(value.get("distinction") == "refresh_recovers_coin_residual_not_refund_or_service_credit", "value semantics")
