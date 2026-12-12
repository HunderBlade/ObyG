---
name: master-flow
description: >
  Single entry point. Classifies the task and chains a small, conflict-free
  set of skills (brainstorming, plans, tdd, debugging, review, verification).
  Use when the user says "master-flow" or wants the best workflow chosen automatically.
---

Classify the task, then read only the SKILL.md of the skills in the matching chain, one stage at a time.

## Active set (use only these)
- Process: brainstorming, writing-plans, executing-plans, subagent-driven-development, dispatching-parallel-agents
- Quality: test-driven-development, systematic-debugging, verification-before-completion, requesting-code-review, receiving-code-review, adversarial-self-review
- Discipline (always on): karpathy-guidelines (+ ponytail for small changes)
- Special: safe-refactor, migration, using-git-worktrees, finishing-a-development-branch
- Domain: impeccable (UI), archify (diagrams), graphify (codebase questions), gdocs / gdrive / gmail

## Blocklist (do not invoke; each is covered by an active skill)
- Duplicates: tdd, diagnosing-bugs, investigate-first, verify-and-stop, surgical-patch, lean-build, code-review
- Replaced workflows: all gsd-*, all speckit-*
- Conflicting style: all caveman*
- Out of scope: apple-design, academic-humanizer, archify-pr, swarm_*, conversations
- Only if the user explicitly names a blocked skill, use it.

## Chains
| Task | Chain |
| :-- | :-- |
| New feature / vague idea | brainstorming -> writing-plans -> test-driven-development -> adversarial-self-review -> verification-before-completion |
| Large plan, independent tasks | writing-plans -> subagent-driven-development (or dispatching-parallel-agents) -> verification-before-completion |
| Bug / failure / regression | systematic-debugging -> test-driven-development -> verification-before-completion |
| Refactor | safe-refactor -> verification-before-completion |
| Migration | migration -> verification-before-completion |
| Small obvious change | ponytail -> verification-before-completion |
| Review a diff/PR | requesting-code-review (receiving-code-review for feedback) |
| UI work | impeccable -> verification-before-completion |
| Diagram | archify |
| Codebase question | graphify |
| Google docs/files/mail | gdocs / gdrive / gmail |
| Branch done | finishing-a-development-branch |

## Rules
- Announce the chain once ("master-flow: A -> B -> C") and each stage on entry.
- Stop for user approval after the design and plan stages.
- Skip inapplicable stages and say why.
- User instructions override any skill. If verification fails twice for the same cause, stop and report.
- If unsure which chain fits, ask one question.
