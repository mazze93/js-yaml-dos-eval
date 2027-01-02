# Checkpoint

Last updated: 2027-01-02, 00:35 US Eastern.

**No real model has answered yet. Nothing has been spent.** Two pilot attempts failed:
at Python sign-in (draft PR #24), then on AWS's account restriction for Claude (draft PR #26).
See DECISIONS.md.

- [x] Phase 1, access: form submitted, both agreements created, CLI login works
- [x] Phase 2, preflight: finished with "Nothing was spent and nothing was uploaded". The script
      exits on any failure, so reaching the estimate means the harness and pipeline tests passed
- [x] Python sign-in fixed and checked in step 6, before any paid call
- [x] GPT and Nova support, and a quota check in step 3
- [ ] Claude quota requests answered by AWS
- [ ] Phase 3, pilot: 1 epoch, 20 calls (GPT pair while Claude is closed)
- [ ] Phase 4, full run: 5 epochs, 100 calls
- [x] Phase 5, script fixes

## To resume

From the repo root, on an up-to-date `main`, with a working `aws login`:

```zsh
BEDROCK_MODEL_A=global.openai.gpt-6-luna BEDROCK_MODEL_B=global.openai.gpt-6.1-sol \
  REGISTER_EPOCHS=1 AWS_REGION=us-east-2 scripts/bedrock-run.zsh
```

1. Pick the eval traces bucket when asked, or set `BEDROCK_BUCKET`.
2. Step 6 should say `Python login OK`, and step 5 `Round trip OK`. If not, stop: the raw logs might not be decryptable later.
3. Step 8 should say `About to make 20 Bedrock calls`. If it says 100, stop.
4. Afterwards, check real output tokens and stop reasons in the logs, and label the draft PR a pilot.
5. Run `git switch main` before the full run, because the script leaves you on a results branch.

## Needs Mazze

- Starting any paid run.
- Whether the promotional credits cover Claude. The $100 credit's service list includes Amazon
  Bedrock, but has no entry matching "Claude" or "Marketplace". AWS Support can settle it.

## Script fixes

- [x] Step 3 explains a missing agreement and checks the quota
- [x] The estimate shows the cost at the real output cap
- [x] The summary counts replies cut off at the cap
- [x] README covers first-time account setup
