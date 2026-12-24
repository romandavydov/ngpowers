# English Anti-Slop Patterns & Technical Writing Catalog

All anti-pattern examples are wrapped in code spans or fenced blocks so this catalog passes `ngpowers check-doc-slop --mode strict`.

## 1. Banned AI Buzzwords (Lexical Tells)

Replace inflated LLM vocabulary with plain, concrete engineering terms:

- **Vague hype:** `delve`, `tapestry`, `testament to`, `pivotal`, `vibrant`, `landscape`, `beacon`, `game-changer`, `paradigm shift`, `cutting-edge`, `ever-evolving`, `groundbreaking`
- **Consultant padding:** `seamless`, `seamlessly`, `holistic`, `synergy`, `leverage`, `empower`, `streamline`, `foster`, `underscore`, `embark`, `spearhead`, `robust and scalable`, `comprehensive solution`

| Slop | Direct Replacement |
| :--- | :--- |
| `Delve into the architecture` | Inspect `ngpowers/mcp/server.py` |
| `Seamless integration` | Connects over gRPC with mTLS |
| `Leverage existing utilities` | Call `load_config()` |
| `Robust error handling` | Retries 3 times with exponential backoff, then fails closed |

## 2. Throat-Clearing Openers & Chatbot Artifacts

Delete filler preambles and sign-offs:
- `It's worth noting that...`, `Importantly, ...`, `Notably, ...`
- `In today's fast-paced world...`, `In the realm of...`
- `Let's dive in`, `Let's explore`, `Needless to say`
- `In conclusion`, `To summarize`, `Hope this helps`, `Feel free to ask`

## 3. Structural Anti-Patterns

1. **Binary Contrasts:** Never write `It's not just X — it's Y` or `Not only does it A, but it also B`. State Y directly.
2. **Forced Rule of Three:** Do not pad every claim with three parallel adjectives (`fast, reliable, and scalable`).
3. **Superficial `-ing` Clauses:** Cut dangling participial commentary (`..., ensuring optimal performance and paving the way for future growth`).
4. **False Agency:** Prefer concrete actors (`ngpowers validate-prd rejects...`) over abstract nouns (`the architecture facilitates...`).
5. **Uniform Sentence Rhythm:** Mix crisp 6–10 word rules with 15–25 word explanations; split sentences > 45 words.
6. **Weasel Words Without Metrics:** Reject `fast`, `optimal`, `user-friendly`, `highly scalable` unless paired with numbers, units, or verifiable bounds on the same line.

## 4. Before -> After Examples (EN Docs)

### `SKILL.md`
```text
Before: This comprehensive skill empowers developers to seamlessly delve into codebase analysis, leveraging cutting-edge heuristics to ensure robust documentation quality.
After:  Audit and rewrite RU/EN Markdown artifacts (purpose.md, prd.md, walkthrough.md) using ngpowers check-doc-slop and a 50-point rubric. Keep SKILL.md <= 180 lines and preserve verified links.
```

### `postmortem.md`
```text
Before: It's worth noting that the incident underscored the pivotal importance of resilient queuing. Moving forward, we will leverage robust monitoring to empower faster recovery.
After:  Unbounded retry loops saturated the worker pool after DB failover at 14:12 UTC. Added a 3-attempt cap with jitter in worker/retry.go and an alert when queue depth exceeds 5,000 messages.
```

## 5. 2026 Structural Tropes & Register Preservation

Newer models emit fewer dead-giveaway words (`delve`, `tapestry`) and em-dashes, shifting tells toward structure:

- **Faux-insight hooks:** Delete dramatic teasers such as `This is the part nobody talks about` or `Here is what actually matters`. State the technical fact immediately.
- **Excessive hedging:** Trim weak qualifiers (`arguably`, `tends to`, `can be seen as`) when code or telemetry proves the behavior. State exact uncertainty (`unverified without load test`) when evidence is missing.
- **Unprompted bold headers & upbeat wrap-ups:** Do not wrap every paragraph in a decorative bold lead-in or end with generic optimism (`Exciting next steps ahead!`).
- **Voice & Register Preservation:** Keep neutral engineering tone for specs, PRDs, and ADRs. Do not replace formal slop with casual blog slang.
