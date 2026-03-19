#!/usr/bin/python

# installplan-chain-approver.py
#
# Approves the InstallPlan for the target CSV, but only after validating that
# the target CSV is the correct next step in a user-defined upgrade chain.
#
# Unlike installplan-approver.py (which approves any matching InstallPlan) and
# installplan-incremental-approver.py (which follows OLM's graph automatically),
# this script enforces an EXPLICIT, USER-DEFINED upgrade sequence. Even if OLM's
# channel graph allows skipping versions, this script will refuse to approve an
# InstallPlan if doing so would skip a step in the defined chain.
#
# Use this when:
#   - The operator has schema migrations or breaking changes between versions
#     that require validation at each intermediate step
#   - You want an audit trail of exactly which versions were installed and when
#   - You need to enforce upgrade gates that are more restrictive than OLM's graph
#
# Required env vars:
#   NAMESPACE     - namespace where the Subscription lives
#   SUBSCRIPTION  - name of the Subscription
#   CSV           - the target CSV to install (must be the next step in the chain)
#   UPGRADE_CHAIN - comma-separated ordered list of CSVs representing the full
#                   upgrade sequence (e.g., "op.v1.0,op.v1.1,op.v1.2,op.v1.3")

import os
import installplan_utils

NAMESPACE_NAME = os.getenv("NAMESPACE") or installplan_utils.error_and_exit(
    "env is missing expected value: NAMESPACE", 2
)
SUBSCRIPTION_NAME = os.getenv("SUBSCRIPTION") or installplan_utils.error_and_exit(
    "env is missing expected value: SUBSCRIPTION", 2
)
CSV = os.getenv("CSV") or installplan_utils.error_and_exit(
    "env is missing expected value: CSV", 2
)
UPGRADE_CHAIN_RAW = os.getenv("UPGRADE_CHAIN") or installplan_utils.error_and_exit(
    "env is missing expected value: UPGRADE_CHAIN", 2
)

# Parse the upgrade chain from comma-separated string, stripping whitespace
upgrade_chain = [v.strip() for v in UPGRADE_CHAIN_RAW.split(",") if v.strip()]

print()
print("********************************************************************")
print("* START InstallPlan chain approver")
print(f"*\t- NAMESPACE_NAME: {NAMESPACE_NAME}")
print(f"*\t- SUBSCRIPTION_NAME: {SUBSCRIPTION_NAME}")
print(f"*\t- CSV (target): {CSV}")
print(f"*\t- UPGRADE_CHAIN ({len(upgrade_chain)} entries): {upgrade_chain}")
print("********************************************************************")

# ─── Step 1: Validate the target CSV is in the chain ─────────────────────────

if CSV not in upgrade_chain:
    installplan_utils.error_and_exit(
        f"ERROR: Target CSV ({CSV}) is not in the defined upgradeChain.\n"
        f"  Defined chain: {upgrade_chain}\n"
        "  Either add the target CSV to the upgradeChain list, or correct the csv value."
    )

target_index = upgrade_chain.index(CSV)
print()
print(f"Target CSV ({CSV}) found at chain index {target_index} of {len(upgrade_chain) - 1}")

# ─── Step 2: Get the currently installed CSV from the Subscription ────────────

print()
print(f"Get Subscription ({SUBSCRIPTION_NAME}) to determine currently installed CSV")
subscription = installplan_utils.get_subscription(SUBSCRIPTION_NAME)

if not subscription:
    installplan_utils.error_and_exit(
        f"ERROR: Could not find Subscription ({SUBSCRIPTION_NAME}).\n"
        "  Ensure the Subscription exists and the Job has permission to read it."
    )

installed_csv = subscription.model.status.installedCSV
print(f"\t- Currently installed CSV: {installed_csv or '(none — fresh install)'}")

# ─── Step 3: Validate chain order ─────────────────────────────────────────────

if installed_csv:
    # An operator is already installed — validate the upgrade is exactly one step
    if installed_csv not in upgrade_chain:
        installplan_utils.error_and_exit(
            f"ERROR: Currently installed CSV ({installed_csv}) is not in the defined upgradeChain.\n"
            f"  Defined chain: {upgrade_chain}\n"
            "  The upgradeChain must include the currently installed version so position can be validated.\n"
            "  Add the installed CSV to the chain in its correct position."
        )

    installed_index = upgrade_chain.index(installed_csv)
    print(f"\t- Currently installed CSV is at chain index {installed_index}")

    if target_index < installed_index:
        installplan_utils.error_and_exit(
            f"ERROR: Target CSV ({CSV}) at chain index {target_index} is behind "
            f"the currently installed CSV ({installed_csv}) at chain index {installed_index}.\n"
            "  Rollbacks are not supported via upgradeChain. "
            "  Manage rollbacks outside this chart."
        )
    elif target_index == installed_index:
        # Already at this version — nothing to do (idempotent)
        print(
            f"\t- Target CSV ({CSV}) is already installed (chain index {target_index}). Nothing to do."
        )
        installplan_utils.success_and_exit(
            f"Target CSV ({CSV}) is already installed. No InstallPlan approval needed."
        )
    elif target_index > installed_index + 1:
        skipped = upgrade_chain[installed_index + 1 : target_index]
        installplan_utils.error_and_exit(
            f"ERROR: Target CSV ({CSV}) at chain index {target_index} would skip "
            f"{len(skipped)} required intermediate version(s).\n"
            f"  Currently installed: {installed_csv} (chain index {installed_index})\n"
            f"  Target:              {CSV} (chain index {target_index})\n"
            f"  Skipped versions:    {skipped}\n"
            f"  Next required step:  {upgrade_chain[installed_index + 1]}\n"
            "  Set csv to the next version in the chain and re-sync."
        )
    else:
        # target_index == installed_index + 1: correct single-step advance
        print(
            f"\t- Chain order validated: {installed_csv} (index {installed_index}) "
            f"-> {CSV} (index {target_index})"
        )
else:
    # No installed CSV — this is a fresh install or the Subscription was just created
    if target_index > 0:
        print(
            f"\n  NOTE: Fresh install detected (no installedCSV on Subscription).\n"
            f"  Target CSV ({CSV}) is at chain index {target_index}, not the start of the chain.\n"
            f"  This is permitted for clusters where upgradeChain is being adopted after prior\n"
            f"  manual installs. The chain documents historical versions; the install will proceed."
        )
    else:
        print(f"\t- Fresh install at chain start. Proceeding.")

# ─── Step 4: Find and approve the InstallPlan for the target CSV ──────────────

print()
print(f"Get Subscription ({SUBSCRIPTION_NAME}) UID")
subscription_uid = installplan_utils.get_subscription_uid(SUBSCRIPTION_NAME)
print(f"\t- Subscription ({SUBSCRIPTION_NAME}) UID: {subscription_uid}")

if subscription_uid:
    print(
        f"Find InstallPlan in Namespace ({NAMESPACE_NAME}) for CSV ({CSV}) "
        f"with Subscription ({subscription_uid}) owner"
    )
    target_installplan = installplan_utils.get_installplan(
        NAMESPACE_NAME, CSV, subscription_uid
    )

    if target_installplan:
        print(f"\t- Found InstallPlan: {target_installplan.model.metadata.name}")
        installplan_approved = installplan_utils.approve_installplan(target_installplan)
        if installplan_approved:
            installplan_utils.success_and_exit(
                f"InstallPlan ({target_installplan.model.metadata.name}) approved. "
                f"Chain advanced: "
                f"{'(fresh install)' if not installed_csv else installed_csv} -> {CSV}"
            )
        else:
            installplan_utils.error_and_exit(
                f"ERROR: Failed to approve InstallPlan ({target_installplan}).\n"
                "  This is typically an unrecoverable error due to an API call issue.\n"
                "  See logs for details."
            )
    else:
        installplan_utils.error_and_exit(
            f"ERROR: Could not find InstallPlan for CSV ({CSV}) with "
            f"Subscription ({SUBSCRIPTION_NAME}) ({subscription_uid}) owner.\n"
            "  This can happen if:\n"
            "    - The InstallPlan has not been created yet (try again)\n"
            "    - There is no valid upgrade path from the current CSV to the target CSV\n"
            "      in OLM's channel graph\n"
            "    - The channel does not contain the target CSV\n"
            "  Check: oc get installplans -n " + NAMESPACE_NAME
        )
else:
    installplan_utils.error_and_exit(
        f"ERROR: Failed to get Subscription ({SUBSCRIPTION_NAME}) UID.\n"
        "  This really shouldn't happen."
    )
