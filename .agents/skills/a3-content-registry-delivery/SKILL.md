---
name: a3-content-registry-delivery
description: Deliver a verified four-style A3 CCE edit set to the approved Drive folder and prepare Content Registry REEL records. Use for planning, authorized delivery or reconciliation after Skill 02 verification.
---

# A3 Content Registry Delivery

Accept four verified Skill 02 outputs and their identity bindings. Read [the integration contract](references/skill-02-integration.md) before using them. Skill 01 and Skill 02 remain responsible for editorial decisions and rendering.

1. Run `python scripts/deliver.py plan --input SET.json --config CONFIG.json --state STATE.json` to validate and preview. Read [scheduling](references/scheduling-rules.md) and [registry mapping](references/registry-contract.md) when resolving exceptions.
2. Use the approved Google connection for source reads. Confirm the actual Posting Engine account IDs in configuration. A preview does not authorize delivery.
3. Run `deliver` only with explicit owner approval of the content, offer, destination and single writer. Supply the approval file described in [delivery and recovery](references/drive-and-recovery.md). It can create Drive files and complete REEL rows, which may be consumed downstream.
4. After an interruption run `reconcile` with the same inputs and state. It reads current state and reports missing work. Resume with `deliver` only while the same approval is valid.
5. Preserve receipts and final files. Stop on conflicts, ambiguous SEO, uncertain writes or missing permissions. Never reset consumed rows, change sharing or publish to social platforms.

For an explicitly selected list of sets, use scripts/deliver_batch.py with the batch example. It processes sets sequentially and stops on failure. Each live set requires its own scoped approval.

Credentials belong in the runtime Google authentication binding. Never put tokens in inputs, reports or logs. No recurring automation is activated by this skill.
