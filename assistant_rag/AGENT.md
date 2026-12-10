# Stage 16 · Bounded recruitment tool calling

The local agent uses Ollama's native tool-call interface. The installed Qwen 2.5 7B reported tool support and returned a native call in a real probe. LangGraph was absent from the project environment. A native Python loop provides the state and conditional transitions this small workflow needs, without an additional dependency. The Stage 15 assistant remains available independently.

## Run locally

```sh
python -m assistant_rag.agent "How many reviewed posts are open overall?" --at 2026-12-09T18:00:00+05:30
python -m assistant_rag.agent "Find my open matches and check the deadline of the first returned post" --mode personalised --profile-id "$PROFILE_ID"
python -m assistant_rag.agent "Compare the reviewed qualifications for posts 3270 and 3275"
python -m assistant_rag.agent "What changed in the reviewed Section Head pay amendment?"
python -m assistant_rag.evaluate_agent
python -m unittest discover -s tests -q
```

Use `--profiles` for a separate local, private profile database and `--job-id` to bind a reviewed opportunity. Profile IDs are local lookup keys. The agent is a CLI tool. The frontend and archived HTTP interface were left intact.

## Code and execution

`agent_tools.py` is the registry. Each definition pairs a human-readable description, allowed and required inputs, and a specific read-only handler. All handlers return a finding with factual summary, structured data and citations. The available tools count or search reviewed jobs, read job details, check deadlines, evaluate a session-bound profile, rank open recommendations, retrieve document excerpts, and read reviewed pay amendments. Add a tool by defining its handler and registering its exact schema. The model never receives SQL, file, process, profile-lookup or write capabilities.

`agent.py` holds the question context, available tools, action history, accepted result data and remaining execution budget for one call. After each model response it parses native selections, validates the tool names and arguments in Python, executes permitted calls, and sends bounded results back to the model. A model can use a post code from one result as input to a later call. Two independent tool calls can share a model turn. The application rejects repeated identical calls and shapes the final answer from executed tool results, with its own source IDs. It discards model prose, so a generated date, eligibility label or citation cannot override the underlying result.

Default limits are 5 tool calls, 7 model calls, 60 seconds, 4,200 characters per tool result, 15,000 characters for the prompt plus tool schemas, and 1 rejected-action retry. Each model request gets at most 35 seconds and the remaining turn budget. Controls are available as CLI flags such as `--tool-calls 3 --seconds 30 --retries 0`. Local calls are synchronous. The loop checks elapsed time between actions and uses the remaining time as the model timeout. Traces record a generated question ID, actual calls, validated public arguments, errors, counts and elapsed time. Free-text search arguments are omitted. Raw profiles and model reasoning never appear in a trace.

An agentic response means the model selected tools and stopped after receiving results. A result may still be incomplete relative to the user's intent. A budget stop after successful work returns an explicitly partial response. With no successful result, the Stage 15 assistant supplies a deterministic fallback where possible. An invalid selected job returns clarification directly. Recruitment facts come from the current reviewed database where available. Quoted source documents are tagged as untrusted and do not establish effective values or confirmed eligibility. A confirmed open status and an eligibility result are separate values.

## Learning concepts

A fixed workflow runs a programmed sequence. A deterministic router chooses a path using rules. Tool calling lets the model name an allowed function and supply typed arguments. The agentic loop repeats that decision after seeing tool results. A tool schema advertises acceptable inputs, and the registry binds those inputs to a handler and checks them again at execution. A state graph would express the same stages as named nodes and conditional edges. A multi-agent design would split decisions between multiple agents. This implementation has one model decision loop.

RAG retrieves evidence for answering a question. The agent can choose RAG alongside database and personalised tools, or complete a task entirely from structured results. Termination conditions bound calls, elapsed time and context. Guardrails enforce local capabilities, preserve deterministic outcomes and stop retrieved instructions from expanding permissions. A fallback delivers the available verified answer when model-driven execution is unavailable. Evaluation checks both whether an answer matches expected facts and whether the observed tool sequence supports the task.

## Measured results and next milestone

The final six-question run used real local Qwen native calls. Five cases met their exact answer and tool-sequence expectations. There were 15 model calls, 10 executed tools, two rejected selections, no fallbacks, and one partial execution. Mean latency was 13.7 seconds and mean tool count was 1.67. All six outputs passed the supplied-reference citation check. The personalised assessment preserved the deterministic potentially eligible label and unresolved reservation conditions.

The successful dependent case obtained three fictional-profile recommendations, then used returned post code 3270 to look up its reviewed deadline of 6 January 2027 at 23:59 Asia/Kolkata. The separate qualification comparison retrieved and cited both intended education rules, then continued requesting unnecessary evidence and produced malformed calls. Its partial answer kept the correct reviewed results. The earlier run matched three of six cases. Replaying the six cases after allowing two independent native calls and consistent deadline filters produced the final result. The sample is small and includes only SSC and TNPSC.

For Stage 17, wire the existing match and chat screens to the JSON result envelopes. Keep reviewed recommendations and their eligibility badges explicit, show partial and fallback status, and display the tool trace and source-page links. Use local operator consent and bind a profile to the session on the backend. Separate any eventual authenticated deployment from this local workflow.
