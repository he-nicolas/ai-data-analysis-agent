# ADR 0007: gpt-4.1-mini as the answerability guard

- Status: accepted
- Date: 2026-12-14

## Context

Every question first goes through an answerability check (the "guard"). It decides whether
the question can be answered from the connected data source, before the agent runs. A guard
that is too strict refuses valid questions. A guard that is too lenient lets the agent answer
from general knowledge or invent metrics.

The guard ran on gpt-4.1-nano, because it is about four times cheaper than gpt-4.1-mini. The
evaluation (`evaluation/eval_harness.py`, 58 questions, 12 of them should be refused) checks
the guard on its own against both models:

| Guard prompt | Model | Refusal precision | Refusal recall |
|---|---|---|---|
| Original | gpt-4.1-nano | 100% | 25% |
| Original | gpt-4.1-mini | 86% | 100% |
| Revised | gpt-4.1-nano | 67% | 100% |
| Revised | gpt-4.1-mini | 100% | 100% |

- With the original prompt, nano let through 9 of 12 off-topic questions (weather, sports,
  crypto, a request to delete data).
- With the revised prompt, nano catches all of those, but now refuses six valid questions,
  for example "How many customers are in Germany?".
- mini handles both directions correctly.

## Decision

- Use **gpt-4.1-mini for the guard**, the same deployment as the agent.
- Keep the gpt-4.1-nano deployment. It has no fixed cost (pay per token), and the evaluation
  keeps comparing guard models with `--guard-models`.

## Consequences

- The guard's answer is one word, but its input contains the full schema (about 1,300
  tokens). On mini that costs about €0.0005 per question instead of €0.0001 on nano. In the
  evaluation, the mean cost per question rose from €0.0012 to €0.0018: about €0.0004 from
  the guard, and the rest because questions that were wrongly refused are now answered.
- Wrong refusals are the more visible failure for users ("the tool cannot even count
  customers"), so precision is worth the extra €0.0004 per question.
- The revised guard prompt was written while looking at the evaluation's refusal cases, so
  its 100% may be optimistic. New refusal cases should be added without tuning the prompt
  on them first, to check that it generalises.
