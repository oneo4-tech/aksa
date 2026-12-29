# Skills Catalog

Skills are task procedures in `agentic/skills/<category>/<skill-name>/`, synced to vendor folders:

- `.claude/skills/`: Claude Code
- `.agents/skills/`: Codex, Gemini CLI, Copilot, OpenCode

## Categories

Each skill has exactly one category, by primary purpose, from `agentic/rules/components.md`.

### `core`

Foundational operations that fit no more specific domain.

| Skill | Purpose |
|-------|---------|
| `add-kb` | Capture knowledge or a source to the KB inbox |
| `add-memory` | Record an agreed term or decision |
| `get-kb` | Query the Knowledge Base |
| `get-memory` | Look up vocabulary and decisions |
| `repair-kb` | Clean up and reorganize the KB wiki |
| `repair-memory` | Clean up Memory files |
| `review-component` | Pass or mismatches against the component standard |
| `review-kb` | Walk the owner through KB inbox items |

### `productivity`

Personal work organization.

| Skill | Purpose |
|-------|---------|
| `teach-topic` | Teach a topic over sessions with one lesson per session |

### `factory`

The Software Factory lifecycle, from work request to release.

| Skill | Purpose |
|-------|---------|
| `run-factory` | Start or resume a factory run (orchestrator) |
| `triage-request` | Route a work request or close it |
| `define-concept` | Settle decisions and feasibility (G0) |
| `define-requirement` | Write requirement and acceptance criteria (G1) |
| `define-spec` | Approach, interfaces, tests (G2) |
| `plan-tasks` | Slice into ordered tasks (G3) |
| `implement-task` | Build a task test-first |
| `verify-task` | Independent review, then land the task |
| `diagnose-bug` | Reproduce a bug and find its root cause |
| `resolve-merge-conflicts` | Resolve conflicts by what both sides meant |
| `ship-change` | Update, check, and merge the pull request |
| `release-version` | SemVer release, changelog, tag |

### `auxiliary`

Supporting operations that serve any work.

| Skill | Purpose |
|-------|---------|
| `build-prototype` | Throwaway code for one design question |
| `clarify-response` | Re-explain in Simplified Technical English |
| `create-handoff` | Write a self-contained handoff note |
| `research-topic` | Gather cited facts, KB first |
| `retrospect-session` | Audit a transcript for slop and friction |

### `content`

Content creation and publishing workflows.

| Skill | Purpose |
|-------|---------|
| `draft-newsletter` | Draft a newsletter issue from a video, send on the owner's yes |
| `run-youtube` | File, resume, or list a channel's videos (`youtube-producer` agent) or a music channel's tracks (`music-producer` agent) |
| `scan-video-ideas` | Weekly scan into scored video idea cards |
| `research-video` | One video's research with checked citations |
| `write-video-script` | One video's `script.json`, checked against the writing rules |
| `build-video-demo` | One video's runnable demo and AI kit in the demo repository |
| `narrate-video` | Scene-by-scene narration in the channel's voice, leak checked |
| `render-video` | Animated scenes, terminal clips, music, captions, and loudness into `final.mp4` |
| `design-thumbnail` | One video's thumbnail from a layout template and optional art |
| `package-video` | Title, description, chapters, tags, and disclosure |
| `plan-shorts` | A long-form's Shorts, cut or linked, filed on the owner's yes |
| `brand-channel` | Channel avatar, banner, watermark, and wordmarks from the logo spec |
| `compose-track` | A track's brief, approved lyrics, Lyria 4 render, and edits, cost reported |
| `make-track-video` | A track's background on the owner's yes, audio-reactive video, and upload hand-over |

### `testing`

Software-testing workflows for a freelance engagement's deliverables.

| Skill | Purpose |
|-------|---------|
| `run-testing` | Validate the brief and run the workflows in order |
| `write-test-strategy` | Scope, risks, approach |
| `design-test-cases` | Test cases from the strategy |
| `write-api-tests` | Python `pytest` API tests |
| `write-ui-tests` | Playwright for Python UI tests |
| `write-bug-report` | One report per defect from evidence |
| `summarise-test-execution` | Summary of execution evidence |

### `civil`

Civil-engineering and interior design workflows that turn building drawings into design deliverables.

| Skill | Purpose |
|-------|---------|
| `run-interior-layout` | Furnished interior layout portfolio from a DWG, DXF, or vector PDF plan |

## Using Skills

Agents offer skills by name and follow the loaded procedure. Ask, for example: *"Use `define-requirement` to write a requirement for X"*.

### Skill Structure

```text
agentic/skills/<category>/<skill-name>/
├── SKILL.md      the procedure, with name and description frontmatter
├── references/   files the procedure reads on demand
└── scripts/      deterministic steps, only when it has them
```

Nothing else sits at the top level.

## Creating a New Skill

1. Choose one category: `core`, `productivity`, `factory`, `auxiliary`, `content`, `testing`, or `civil`.
2. Copy `agentic/templates/skill-template.md` to `agentic/skills/<category>/<skill-name>/SKILL.md` and fill it in.
3. Run `review-component` and resolve every mismatch.
4. Sync: `uv run agentic/scripts/sync_vendors.py claude codex`.
