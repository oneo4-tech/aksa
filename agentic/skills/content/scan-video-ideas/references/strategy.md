# Backlog strategy

Read at the weekly scan's first step and when drafting any idea card. Ideas are timely, rooted in how testers think, provable on screen, and distinct from vendor tutorials. The agent proposes; the owner picks what to file and passes gate 1.

## Sources

| Stream | What to watch | Why it feeds the channel |
|---|---|---|
| AI coding practice | Published studies, vendor documentation, and incident reports on what AI coding agents do well and what they miss | The lens: fair, sourced claims about AI's strengths and limits |
| Tool releases | Playwright, Cypress, pytest, Selenium release notes; the GitHub Copilot changelog | Timely hooks: new AI and agent features examined with a tester's eye |
| AI risk and standards | OWASP Top 10 for LLM Applications, NIST AI 100-1 and 600-1, ISTQB CT-AI and CT-GenAI | The testing-AI-systems pillar |
| LLM eval practice | Anthropic, OpenAI, and Google eval documentation | Where evals and testing meet, and what checks miss |
| Audience signals | Comments on the channel's videos; the competition research of `scripts/competition.py` | What people ask and what is already covered |
| Owner's field notes | Bugs and stories from real work, anonymised | Incident stories no one else can make; without real notes, label the scenario as constructed |

## The tester's mindset lens

Every idea teaches the tester's mindset in the AI era, under one message: trust AI, but verify its outcome. AI is never the villain or useless; the idea shows what a human tester adds. Each card names its `concept` (the mindset idea) and its `tester_question`, through at least one of these:

- Why a human tester matters: what does the human check that the AI's own tests do not?
- The questions a tester asks to avoid AI code slop: does this do what people need, not only what the prompt said?
- The bugs AI is biased to miss or not look for: which problem would the AI's own checks never surface?
- What AI does not figure out: the human requirement, intent, context, and impact (who uses it, what they need, what happens to them when it goes wrong).

The tester's view: the card puts the tester and what the tester does (checks, doubts, finds, asks) first, in its claim, tester question, proof, title, title options, and thumbnail text; a tool, judge, or vendor is what the tester examines, never the story's viewpoint (owner, #111 gate 1).

Fair claims: AI tests exceptions, errors, and edge cases too, so never claim it tests only the happy path; state a limit only as a cited source or the demo's own run shows it.

Examples: prefer a human-requirement example (a need, intent, or impact the prompt never stated) over a code-specific bug such as a time zone, a double submit, or logging. Use a neutral domain whose harm the viewer still sees, such as a dental clinic, never a sensitive personal topic (fertility, sexual or mental health, religion, money trouble), even when the point is privacy.

Distinct from past videos: the card's `concept` and `example` differ clearly from every past video's, not only its angle; `scripts/competition.py` lists the past videos sharing a key word with them, and each one listed is changed or justified on the card.

## Scoring guide

Each factor 1-5; the agent proposes, the owner adjusts. Weights and the park line are in `scripts/competition.py`.

| Factor | Card key | 5 means |
|---|---|---|
| Lens depth | `lens` | The tester's question fully reframes the topic and shows what AI does not figure out alone |
| Proof | `proof` | A demo shows it on screen in under 2 minutes |
| Freshness | `freshness` | Tied to a release or change in the last 90 days |
| Audience pull | `audience_pull` | Clear search demand or comment signals; a hypothesis until analytics exist |
| Distinctness | `distinctness` | Unlike the closest videos found, and the concept and example unlike every past video of the channel |
| Effort (inverse) | `effort` | Easy to produce |
