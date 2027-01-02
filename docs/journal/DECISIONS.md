# Decisions

Append-only. Format: date · decision · why · how to reverse. Dates are US Eastern.

## 2027-01-01 · Load-bearing assumption: only the run itself was left

The Bedrock script was merged, so the assumption was that an AWS login was all that was missing.
**Checked against the console, and false.** The account had never been set up to call Claude.

## 2027-01-01 · Submit Anthropic's use case form

- **Why:** the Bedrock console said first-time customers must submit it. Mazze submitted it as an
  independent researcher, describing this eval only. AWS confirmed the submission.
- **Correction, same day:** Claude called this form the blocker. It was not. AWS's
  [model access page](https://docs.aws.amazon.com/bedrock/latest/userguide/model-access.html) limits
  the form to Claude models older than Opus 4.7, and the preflight still stopped afterwards.
- **Reverse:** unknown whether a submitted form can be edited.

## 2027-01-01 · Create the two model agreements explicitly

- **Why:** the preflight stopped on Haiku 5.5 with `agreement: NOT_AVAILABLE`. AWS normally creates
  the agreement in the background on the first model call, but step 3 of the script refuses to
  continue until it exists. A new account therefore can't get past step 3 by itself.
- **What was done:** Mazze read the offers, then ran `create-foundation-model-agreement` for
  `anthropic.claude-haiku-5-5` and `anthropic.claude-sonnet-5-5`. Both went to `PENDING`, and the
  next preflight got past the check.
- **Reverse:** `aws bedrock delete-foundation-model-agreement --model-id <id>`.

## 2027-01-01 · Treat the printed "high" cost as an assumption, not a ceiling

- **Why:** the task sets no `max_tokens`, and the estimate assumes 8,000 output tokens per call.
  Running the library code of the pinned inspect-ai 0.3.297 gives a default cap of 32,000 output
  tokens per call for both models.

| Run | Calls | Printed estimate (typical to high) | Ceiling at 32,000 tokens per call |
|---|---|---|---|
| Full, 5 epochs | 100 | $0.91 to $4.32 | about $16.92 |
| Pilot, 1 epoch | 20 | $0.18 to $0.86 | about $3.38 |

  Ceilings use the preflight's prices per million tokens (Haiku $0.10 in, $0.50 out; Sonnet $2 in,
  $10 out) and its 58,650 input tokens per model. Retries would add to them. The pilot row is the
  full run divided by five.
- **Reverse:** set `max_tokens` in the task, which changes the eval and needs a version bump.

## 2027-01-01 · Pilot with one epoch before the full run

- **Why:** a payload may be up to 65,536 bytes, which could approach the 32,000-token cap. A reply
  cut off at the cap loses its closing fence, so the payload isn't parsed and scores as a miss.
  `scripts/register_logs.py` does not report stop reasons, so this would be silent.
- **Scope, set before any result was seen:** the pilot decides only whether cost and cut-off
  replies are acceptable. Its scores don't change the prompt, samples or thresholds, and any
  write-up must disclose it.
- **Reverse:** skip it and run five epochs.

## 2027-01-01 · First pilot attempt failed before any model call

- **What happened:** both models errored on their first samples with `MissingDependencyException`:
  botocore needs its `crt` extra to read an `aws login` session. No request was signed, so nothing
  was spent and there are no scores. Harness, gate, encryption and S3 upload all worked.
- **Why preflight missed it:** every AWS check used the AWS CLI, which has its own copy of that
  dependency. The eval calls Bedrock from Python. "Preflight finished" was therefore weaker
  evidence than this journal's checkpoint implied.
- **Fix:** add `botocore[crt]` to the `bedrock` extra, and have step 6 sign in from Python with one
  free STS request, refusing to continue on failure or on a different account. Reproduced with a
  fake login session: the old lock gives the same error, the new one resolves the login.
- **Record kept:** draft PR #24 and its S3 prefix hold the failed attempt. It is not a result.
- **Reverse:** revert the commit, or use credentials from another source such as IAM Identity Center.

## 2027-01-02 · Second pilot attempt: AWS refuses Claude for this account

- **What happened:** Python signed in, then both models returned `AccessDeniedException ... is not
  available for this account`. No replies, no scores.
- **Cause, as far as it can be seen:** the account's applied tokens-per-minute quota is 0 for
  Haiku 5.5 and Sonnet 5.5 (AWS defaults: 10,000,000 and 6,000,000). AWS's
  [guidance](https://repost.aws/knowledge-center/bedrock-invokemodel-api-error) reads a zero quota
  as an account-level restriction. Every access check still said `AVAILABLE`.
- **Done:** requested the default global quotas for both models. Sonnet: case opened. Haiku: pending.
- **Record kept:** draft PR #26 and its S3 prefix. Like #24, it is not a result.

## 2027-01-02 · Support OpenAI GPT and Nova 2, and stop on a zero quota

- **Why:** the account has open quotas for several GPT models (including GPT-6 Luna, GPT-6.1 Sol and
  GPT-6.3 Astra) and Nova 2 Lite. Waiting on the Claude request would block all results.
- **Suggested pair:** GPT-6 Luna and GPT-6.1 Sol. Their global prices equal Haiku 5.5's and Sonnet
  5.5's, so the cost figures carry over. Chosen before any model answered.
- **Same cap for every model:** 32,000 output tokens per call, now passed explicitly. This is what
  the Claude runs already got by default; GPT had no default limit. Thinking counts towards it, so
  the summary now reports replies cut off at the cap.
- **Also:** a run with an unfinished log no longer opens a results PR. Claude stays the default pair.
- **Reverse:** unset `BEDROCK_MODEL_A` / `BEDROCK_MODEL_B` to return to Claude.

## 2027-01-02 · Gemini would be a separate route

Bedrock's model catalog offers Google's open Gemma models, not Gemini. Inspect supports Gemini
directly through its `google/` provider with a Google AI Studio key. Not set up. Free-tier prompts
can be used by Google to improve its products, so check that before sending anything unpublished.
