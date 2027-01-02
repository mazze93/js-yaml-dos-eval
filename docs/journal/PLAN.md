# Plan: first real-model runs on Amazon Bedrock

**Request, restated:** unblock the stalled Bedrock runs of this eval, get a trustworthy cost
figure before any paid call, then run Claude Haiku 5.5 and Sonnet 5.5 and keep the evidence in S3.

**What the work touches:** AWS account setup (model access only), `scripts/bedrock-run.zsh` (run,
not yet changed), new files under `results/` once a run passes the gate, and this journal.

**Public repo rule for this journal:** no account id, ARNs, bucket names, signed URLs, billing
balances, payloads or model replies.

## Phases

1. Access: use case form, model agreements, login.
2. Preflight: harness tests, pipeline tests, cost estimate. No paid call.
3. Pilot: 1 epoch, 20 calls. Checks cost and cut-off replies only.
4. Full run: 5 epochs, 100 calls.
5. Script fixes found along the way (listed in CHECKPOINT.md).

## Constraints

- The paid run needs Mazze's Enter in an interactive terminal. No agent starts it.
- Claude on Bedrock bills through AWS Marketplace. Promotional credits may not cover it.
- A `TRIGGERED_BEYOND_REFERENCE` result stays private (see CLAUDE.md, "Disclosure handling").
- Timing is measured, so the machine should be idle during tests and runs.
