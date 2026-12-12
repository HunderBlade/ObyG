---
name: dev-flow
description: >
  Full feature workflow chaining other skills: brainstorming, writing-plans,
  tdd, verification-before-completion. Use when the user says "dev-flow" or
  wants to build a new feature end-to-end.
---

Run these skills in order. Read each skill's SKILL.md before starting that stage. Do not skip stages; finish one before the next.

1. **brainstorming** - clarify intent and design. Stop for user approval of the design.
2. **writing-plans** - turn the approved design into a step plan. Stop for user approval of the plan.
3. **tdd** - implement the plan test-first (red, green, refactor). Use project tests (`pytest` in `tests/`).
4. **verification-before-completion** - run the tests and show evidence before claiming done.

## Rules
- Announce the current stage ("Stage 2/4: writing-plans") when entering it.
- If a stage's skill conflicts with user instructions, the user wins.
- If verification fails twice for the same cause, stop and report.
