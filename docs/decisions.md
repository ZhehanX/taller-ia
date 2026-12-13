# Decisions

Why taller-ia is built the way it is, and the facts about LAMB, the
kb-server and Ollama that those choices rest on. Code comments cite the IDs
used here; read the entry before changing code that cites it.

| ID in the code | Where it is here |
|---|---|
| `T1`–`T29` | [This tool's decisions](#this-tools-decisions) |
| `8A`, `8B`, `8C` | The retrieval options, under [T8](#t8--retrieval-runs-in-the-tools-own-lamb-kb-server) |
| `D1`–`D7`, `C6`–`C20` | [Carried over from the old branch](#carried-over-from-the-old-branch) |
| `plan §0.1`, `§1`, `§8` | [External facts](#external-facts) |
| `G1`–`G7` | [Goals](#goals) |
| `plan Phase N`, `§9` | [Phase log](#phase-log) |
| `Q2`–`Q10` | [Open questions](#open-questions) |

**Background.** The AI Workshop started as a branch inside LAMB
(`AI-workshop`, PR #515). On 2026-10-20 the supervisor advised against a PR
into all of LAMB, which they could not accept, and suggested an independent
project on lamb-tool-template that connects to a LAMB assistant. That branch
is frozen and is "the old branch" in comments: the panel, wizard, feedback,
retention and calculator code were ported from it.

**Keeping this file true.** When you make a choice a later reader could
reasonably make differently, add an entry in the same change and cite its ID
in the code. When a decision changes, strike the old text through, say what
replaced it and when, and keep the entry: an ID in the code must always
resolve. T16 exists because a choice made in Phase 6 was never written down.

---

## This tool's decisions

### T1 — LAMB is a transparent engine

Every request goes to one published LAMB assistant, the **engine**, with an
empty system prompt, an empty prompt template and `no_rag`. With those
settings LAMB's `simple_augment` passes the messages through unchanged, so
what the tool sends is what the model receives.

This is undocumented LAMB behaviour, not a contract. It is pinned by
`tests/contract/test_lamb_transparency.py` (against a debug twin of the
engine, see [External facts](#lamb)) and by the version pairing in the
README. Re-run the contract test whenever the LAMB version changes.

Setting up an engine on LAMB 0.8: the assistant form pre-fills the
organisation's default system prompt and template, which must be cleared by
hand; hyphens are removed from assistant names (`taller-engine` becomes
`taller_engine`); an assistant created through the API must be published
with a second call.

### T2 — The student's assistant is tool data

The assistant a student builds (instructions, document, tools) is a row in
`student_assistant`, not a LAMB assistant. The creator API key can only list
and call published assistants, not create or delete them.

### T3 — The tool assembles the whole context, with a trace

Instructions, document, excerpts, tool calls and results, and history are
all put together by `app/workshop/assembler.py`, which also returns a trace:
every message split into segments tagged with their source (`instructions`,
`document`, `retrieval`, `tools`, `history`, `user`, `scaffold`). Invariant:
for every message, its segments joined in order equal its content. Text the
tool adds itself (headings, separators, truncation notes) is a `scaffold`
segment and is shown too. The `request_body` the panel shows is the payload
exactly as encoded and sent (`lamb_client.encode_payload`); the panel never
rebuilds it.

Why: this is the panel's data source. It cannot show anything that was not
sent, or hide anything that was. The message layout is in the assembler's
docstring.

### T4 — Tool calls are text the model writes

The system message tells the model how to write a call. The tool parses the
call out of the reply, runs it, appends the call (assistant) and the result
(user), and calls LAMB again, at most `MAX_TOOL_ROUNDS` (3) times. Once a
complete call has been read the LAMB stream is closed: whatever the model
would have invented after it is neither read nor shown. A malformed call is
treated as the final answer (`tool_malformed` event); an unknown tool gets
an error result back.

Why: LAMB's facade forwards no `tools` and has no `tool` role (the contract
test checks this). For the student it is also the lesson: a tool call is
text the model writes.

Two formats (`WORKSHOP_TOOL_CALL_STYLE`):
- `tag` (default): `<tool name="calculator">17*23</tool>`
- `qwen`: `<tool_call>{"name": …, "arguments": …}</tool_call>`, Qwen's own format.

Measured with `scripts/tool_compliance.py` (10 questions, real LAMB,
`qwen3.5:9b`, 2026-10-22): `tag` 10/10, about 13 s per question. `qwen` was
5/10 at first, because the model often stops right after the JSON without
`</tool_call>` (it does this when called directly through Ollama too). After
the parser started accepting an unclosed call that ends the reply it was
10/10, at about 3.3 s per question. The default is still `tag`; see
[Open questions](#open-questions).

Rejected: native function calling. It would need LAMB to forward `tools`.

### T5 — Three replaceable interfaces

`Retriever`, the tool protocol (`TextToolProtocol`) and the trace store
(`LocalTrace`), in `app/workshop/ports.py`. The assembler, chat flow and
panel depend only on these, so an implementation can change without
touching them: unit tests use a fake `Retriever`, the tool uses
`KbServerRetriever`.

### T6 — The frontend is a SvelteKit SPA served by FastAPI

SvelteKit with `adapter-static` (`fallback: 'index.html'`,
`paths.base = '/workshop'`, no SSR), Tailwind 4 and svelte-i18n. FastAPI
serves `frontend/build` at `/workshop`, and the API at `/workshop/api/*` is
included before that mount. The SSE frame types are the old branch's:
`observability`, `tool_event`, `error`, plus OpenAI-style content chunks.
The old protocol's `tool_messages` frame is never sent, because history is
assembled on the server.

Why: the ported components depend on SvelteKit (`$app/*`), and LAMB's own
frontend is SvelteKit, which keeps merging back into LAMB possible.

### T7 — The template's security core is not modified

`app/lti/*` and `app/sessions.py` stay as the template ships them. The
template calls them the security boundary, and leaving them alone keeps
template updates and a later merge simple.

Consequence: the template reads the session cookie before the header (see
[Template](#template)). The SPA works around that instead of changing
`sessions.py`. Reading the header and query before the cookie is worth
proposing to the template upstream.

### T8 — Retrieval runs in the tool's own lamb-kb-server

Option **8C** of the plan: a lamb-kb-server instance runs next to the tool,
and only the tool manages it: create collections, ingest, query, delete. The
image is pinned by digest
(`ghcr.io/lamb-project/lamb-kb:v0.7@sha256:5773572f…`), which has the same
source tree as `lamb-kb-server-stable/` in LAMB `874f5cd`.

Why: the supervisor's answer of 2026-10-21. It is the same component LAMB
uses, so what students see is how LAMB's RAG actually works, with no change
to LAMB and no retrieval written from scratch.

- Embeddings: `bge-m3` through Ollama by default. `scripts/compare_embeddings.py`
  (5 Catalan and Spanish Wikipedia articles, 309 chunks, 10 questions)
  found the right excerpt in the top 3 for 10/10 questions with `bge-m3`,
  against 2/10 with `nomic-embed-text`.
- The embedding model is fixed when a collection is created. Changing it
  means re-creating the collections and ingesting again.
- Do not use the separate `Lamb-Project/lamb-kb-server` repository. It is
  older than LAMB's copy and has diverged from it.
- Rejected: **8A**, adding knowledge-base search to LAMB's public API, and
  **8B**, embeddings + BM25 + sqlite-vec written into the tool.

### T9 — The tool is the kb-server's only client

The kb-server has one shared bearer token, no per-user access control, and
serves uploaded originals under `/static` without authentication. So:

- it has no published port (in development only `127.0.0.1:9190`, for
  host-side tests and scripts);
- its token is a strong random value;
- a collection id is only ever read from the tool's database
  (`kb_collections`), never taken from a request;
- the `file_url` / `source` links in chunk metadata never reach a browser.

This keeps the principle of the old branch's S1 fix, where a student could
read other students' knowledge bases.

### T10 — ~~One course collection per activity~~ (superseded by T15, 2026-10-24)

~~Teachers upload course material into one collection per activity, which
step 3 searches; a student's own document gets a collection only if needed.~~
Only student collections remain. Migration 4 moved the old course
collections to `kb_trash`.

### T11 — Development environment

A local upstream LAMB 0.8 (`874f5cd`) with the author's own account,
creator API key and engine assistants; a local Ollama for chat and
embeddings; `qwen3.5:9b` as the chat model, which fits in 12 GB of VRAM at
a 32k context. No paid API. The pilot will use a real LAMB instance and a
service account instead (Phase 9, Q2, Q7).

Why: development does not wait on anyone, only test data is on the machine,
and the pilot re-creates its collections anyway, so a different embedding
model there costs nothing.

### T12 — Step 2 puts the whole document into the context

The student's document, as extracted text, goes whole into the system
message: it is not chunked or searched. If it does not fit, it is cut
(T14). Only the extracted text is stored, never the file. In the old branch
step 2 ingested the document into a knowledge base, and step 3 queried it.

Why: it matches the proposal's wording ("this document becomes content the
assistant can use"), and whole document vs a few excerpts is itself a
teaching point. The other half of this decision (step 3 searches a teacher's
course collection) is superseded by T15.

### T13 — The engine assistant is a deployment setting

`engine_model` and `engine_context_tokens` are set on `/admin`. Teachers do
not pick an assistant. `/v1/models` returns only `lamb_assistant.<id>`, with
no names, and lists every published assistant the key's owner can see,
including the debug twin. A teacher could pick the twin, which only echoes
the messages back. The twin's id appears only in test environment variables.

### T14 — The tool keeps the request inside a context budget

LAMB passes no `num_ctx` to Ollama. When the input is too long, `llama3.2`
silently drops its start (the student's instructions go first), and
`qwen3.5:9b` returns an error that LAMB wraps as an answer. Either way the
panel would be wrong. So the tool budgets each request itself:

- Budget = `engine_context_tokens` × 0.85 − 3072 (reserved for the answer
  and the thinking). With the default 32768 that is 24780 tokens.
- When over budget, in this order: replace the results of earlier tool
  rounds with a note, oldest first (T16); truncate the document, ending on
  whitespace where possible and adding a `[Document truncated: …]` note;
  drop the oldest exchanges whole. If it still does not fit, raise
  `ContextOverflow`: HTTP 413, nothing is sent or stored.
- Every cut is recorded in the trace and shown in the panel.
- Counts are **estimates**, because LAMB reports no usage for Ollama
  (`-1`): tiktoken `o200k_base` × 1.15, with digits counted one token each
  (Qwen gives every digit its own token, so tables of numbers cost about
  1.5× the o200k count), plus 5 tokens per message and 16 per request.
  Calibrated against `qwen3.5:9b` with `scripts/calibrate_tokens.py`.
- On the host, set `OLLAMA_CONTEXT_LENGTH=32768`. Ollama's default is 4096.

### T15 — Steps 2 and 3 use the same document, the student's own

The author's decision, 2026-10-24.

- The text extracted in step 2 (the same text that goes into the context)
  is also ingested with `simple_ingest` (1000 / 200) into a collection of
  that student's own. There is one collection per student, activity and
  document: `student-<sha1(guid, link, user)>-<random>`, owner
  `taller-ia:<guid>:<link>:<user_id>`. A new document gets a new collection.
- Step 3 searches only that collection. With no document, step 3 is empty
  and does not block the student. There is no teacher material, and the
  `/course-kb` page is gone.
- Retrieval asks for 10 candidates with threshold −1 and marks the top 3
  (`RETRIEVAL_K`) as selected. The panel shows them all and where the cut fell.
- The step 5 switch (`rag_mode`), once the document is connected in step 3:
  **on** sends only the excerpts, without the document; **off** sends the
  whole document and also withdraws `kb_search`, so the two runs differ in
  that one thing (the old branch's C10). Not connected: the whole document
  goes, and step 4's `kb_search` still works. A new document starts out not
  connected.
- Removing or replacing a document, a teacher's purge and retention all
  delete the collection through `kb_trash`. If the kb-server cannot be
  reached, the deletion is retried at startup and once a day, whether or not
  retention is on.
- The consent notice says the document text also goes to the kb-server;
  the consent version became `taller-ia-2026-10-24`.

Why: comparing the whole document with a few excerpts of the *same*
material is more direct than comparing two different materials. When a long
document is truncated, retrieval can still find the part that was cut.
Cost: the document is stored in one more place, which the consent notice and
retention cover; step 3 waits a few seconds for chunking and embedding;
teachers cannot prepare material for the class.

### T16 — Tool rounds are part of the history

The author's decision, 2026-10-24.

Later turns resend each earlier tool round as the model wrote the call and
as the result went back, followed by the model's last reply. These are
stored apart from what the student saw: `turns.tool_rounds`
(`[{name, call, result}]`) and `turns.last_reply` (migration 5).
`assistant_content` is still the visible text (the words before each call,
then the last reply), and the chat, dashboard and feedback read only that.

When the budget is tight, the oldest results are replaced first by
`<tool_result name="…">[Earlier result left out to make room.]</tool_result>`.
Results shorter than the note are left alone, and the current turn's own
rounds are never replaced. Turns stored before migration 5 have no rounds and
are sent as before.

Why: Phase 6 had kept only the visible text in history. That was never
recorded as a decision, it was the opposite of the old branch, and in the
panel it looked like a bug. Chat APIs and common frameworks keep calls and
results, and trim old results only when the context runs short. Without them
later turns do not know what was already computed, and the history shows
numbers given with no call behind them, which is a bad example for the
model. Cost: more tokens per turn, hence the elision order in T14.

### T17 — The panel is grouped by source, and every message has a receipt

The author's decision, 2026-10-27.

The panel used to list the request message by message, with the chat below
it. Each turn added two more messages to the list, so after a few turns the
student scrolled past the whole panel to reach the chat input. Now:

- Wizard, chat and panel sit side by side. Each scrolls on its own, inside
  one shared height (they stack on a narrow screen).
- The panel's header stays in place: which request it shows, the budget
  (T14) and a bar of what the request is made of. When earlier messages
  pass 40% of it, the header says that a new conversation would clear them.
- The body has one row per kind of content, in the order the model reads
  it (`contextRows`): instructions, document and tools (the system
  message), then all earlier messages as **one** row split into turns,
  then the excerpts, the student's message and this turn's tool rounds.
  The workshop's own text (`scaffold`) goes with the part it introduces.
  Every segment is still shown, so nothing sent is hidden (T3). Rows are
  `<details>`, one open at a time; the step's own row opens by itself
  (instructions in step 1, document in step 2, tools in step 4).
- Under each of the student's messages, a receipt ("What was sent · about
  N tokens · 3 excerpts · 2 tool calls") opens that request in the panel.
  A message sent in this page keeps its frame; an older one loads its trace
  (`GET /traces/{id}`, `frameFromTrace`). `GET /state` gives each turn's
  `tokens` and `tool_calls` for the receipt. The tool calls counted are the
  message's own (`tools` segments tagged `tool_round: call` in its last
  request), not the ones resent with the history, so the count matches the
  panel's "Tool calls and results" row. Sending a message goes back to the
  latest request.
- The A/B comparison (D3) is a tab of the chat card instead of a card of
  its own.

Why: the panel's length no longer depends on the conversation, and the
chat input stays on screen. Grouping by source also shows more plainly
what a request is made of; the raw JSON is still one click away.

### T18 — Step 5 can let the model read less

The author's decision, 2026-10-27.

Step 5 offers "Tokens the model can read": all (the T14 limit, 24780 by
default), 8000, 4000 or 2000. A cap sets the input limit directly
(`Budget.input_cap`); the reserve for the answer stays, because the real
model still thinks. The tool really cuts the request to it, in T14's order,
so the panel still shows what was sent and the model never sees what was
left out.

- `/preview` and `/chat` take `input_cap`, as they take `rag_mode`. The
  server keeps only a listed value below the real limit and ignores
  anything else, so a cap can only lower the limit, and the engine's size
  stays a deployment setting (T13). `/state` lists the caps that apply.
- The cap is recorded in each trace's `budget`, so a receipt (T17) shows
  the cap its request ran under, and the panel's header says the limit is
  an experiment, not the model's size.
- It is page state, like the A/B switch: a reload goes back to all. It
  applies to the previews of every step, so the panel stays true to what
  the next message would send.
- When the cap is what a request ran into, the 413 (and a tool round's
  overflow) adds a hint pointing at step 5.
- 2000 is the smallest cap: the tool instructions take about 150 tokens,
  and a `kb_search` round about 850.

Why: without it, the budget's cuts were built (T14, T16) but almost never
seen. They take a document of 30–40 pages, or dozens of turns at six
messages a minute. Filling the context instead (long sample documents,
filler turns) was rejected: each turn would resend about 25k tokens, which
takes 16–19 s or more on the development model and queues a class on one
Ollama; filler would be stored as the student's work, and what got cut
would be the filler, not their own material. With a cap the requests get
smaller, and a few pages are enough to see the document cut, and then, with
the knowledge base on, retrieval finding the part that was cut (T15).

### T19 — A test deployment on one AWS Lightsail instance

The author's decision, 2026-11-23. It answers part of Q7 for a test
deployment only; the pilot's servers are still open.

Only the tool side is deployed: the tool, its kb-server, an Ollama with
`bge-m3` for the kb-server's embeddings, and Caddy for HTTPS, all on one
Lightsail instance (`medium_3_0`: 4 GB, 2 vCPU, 80 GB disk, USD 24 a month)
in eu-north-1, the AWS project's only Region. LAMB and the chat model are
an existing LAMB instance's (Q2), set on `/admin`. Files:
`docker-compose.aws.yaml` and `deploy/Caddyfile`.

- Embeddings run on the CPU. `bge-m3` stays the model (T8), so step 3's
  results match development; a document is embedded once, on upload.
- HTTPS with Caddy and an automatic certificate on the instance, not a
  load balancer. The host name is `<static IP with dashes>.sslip.io` until
  there is a real domain; changing it means changing `PUBLIC_BASE_URL` and
  `SITE_ADDRESS` and registering the new launch URL in the LMS again.
- Only Caddy publishes ports (80, 443). The tool's 8080 is dropped, and the
  kb-server and Ollama publish nothing (T9). The instance firewall opens
  22 only to the deploying machine and Lightsail's browser SSH.
- SQLite stays on the instance's ext4 disk (`./data`), where WAL is safe.

Why: cheapest option that keeps T8 and T9 as they are. An EC2 instance of
the same size (t4g.large, 40 GB gp3, public IPv4) costs about USD 57 a month
in eu-north-1 (Price List API, 2026-11-23); a GPU for the chat model would
add USD 400 a month or more.

### T20 — Who a request acts for, and the template entry points removed

2026-11-24, from the code review of 2026-11-14 (X2, X3, X11, X36).

- **The template's student chat is removed** (`/chat`, `/chat/send`,
  `chat.html`, `chat.js`; X2). Students never land there, but any session
  could call `/chat/send`, which skipped consent, the rate limit, the context
  budget, the `[Ollama Error]` check and retention. `tests/e2e_full.py` now
  covers the grade round trip without it. `/waiting` moved to
  `lti_launch.py`. The `messages` table stays in the schema; the purge
  deletes what was written to it.
- **The header, not the cookie** (X3). The template reads the
  `tool_session` cookie first, and that cookie is `SameSite=None`, so a form
  on any site could post to `/dashboard/purge` or `/grades/set` as the
  teacher. `app/auth.py` gives the workshop API and every route that
  changes something the session from `X-Session-Token` alone, through
  `sessions.resolve_session` (T7: the template's file is not changed).
  Page loads (`GET /setup`, `/dashboard`) keep the template's lookup.
- **The API checks what the launch only redirected for** (X11): for a
  student, an activity that is not set up answers 409 `not_configured`, and
  "teacher first" 403 `teacher_first`. Instructors are recorded at launch in
  their own table (migration 6), so "teacher first" no longer depends on
  the sessions table, which a cleanup of expired sessions would empty.
- **A launch without `user_id` is rejected** (X36) with a 400 that says
  why. LTI 1.1 only recommends `user_id`, but every such launch would share
  one user row and one student's work. Moodle always sends it.

### T21 — Model calls are async, queued in the tool, and limited per student

2026-11-24, from the code review of 2026-11-14 (X4–X7), where each was
measured: a 3 s kb-server held every other request for 3–10 s, 45 students
waiting for the model filled the 40 threads, and Stop left the call to LAMB
running and the turn `pending`.

- **Async streams** (X6, X5). `lamb_client.stream` and `acomplete` use
  `httpx.AsyncClient`; the chat stream is an async generator. When the
  student presses Stop the browser drops the connection, Starlette (ASGI
  spec 2.3 under uvicorn) cancels the stream, the connection to LAMB is
  closed and the turn is stored as `aborted`. Waiting for the model holds no
  thread, and formative feedback awaits its call too.
- **Blocking work in threads** (X4): the kb-server calls of `/preview`,
  `/probe` and the chat's setup, a kb_search tool run, and document
  conversion. The chat's database writes stay on the event loop: they take
  milliseconds, and an await between storing the answer and marking the
  turn finished could be cancelled half-way. The thread pool is 100
  (`WORKSHOP_THREADS`) instead of anyio's 40.
- **A queue in the tool** (X5): at most `WORKSHOP_MAX_MODEL_CALLS` (4)
  requests at the model at once, chat and feedback together. LAMB's timeout
  runs from when a request reaches it, so requests that queue inside Ollama
  time out; here the wait does not count, and a `queue` frame tells the
  student how many are ahead. Set it to `OLLAMA_NUM_PARALLEL`; 0 is no
  limit. One process only: the limit is per tool process.
- **Limits per student** (X7): feedback 3 per 10 minutes and 20 a day
  (`WORKSHOP_FEEDBACK_PER_10_MINUTES`, `WORKSHOP_FEEDBACK_PER_DAY`), step-3
  test questions 10 a minute and 200 a day (`WORKSHOP_PROBES_PER_MINUTE`,
  `WORKSHOP_PROBES_PER_DAY`), counted from what they store, failed feedback
  included. Both are stored only when they finish, so each also runs one at
  a time per student. A 429 carries `reason` (`minute`, `day`, `feedback`,
  `running`) for the SPA to word.

### T22 — The request is stored and sent once; segments are slices of it

2026-11-24, from the code review of 2026-11-14 (X9, X18, X20).

- **Format 2 of a trace** (X20). A trace carried the messages three times
  (`messages`, every segment's `text`, `payload`) and the observability
  frame six (plus the old branch's `system_instructions`, `user_input`,
  `rag_context`, `retrieved_sources`, `final_llm_messages`): for an 83 KB
  document, a 249 KB trace, a 499 KB stream per turn and a 249 KB preview
  after every pause in typing. Now the payload is there once, exactly as
  sent (`payload` in a stored trace, `request_body` in a frame), and each
  segment is `start`/`end` in one of its messages, counted in UTF-16 code
  units so the SPA's `String.slice` reads the same text Python wrote. The
  segments of a message tile it, so "the segments joined are the message"
  (T3) holds by construction; `assembler.segment_texts` and the SPA's
  `segmentsOf` read both formats, because traces stored before this keep
  their texts.
- **The "result" frame only adds** who answered and why the answer ended;
  the SPA merges it into the last "request" frame, which is the request
  that was answered.
- **`finish_reason`** (X18) is read from the stream, stored in the trace
  and shown: "length" means the answer was cut off at the model's output
  limit, which the chat and the panel now say.
- **LAMB's own error text stays out of the student's copy** (X9): the
  stored trace keeps `error.detail` (a 422 carries a traceback) for the
  logs; `GET /traces/{id}` leaves it out.

### T23 — What counts as an answer, and what the chat says is not history

2026-11-24, from the code review of 2026-11-14 (X14–X17, X35).

- **An empty reply is a failed turn** (`empty_answer`, X14). Stored as an
  answer, the assembler dropped the empty assistant message from the next
  request, which then carried two user messages in a row. Also when the
  empty reply comes after a tool round.
- **A call after the last tool round is not an answer** (X15). Calls are
  still caught in the last round, and one found there is neither run nor
  shown: a `tool_limit` event, and the turn fails (`tool_limit`) with what
  the student saw before the call. It used to be shown raw, as the answer.
- **Text is held back only while it may become a call** (X16): after
  `<tool`, only whitespace and `name=`, or `_call>`, keep it held.
  `<toolbar>` streams like any text, and `tool_malformed` is sent only when
  a real call start was not finished.
- **The chat marks what is not history** (X17). A stopped answer, a failed
  turn and one with no answer yet are never sent to the model again, so
  the chat says so under each. `fail_turn` stores what the student had seen
  of the answer, so a reload shows it again, with the same note.
- **The text tool protocol** (X35): the name may be in single quotes, and
  a `</tool_result` inside a result (a document quoting the format) is sent
  as `<\/tool_result`, so a result cannot end early.

### T24 — What is kept about a student, for how long, and who can delete it

2026-11-24, from the code review of 2026-11-14 (X8, X10, X13). The author
decided that removing the document also removes it from the stored
requests. The consent notice says all of this, so `CONSENT_VERSION` is now
`taller-ia-2026-11-24` and every student is asked again.

- **Removing or replacing the document** (X8) also takes it out of what
  was stored with it (`retention.forget_document`): the step-3 test
  questions are deleted; in every stored request the document's text, its
  excerpts and kb_search results become a short note
  (`LABELS["removed"]`), and so do the kb_search results resent as history
  and those quoted in a feedback run. The conversation itself, the
  student's messages and the model's answers, stays. A request changed this
  way is marked `redacted` and the panel says it is no longer exactly what
  was sent; its token counts stay those of what was sent.
- **One student** (X8). The teacher can delete one student from their page
  on the dashboard: their work, enrollment, grade row, sessions, then the
  person. The student can delete their own work from the bottom of the
  wizard, or from the notice when work is kept under an earlier one; that
  also withdraws their answer to the notice. Their enrollment and grade
  row are the teacher's record and stay.
- **How long** (X13). Every day: sessions a day after they end; users no
  row refers to any more, with their name and email (not in their first
  hour, when a launch is under way). With `WORKSHOP_RETENTION_DAYS`, also
  the enrollment and grade row of a student whose work is gone and who has
  not launched for that long. Every consent decision is logged
  (`consent_log`, migration 7) and goes with the student's work.
- **Tokens off the URL** (X10). The access log shows `session=[hidden]`,
  every response says `Referrer-Policy: no-referrer`, and the wizard moves
  the token from the address bar to the tab's sessionStorage, so a reload
  still works and the URL keeps only `lang`. There is no logout: a session
  ends after 8 hours.

### T25 — Formative feedback reads only what it can see, on the rubric's scale

2026-11-24, from the code review of 2026-11-14 (X21–X25, X28, X29). The
validity of the feedback (does it agree with the teacher, RQ4) is still a
research question; these make it at least consistent with the rubric and
with the tool's own principle that every call shows what it sent.

- **The rubric owns the scale** (X21). A level the rubric has decides the
  score; a score alone is held to the criterion's range and gets the
  nearest level; a level the rubric does not have is replaced the same
  way. There is a total only when every criterion has a score. 10 / 4, or
  "Basic" with 10, no longer reach the student or the dashboard.
- **The work is cut like the context** (X22): to what the engine can read
  (the chat's T14 limit) less the instructions, first the tool results
  (the calls stay), then the end of long answers, then turns from the
  middle; the build, the reflection, the first and the last turns always
  stay. It was 8000 characters keeping head and tail, which dropped the
  conversation itself. kb_search results are never quoted, only counted:
  their text is the document's (and it keeps X8's removal simple). What
  was left out is recorded in the run's trace.
- **Only observable evidence** (X23). The default rubric's levels now ask
  for what the transcript carries; the instructions say that what the
  student saw in the panel counts only as far as the reflection describes
  it.
- **The work is quoted as data** (X24) between `<<<WORK` and `WORK>>>`,
  and the model is told that text in it asking for a score is not
  evidence. That reduces, not removes, the effect of a student writing to
  the grader, so the dashboard says the suggestion can be influenced.
- **The feedback run has a receipt too** (X25): the student can open what
  the run sent and what the model answered under the feedback card; the
  teacher's page shows what the latest run sent next to the whole work.
- **No completion proposal** (X28). The template's "Proposed" column
  (answered messages / `min_turns`) is gone, with the setup field.
- **One wording of the reflection questions** (X29): the English locale's.
  `evaluation.DESIGN_QUESTIONS` tells the model the question the student
  read, and a test keeps them equal; the frontend's unused copy is gone.

### T26 — The server's words in the four languages

2026-11-24, from the code review of 2026-11-14 (X26, X27).

- **Errors carry a code** the SPA words in the student's language; the
  English `detail` is the fallback (`frontend/src/lib/workshop/errorText.js`).
  A 429 has a `reason`, a not-ready 409 a `reason` (engine missing, the
  document's search state), an overflow its numbers and whether the step-5
  cap was the limit, an upload error the size or the accepted types; a
  failed turn's `error` frame and a failed feedback run have their kind and
  a `hint_code`, and feedback notes (`cut_off`, `partial`) have codes.
- **The server's pages** (the waiting page, the teacher's setup, dashboard
  and student pages) come from `app/locales/<lang>.json` through
  `app/i18n.py`: the LMS language (`?lang=`, which the pages pass on in
  their links), else the browser's, else English. The waiting page says
  which of the two it waits for (`?reason=`). /admin stays in English: it
  is for whoever deploys the tool. The rubric checker's own messages
  (`RubricError`) stay English too, inside a translated sentence.
- **The default rubric in four languages** (X27,
  `app/workshop/default_rubrics.py`): the same weights and scores, level by
  level. Setup shows the one in the teacher's language, and "Reset to the
  default rubric" can load any of them. Criterion and level names reach the
  student's feedback card in the language the teacher saved.

### T27 — Limits at the edges: the admin login, uploads, the token calibration

2026-11-24, from the code review of 2026-11-14 (X19, X30–X32).

- **The token calibration is a setting** (X19): `/admin` takes the factor
  (engine tokens per o200k token) and whether the model's tokenizer gives
  every digit its own token. Blank, it is the qwen3.5:9b calibration of
  T14. A pilot on another model (Q7) measures it with
  `scripts/calibrate_tokens.py` and sets it there, with no code change.
- **The admin login** (X30, X31) compares credentials as UTF-8 bytes (a
  non-ASCII username was a 500), refuses every attempt from an address
  after 5 failures in 15 minutes (in memory, per process), and sets its
  cookie `Secure` once `PUBLIC_BASE_URL` is https.
- **Uploads** (X32) are refused by their `Content-Length` before they are
  read (413 over 10 MB plus the multipart framing; 411 without a length,
  which browsers never omit for a form), and extracted text over 300,000
  characters is refused (`too_long`): about 100,000 tokens, four times what
  the development model reads, and some 375 excerpts to embed.

### T28 — The chat renders Markdown without inserting HTML

2026-11-24, from the code review of 2026-11-14 (X33, X34).

- **Answers as Markdown** (X33). Chat models write `**bold**`, lists and
  tables, which the chat showed with their asterisks and pipes. A small
  parser (`frontend/src/lib/workshop/markdown.js`) turns an answer into
  plain data, and `Markdown.svelte` renders it with ordinary elements:
  paragraphs, headings, fenced code, lists, tables, bold, italics, inline
  code, and links to http, https and mailto only. No HTML string is ever
  inserted (`{@html}` is not used anywhere), so a reply cannot bring markup
  or scripts, and no Markdown or sanitizer library is added. The student's
  own messages and the observability panel stay raw text: in the panel
  that is what was sent.
- **The message box** is a textarea that grows: Enter sends, Shift+Enter
  starts a new line, and Enter does nothing while an input method is
  composing (`isComposing`, keyCode 229), so choosing a Chinese character
  no longer sends the message.
- **No disabled sandbox row** in step 4 (X34): the tool is not offered
  (D7), so it is not shown either.
- **The comparison card renders the answers the same way** (2026-12-09).
  `RagComparison` still printed them as plain text, so the step-5
  comparison showed the asterisks the chat no longer shows; it now uses
  `Markdown.svelte` too.
- **The G4 end-to-end check reads the stored answer** (2026-12-09). With
  the chat rendering Markdown, its text is no longer the model's: in the
  debug twin's echo, `** %` in the calculator's description showed as
  `* %`, and `tests/e2e_workshop.py` failed G4 although LAMB had received
  exactly the payload the panel showed (the stored answer and the stored
  payload were compared directly). The test now takes the answer from
  `GET /workshop/api/state`, as the tool received and stored it.

### T29 — How the tool runs: not root, a real health check, kept connections

2026-11-24, from the code review of 2026-11-14 (X37, X40).

- **Not root** (X40). The image has a user `tool` (uid 10001). The
  entrypoint (`docker/entrypoint.sh`) starts as root only to give it
  `/srv/tool/data`, which a volume made by an earlier image, or by Docker,
  owns as root; then it drops to `tool` with `setpriv` for good. Existing
  development volumes and the AWS bind mount (T19) keep working.
  `.gitattributes` keeps the script LF on a Windows checkout, and the
  Dockerfile strips CRs anyway.
- **`/healthz` checks the database** and answers 503 when it does not
  answer; the image's `HEALTHCHECK` uses it. `?deep=1` also asks LAMB
  (`/v1/models` with the key) and the kb-server, for whoever runs the tool;
  a service not configured yet is not a failure. LAMB is not in the
  HEALTHCHECK: a LAMB outage must not restart the tool.
- **One database connection per thread, kept** (X40): about ten calls per
  request each opened and closed their own (2,000 lookups: 1,040 ms, against
  7 ms kept). Only the thread that owns a connection touches it, closing
  included: closing another thread's connection mid-statement crashes the
  process (seen in the tests while building this). Each `with get_conn()`
  is still one transaction, rolled back on an error.
- **Lifespan** instead of FastAPI's deprecated `on_event`.
- **Dead code** (X37): the old branch's per-step snapshots (D2), the
  `tool_messages` frame, `composeReflection` and `REFLECTION_QUESTIONS`
  (T25), `kb_client.delete_file`, `MAX_COMPARISON_TURNS`; with them the 12
  svelte-check errors of their tests, and the 2 of the feedback card's test,
  so `npm run check` reports none. `ingest_file` and `ingestion_job` stay:
  the KB contract test and `scripts/compare_embeddings.py` use them.

---

## Carried over from the old branch

`D` IDs are the design gaps found when the old branch was reviewed. `C` IDs
are decisions from its implementation plan. Only the IDs the code still
cites are listed, with how each was done here, which is sometimes simpler
than in the old branch.

| ID | Old branch | Here |
|---|---|---|
| D1 | The panel updated only after the answer | The `observability` "request" frame is sent before LAMB is called. `POST /workshop/api/preview` shows what the next message would send in steps 1–4, without calling LAMB. |
| D2 | The panel appeared only in step 5 | ~~Per-step snapshots~~ (never wired up, removed 2026-11-24, X37). `POST /workshop/api/preview` builds, after every pause in typing, the request the next message would make, so the panel shows steps 1–4 as they are built (the document's size in step 2, the tools in step 4); step 3 also shows the probe's candidates, step 5 the request and the result. |
| D3 | No way to compare with and without the knowledge base | The step 5 switch (T15) and `RagComparison`. **New conversation** (migration 3; only the current conversation is history) stops the "off" run from seeing the "on" answer; the comparison card warns when both runs are in the same conversation. |
| D4 | "Teacher first" was only a label | A per-activity `teacher_first` setting: students land on `/waiting` until someone who launched the activity as an instructor has submitted their own run (`store.teacher_has_tried`). The old per-owner rules (C13) were not ported. |
| D5 | Reflection was an empty text box | Three guided questions in step 6. The answers are stored as JSON in `reflections` and go into the feedback transcript. |
| D6 | Formative feedback showed scores | The scores sit behind one toggle in `FormativeFeedback`. The total is computed by the tool from the rubric weights, not taken from the model, and only when every criterion is scored on the rubric's scale (T25). Feedback is never written to the gradebook. |
| D7 | `sandbox_exec` was an empty shell | Not offered, and since T28 not shown as a disabled option either. If it ever is: Pyodide in a Web Worker, so the server runs no student code. |
| C6 | Wizard language chain | `?lang=` (added at launch from `launch_presentation_locale`) → `localStorage.lang` → browser language → `en`. A guess is applied without being saved. |
| C7 | Minimal student shell | Title, activity name and the language switch; no navigation. The LMS provides the way back. |
| C8, C20 | Versioned consent; ask again when it changes | `service.CONSENT_VERSION`. A new version asks every student again. There is no per-activity opt-out here. |
| C9 | Retention by data category, with reminders | Simpler: off by default (extended by T24 on 2026-11-24: one student, the student themselves, the document in stored requests, sessions and people). With `WORKSHOP_RETENTION_DAYS`, a student's workshop data (assistant, document, conversation, traces, reflection, feedback, consent, KB collection) is deleted after that many days without use. A teacher can delete all student data of an activity at any time; "student" means enrolled by a student launch, so the teacher's own trial run stays and "teacher first" stays satisfied (2026-11-24, X12). Grades and enrollments are not touched. |
| C17 | The consent page asked LAMB which model would answer | The tool cannot see how LAMB resolves the model, so the teacher writes the model note in setup (`consent_model_note`). |
| C19 | Language switch in the student shell | en / es / ca / eu, saved to `localStorage.lang`. |

---

## External facts

Verified on 2026-10-20…24 against LAMB `874f5cd` (0.8) and `v0.7`, the
kb-server image above, and Ollama 0.40.6. They are not documented contracts:
check them again when a version changes. Code comments cite these as
`plan §0.1`, `§1` or `§8`.

### LAMB

- `/v1/chat/completions` keeps only `model`, `messages` and `stream`, and
  only `role` + `content` in each message. `tools`, the `tool` role and
  `temperature` are dropped. The same in 0.7, 0.8 and 0.9.
- An empty engine passes messages through unchanged (T1). A template of
  `{user_input}` would rewrite the last message to `"\n\n" + text + "\n\n"`.
- **Ollama failures arrive as normal answers.** A 400 (such as context
  overflow), a timeout or an empty reply comes back as HTTP 200,
  `finish_reason: "stop"`, with content `[Ollama Error] …`. When streaming
  it is one delta with that text, then `[DONE]`. `lamb_client` turns it into
  `LambError`, and a failed turn never becomes history. The timeout is
  LAMB's `OLLAMA_REQUEST_TIMEOUT`, 120 s by default.
- Other errors: internal exceptions → 422 with a traceback; 401, 403, 429
  and 503 are passed through.
- `usage` is −1 for Ollama, so token counts are estimates (T14).
- **No quota on the facade.** `/v1/chat/completions` does not check quotas,
  and usage is not logged for Ollama. The tool limits each student itself:
  `WORKSHOP_MESSAGES_PER_MINUTE` (6) and `WORKSHOP_MESSAGES_PER_DAY` (200).
  Over the limit it returns 429 and does not call LAMB.
- The model can be swapped for the organisation's default (not in the
  allow-list, an OpenAI failure, an Ollama 404). The answer's `model` field
  shows what answered. It is stored in the trace and shown as "Answered by".
- LAMB logs the first 100 characters of every message at INFO, and the
  full body at DEBUG. The consent notice says so (Q6).
- The Ollama connector forwards only `content`, so a thinking model's
  thinking is dropped. Thinking cannot be turned off through LAMB (`think`
  is not forwarded, and `/no_think` in the system message has no effect).
  While the model thinks, the stream sends nothing, so the student sees a
  few seconds of blank.
- `/v1/models` returns ids only (`lamb_assistant.<id>`), with no names.
- A creator API key needs the organisation's `api_access`. On 0.8 the
  system organisation reads `API_ACCESS_ENABLED` from the container
  environment at every start, and 0.8's compose file does not pass it in,
  so it needs a compose override.
- ghcr has no 0.8 image (`latest` is `v0.7`), so 0.8 has to be built from
  source with `--build`.
- The `debug-bypass` connector (the engine's debug twin) answers with
  `Messages:\n<json>\n\nBody:\n<json>`. When streaming it re-splits the text
  on whitespace, so the contract test uses `stream: false`.

### Template

- The session token is read from the `tool_session` cookie first, then the
  `X-Session-Token` header, then `?session=`. Every launch resets the cookie.
  In one browser, a teacher launch followed by a student launch turns the
  teacher's tab into the student. Hence the SPA sends only the header,
  with `credentials: 'omit'` (the template's own pages do the same now),
  and the e2e tests use a separate browser context per role. Sessions last
  8 h and cannot be renewed.
- On first boot the template seeds its runtime settings from
  `LAMB_API_BASE`, `LAMB_API_KEY`, `LTI_CONSUMER_KEY` and `LTI_SECRET` in the
  environment.

### kb-server

- One shared bearer token, read from `LAMB_API_KEY` *in the kb container*
  (with a public default if unset). No per-user access control. `/static`
  serves uploaded originals without authentication (T9).
- Similarity = 1 − cosine distance, so it ranges from −1 to 1. Results below
  the query's `threshold` are dropped, so the tool queries with −1 to show
  every candidate. Scores are not comparable across embedding models
  (`nomic-embed-text` scored wrong passages 0.7–0.8).
- Ingestion is asynchronous: the tool polls the job status.
- Collection names are globally unique (ChromaDB). Names include a hash and
  a random part, and a 409 is resolved by looking the name up.
- A chunk's `filename` metadata is the stored UUID name. The original name
  is found through `source`, which equals the file registry's `file_path`.
- `simple_ingest` ignores the file extension: extracted text stored under
  the original file name still chunks.
- Deleting a collection removes its vectors, stored files and records.
- Building the kb-server from source pulls an unpinned FastAPI that breaks
  it at import. Use the pinned image. (The same lesson is why the tool has
  `constraints.txt`.)

### Ollama (development machine)

- The default context is 4096 tokens unless `OLLAMA_CONTEXT_LENGTH` is set.
- `qwen3.5:9b` thinks for 120–380 tokens before each answer: short
  questions take 3–6 s warm, and an input of about 19k tokens 16–19 s. On
  open questions it sometimes thinks for more than 120 s and LAMB times out.
  That is the occasional failure of `tests/e2e_full.py` at "assistant
  streamed a reply"; it is not fixed.
- Without a `tools` parameter, a call the model writes stays in `content`.

---

## Not doing

- **A PR into LAMB** (#515): it will not be merged. Folding the tool back
  into LAMB is for later, following `docs/EXTENDING.md`.
- **8A / 8B** retrieval: see T8.
- **Native function calling, temperature experiments**: they need LAMB to
  forward parameters, and the supervisor prefers not to change LAMB. 0.8's
  LLM-access activity hands out keys to a LiteLLM gateway that may forward
  `tools`, but that bypasses the LAMB assistant. This is not verified; ask
  the supervisor before going that way.
- **LTI 1.3**: the template is LTI 1.1 (LAMB 0.9 has 1.3).
- **A code sandbox**: see D7.

---

## Open questions

Phase 9 (deployment and pilot) waits on Q2, Q6, Q7, Q8 and Q10. Everything
else can go ahead.

- **Q2** Which LAMB instance and version for the pilot? Who enables
  `api_access` there, and can there be a service account? Is `PLUGIN_BYPASS`
  enabled there (without it the contract test cannot run on the target)?
  Who registers the LTI tool in Moodle?
- **Q4** Does the repository stay a personal fork or move to the
  Lamb-Project organisation?
- **Q6** Who is responsible for student data, how long is it kept, and who
  reviews the consent notice? Data goes to the tool's SQLite, the kb-server
  (document text, chunks, vectors), LAMB (its logs) and LAMB's model provider.
- **Q7** Which servers run the tool and its kb-server? Local or external
  embeddings? Which chat model does the pilot use, and with what context
  length (that sets the T14 budget)? HTTPS with a public domain is required:
  the cookie is `Secure`, and `PUBLIC_BASE_URL` must be the URL the LMS sees.
- **Q8** Timeline: which term, course and teacher, and how many students?
  A single Ollama serves few requests at once, so a class asking together
  will queue.
- **Q10** What does the evaluation need to collect (surveys, pre/post tests,
  usage logs, panel interactions)? It may change the data model.
- **Tool-call format**: keep `tag` as the default, or switch to `qwen` (T4)?
  Both reach 10/10; `qwen` is about four times faster on `qwen3.5:9b`.

---

## Goals

The migration plan's completion criteria. Tests cite them (`plan G4`).

| ID | Goal | Checked by |
|---|---|---|
| G1 | A local LAMB 0.8 and mock LMS that start reliably | the key lists the engine and its debug twin on `/v1/models` |
| G2 | The template's own flow works in this repository | `tests/test_lti_launch.py`, `tests/e2e_full.py` |
| G3 | "A blank engine is transparent" has automated evidence | `tests/contract/test_lamb_transparency.py` |
| G4 | The panel shows exactly what is sent to LAMB | `tests/unit/test_assembler.py`; end to end, `tests/e2e_workshop.py` with the debug twin |
| G5 | Steps 1, 2, 4 and 5 work end to end, with the panel showing the input before the model answers | `tests/e2e_workshop.py` |
| G6 | Feedback, teacher side, teacher first, consent and retention ported | unit tests; the manual checklists are not done yet |
| G7 | Step 3 searches the student's document in the own kb-server, with every candidate shown | `tests/e2e_document_kb.py`, `KB_CONTRACT=1` contract tests |

---

## Phase log

What was built in each phase of the migration plan (cited as
`plan Phase N`).

| Phase | Done | What |
|---|---|---|
| 0 | 2026-10-22 | Local LAMB 0.8 with the engine (`qwen3.5:9b`) and its debug twin; mock LMS; Ollama context set to 32768 |
| 1 | 2026-10-22 | Repository from template `4ad73dc`; the template's flow working end to end |
| 2 | 2026-10-22 | Transparency contract test (T1) |
| 3 | 2026-10-22 | Assembler, trace, token estimates, LAMB errors; migrations and migration 1 (workshop tables) |
| 4 | 2026-10-22 | Frontend ported to SvelteKit; 6-step wizard; panel rewritten |
| 5 | 2026-10-22 | Steps 1, 2 and 5 end to end |
| 6 | 2026-10-22 | Text tool loop and calculator (T4) |
| 7 | 2026-10-22 | Formative feedback, teacher setup and dashboard, teacher first, consent, retention, rate limits |
| 8 | 2026-10-22 | Own kb-server (T8, T9), migration 2 (`kb_collections`), embedding comparison, new conversation (migration 3) |
| — | 2026-10-24 | Development stack in Docker; T15 (migration 4, `kb_trash`); T16 (migration 5) |
| — | 2026-10-27 | T17 (panel grouped by source, a receipt under each message); T18 (step 5 input cap) |
| 9 | — | Deployment and pilot: waiting on the open questions |

Not done from Phase 7: the manual test checklists (G6) have not been
rewritten or run, and the old dashboard's aggregate statistics were not
ported.
