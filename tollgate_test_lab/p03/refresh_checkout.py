"""T18–20: actual denomination spends and same-wallet deferred refresh."""
from __future__ import annotations

from decimal import Decimal
import json
import time


def units(amount):
    return int(Decimal(amount.split(":")[1]) * 100000000)


def money(value):
    return "TESTKUDOS:" + format(Decimal(value) / 100000000, "f").rstrip("0").rstrip(".") if value % 100000000 else f"TESTKUDOS:{value // 100000000}"


def api(stack, operation, request):
    from tollgate_test_lab.p03.lab import LabError
    proc = stack._wallet("advanced", "api", operation, json.dumps(request), timeout=45)
    payload = json.loads(proc.stdout)
    if payload.get("type") != "response":
        raise LabError(f"T18 API {operation} failed (details retained in container)")
    return payload["result"]


def coins(stack):
    return api(stack, "dumpCoins", {})["coins"]


def coin_summary(values):
    return [{"value": c["denomValue"], "status": c["coinStatus"],
             "from_refresh": bool(c.get("refreshParentCoinPub"))} for c in values]


def refresh_states(stack):
    payload = json.loads(stack._wallet("transactions", "--json", "--include-refreshes", timeout=20).stdout)
    return {tx["transactionId"]: tx["txState"]["major"]
            for tx in payload["transactions"] if tx.get("type") == "refresh"}


def wait_refresh(stack):
    from tollgate_test_lab.p03.lab import LabError
    start = time.monotonic()
    while True:
        observation = stack._t05_wallet_refresh_observation()
        if observation["refresh_pending_count"] == 0:
            return {"seconds": round(time.monotonic() - start, 3), "observation": observation}
        if time.monotonic() - start > 60:
            raise LabError("T18 same-wallet refresh did not finish within 60s")
        time.sleep(0.5)


def purchase(stack, amount, label, selection=None):
    from tollgate_test_lab.p03.lab import LabError
    order = stack._create_t03_order(amount=amount)
    oid = str(order["order_id"])
    prep = stack._wallet_prepare_claim(str(order["pay_uri"]), label)
    tx = str(prep["transaction_id"])
    stack._t06_wait_dialog_proposed(transaction_id=tx, order_id=oid, label=label, max_wait=30)
    if selection is None:
        confirm = stack._t06_confirm_pay(transaction_id=tx, order_id=oid, label=label)
    else:
        confirm = api(stack, "confirmPay", {"transactionId": tx, "forcedCoinSel": {"coins": selection}})
    stack._t05_wait_order_paid(transaction_id=tx, order_id=oid, label=label)
    receipt = stack._t05_payment_receipt(tx, oid, amount)
    if receipt["receipt_verified"] is not True:
        raise LabError("T18 actual wallet receipt verification failed")
    wallet_tx = stack._wallet_payment_transaction(tx, oid)
    return oid, {"amount": amount, "confirm_executed": bool(confirm), "payment_evidence": receipt,
                 "amount_raw": wallet_tx.get("amountRaw"), "amount_effective": wallet_tx.get("amountEffective"),
                 "balance": stack._wallet_balance(), "refresh": stack._t05_wallet_refresh_observation()}


def run(stack):
    from tollgate_test_lab.p03.lab import EXCHANGE_URL, LabError
    # Finish earlier control refreshes, without replacing the wallet or adding funds.
    stack.apply_t05_restored_restriction(buyer_restricted=False, name="t18-initial-online")
    initial_refresh = wait_refresh(stack)
    initial_balance = stack._wallet_balance()
    initial_coins = coins(stack)
    fresh = [c for c in initial_coins if c["coinStatus"] == "fresh"]
    # The fixture's real no-fee denominations are binary cents, NOT unit coins.
    exact_coin = max((c for c in fresh if units(c["denomValue"]) < 100000000), key=lambda c: units(c["denomValue"]))
    partial_coin = max(fresh, key=lambda c: units(c["denomValue"]))
    exact_amount = exact_coin["denomValue"]
    if units(partial_coin["denomValue"]) <= 100000000:
        raise LabError("T18 fixture lacks an actual coin larger than the partial payment")
    _, keys = stack._http("GET", EXCHANGE_URL + "keys", expected=(200,))
    denoms = keys["denominations"]
    # Retain only public values/fees, never keys or coin identifiers.
    fees = [{k: d[k] for k in ("value", "fee_withdraw", "fee_deposit", "fee_refresh", "fee_refund")} for d in denoms]
    if not all(units(d[k]) == 0 for d in fees for k in d if k != "value"):
        raise LabError("T18 arithmetic requires the pinned no-fee fixture")
    stack.apply_buyer_restriction()
    route = stack._nft_route_text_without_counter_values(stack._nft_chain_snapshot()["text"])
    probe_before = stack._buyer_probe_control("t18-merchant-control", "allowed")
    before = stack._nft_chain_snapshot()
    exact_id, exact = purchase(stack, exact_amount, "refresh-exact", [{"value": exact_amount, "contribution": exact_amount}])
    exact_coins = coins(stack)
    partial_id, partial = purchase(stack, "TESTKUDOS:1", "refresh-partial", [{"value": partial_coin["denomValue"], "contribution": "TESTKUDOS:1"}])
    pending_coins = coins(stack)
    pending = stack._t05_wallet_refresh_observation()
    pending_ids = {key for key, state in refresh_states(stack).items() if state in {"pending", "suspended"}}
    denied = stack._t06_restricted_probe_batch("t18-exchange-denied")
    after = stack._nft_chain_snapshot()
    route_after = stack._nft_route_text_without_counter_values(after["text"])
    # Seller settles while buyer refresh remains denied/pending.
    settlement = stack._t05_run_settlement_steps({"exact": exact_id, "partial": partial_id})
    pending_after_settlement = stack._t05_wallet_refresh_observation()
    stack.apply_t05_restored_restriction(buyer_restricted=False, name="t18-restore-buyer")
    restored_probes = stack._assert_probe_expectations(stack._run_actor_probes("buyer", stack._t05_buyer_online_probe_specs(), lookup_hosts=[]), "buyer")
    recovered = wait_refresh(stack)
    done_states = refresh_states(stack)
    same_refresh_completed = bool(pending_ids) and all(done_states.get(key) == "done" for key in pending_ids)
    recovered_coins = coins(stack)
    recovered_balance = stack._wallet_balance()
    remaining = units(initial_balance["available"]) - units(exact_amount) - 100000000
    untouched = sum(units(c["denomValue"]) for c in pending_coins if c["coinStatus"] == "fresh")
    # Spend ALL retained value through a fresh real merchant order, exceeding
    # untouched coins; no reserve, withdrawal, refund or service ledger credit.
    stack.apply_buyer_restriction()
    spend_id, spend = purchase(stack, money(remaining), "refresh-retained-spend")
    result = {
        "ok": True, "case": "T18-T20", "covered_ids": ["T18", "T19", "T20"],
        "same_wallet_state": True, "same_pending_refresh_completed": same_refresh_completed,
        "additional_funding": False, "wallet_restart_required": False,
        "initial_refresh": initial_refresh, "initial_balance": initial_balance,
        "initial_coins": coin_summary(initial_coins), "denomination_fees": fees,
        "exact_coin_value": exact_amount, "partial_coin_value": partial_coin["denomValue"],
        "exact": exact, "partial": partial, "exact_coins": coin_summary(exact_coins),
        "pending_coins": coin_summary(pending_coins), "pending": pending,
        "pending_after_settlement": pending_after_settlement, "settlement": settlement,
        "merchant_tls_control": probe_before, "denied_probes": denied,
        "counters_before": before, "counters_after": after,
        "restricted_routes_unchanged": route == route_after, "restored_probes": restored_probes,
        "recovered": recovered, "recovered_balance": recovered_balance,
        "recovered_coins": coin_summary(recovered_coins),
        "retained_units": remaining, "untouched_material_units": untouched,
        "partial_residual_units": units(partial_coin["denomValue"]) - 100000000,
        "retained_spend": spend, "final_balance": stack._wallet_balance(),
        "final_orders": stack._merchant_private_orders_summary(),
        "distinction": "refresh_recovers_coin_residual_not_refund_or_service_credit",
        "available_includes_pending_refresh": True,
    }
    from tollgate_test_lab.refresh_validation import validate
    def fail(message):
        raise LabError(message)
    validate(result, fail)
    return result
