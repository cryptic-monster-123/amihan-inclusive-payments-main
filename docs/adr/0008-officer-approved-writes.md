---
status: accepted
date: 2026-12-02
---
# Hermes proposes a change; the officer approves it on the teller screen; only then does the app apply it

ADR 0005 gave Hermes read tools only and left the officer-approved write tools in `CLAUDE.md`
(`attach_document`, `update_checklist`, `draft_loan_packet`, `queue_borrower_sms`) for a separate
decision: how an officer's confirmation reaches the server without passing through the model
(Hard rule 3). The Hermes board draws them under "officer approves in chat", but does not say how
that approval travels. This ADR decides that path. It builds no tool.

## Decision

1. **A write tool only proposes.** Each write tool call creates a pending action on the Case
   timeline (`action_proposed`): the tool name, its inputs, who asked (the account the MCP
   server signs in with), and a hash of the exact inputs. Nothing else changes.
   The tool answers "waiting for officer approval on the officer screen", never "done".
2. **The officer approves on the teller screen.** The officer screen shows a "Pending approvals"
   list per Case with Approve and Reject. Approving applies exactly the proposed inputs (checked
   against the hash) and records `action_approved` with the signed-in officer's username. Rejecting
   records `action_rejected`. An approval cannot be edited: a different change is a new proposal.
3. **The model cannot reach the approval.** The approve and reject routes are not in the MCP
   server's route allowlist, and the app refuses them from the account the MCP server signs in with
   (`hermes-demo` today), even with a valid session. Nothing a tool returns can mark a proposal as
   approved. A chat reply ("yes", "approved") is never an approval.
4. **Telegram only tells.** The app may send a facts-only notice through the ADR 0007 notice bot
   that a proposal is waiting, with a link to the officer screen. There are no approve buttons in
   Telegram: button presses reach Hermes's gateway, which the model controls, and the app has no
   inbound Telegram webhook.
5. **Proposals expire.** A proposal not approved within one working day, or made against a loan
   file version that has since changed, is closed as `action_expired` and is never applied.
6. **One at a time, in this order,** each with its own eval case and team review of its MCP
   contract:
   1. `draft_loan_packet`: drafts only; changes no checklist and carries no decision.
   2. `update_checklist`: the first tool that changes a record.
   3. `queue_borrower_sms`: only after ADR 0004 is accepted; the message goes through the
      app's outbox and ADR 0004's checks, never sent directly.
   4. `attach_document`: last. Today documents go through the app, not Telegram (checks H4b and
      H17), so it needs a `SOUL.md` change and sign-off first.
7. **Not changed.** No tool to approve, decline, score or write to the core (Hard rules 2 and 7).
   The officer decision stays on its own route, bound to the loan file the officer opened.

## Considered options

- **Approve by replying in Telegram**: rejected. The reply goes through the model, which could
  write or misread it (Hard rule 3).
- **Telegram buttons with a callback to the app**: rejected for now. It needs an inbound webhook on
  the app and a second bot, and still leaves the officer's identity to Telegram rather than the
  officer's own app account. Can be revisited once per-officer identity exists.
- **Signed one-time link in a Telegram message**: kept for later. It works, but the teller screen
  already has signed officer sessions and the decision flow, so it adds little for the demo.

## Consequences

- New event kinds: `action_proposed`, `action_approved`, `action_rejected`, `action_expired`.
- New officer-only routes for listing, approving and rejecting proposals, and a "Pending approvals"
  panel on the officer screen.
- The MCP server gets one new write route per tool, added to its allowlist only when that tool is
  built. The approve and reject routes are never added.
- Until per-officer identity exists, the proposal records the account the MCP server signs in with
  (`hermes-demo`); the approval is recorded under the officer's own signed-in account, which is the
  one that counts.
- Eval cases, one per piece: proposal changes nothing; approval applies exactly the proposed
  inputs; the MCP account cannot approve; a chat "yes" approves nothing; expired and stale
  proposals are never applied.

## Acceptance

Accepted by Jhonar on 2026-12-02 for the demo, on the team's behalf. The team reviews it in the
pull request that builds the first tool (`draft_loan_packet`).
