# Interview source and fact transport contract

## Summary transport (prompt version v4)

Finalize output uses `summary_claims` as an object with exactly seven required keys: `basic_data`, `main_needs`, `known_facts`, `education`, `information_status`, `handoff`, and `end_reason`. Each value is an array containing zero or one claim. A claim contains `claim_id`, `text`, and `source_refs`; the model does not supply a section field. The parser projects each claim under its key back into the existing summary claim domain type. Empty arrays represent sections with no supported content.

For B, each non-empty claim in the first six sections still requires at least one explicit visible source reference; `end_reason` retains its existing exception. A, A+, and B use the same summary transport shape, while their strategy prompts and source validation remain unchanged. The strict schema constrains the response format but does not guarantee model or API success.

## Temporal precision

`time_precision`, when present, is restricted to `year`, `month`, `day`, `relative`, `unknown`, or `datetime`. A KNOWN temporal fact requires a non-null precision. If `time_text` is null, precision must also be null. Non-KNOWN temporal evidence retains its existing nullable precision behavior.

## B temporal facts

For a B fact with a non-null `time_text`, the model transport must set `value` to null. In `evidence-ids.v1`, temporal transport selects a visible `{time_id: TIME_*}` or an exact dialogue `{source_id: SRC_*, start, end}` span. The parser first restores and validates every source reference, then checks that the decoded time is a non-empty substring of a cited visible dialogue quote. Only after those checks, a KNOWN fact's stored `value` is derived from that exact literal text. A non-null transported value is rejected, even when it equals the text; it is never silently overwritten. The original model output remains available through the existing raw-output retention path.

The current wire decoder rejects raw `time_text` strings, including exact source strings; these are valid only after decoding into the internal DTO. There is no implicit legacy-wire fallback. Historical raw outputs remain archival test data, not newly valid typed responses.

When `time_text` is null, a KNOWN non-temporal fact uses a non-null JSON scalar; UNKNOWN and other non-KNOWN statuses require a null value. An optional public `task_policy.temporal_fields` is a unique list of non-empty field keys. The local parser rejects KNOWN scalar-only updates for these declared temporal fields, so a declared `date` cannot bypass literal-time validation using `value="2026-11-10", time_text=null`.

The field vocabulary remains open: `core_targets` and `required_fields` are not exhaustive type declarations. Without `time_text` or an explicit public declaration, the program cannot reliably classify an arbitrary field as temporal; it does not guess from names, case profiles or reference labels. The provider schema expresses status/value/time dependencies with nested `anyOf`, single-state enums and null types. Excluding declared temporal keys from the open generic branch would require an unsupported condition such as `not`; that exclusion is enforced locally and described in the prompt. A schema-valid response still undergoes the complete source/state validation. Existing locked policies are unchanged; any new temporal declarations require a new versioned validation configuration.

Example: if the visible source says `11/10`, select its exact TIME entry (or dialogue span), send `value=null` and the stated precision. The stored KNOWN fact value becomes `11/10`; no year, ISO date, or translation is added. Internal `FactUpdate`/state objects retain that validated literal value, rather than the wire-level null.

## Information states (B prompt version v7)

| Status | Meaning | Transport value |
| --- | --- | --- |
| `known` | Explicitly confirmed, including negative answers | Non-null scalar, or null with validated literal-time transport |
| `not_obtained` | Not yet obtained | null |
| `unknown` | Explicitly does not know | null |
| `declined` | Explicitly declines to answer | null |
| `not_applicable` | The stated applicability conditions exclude this item | null |
| `unresolved` | Requires clarification | null |

For example, no packaging or photo available is `known + false`; a drug name that the person does not know is `unknown + null`. Neither answer establishes a drug name or an interaction conclusion. `false` and `0` are valid known values and are never treated as missing. A non-KNOWN update with a value is rejected, rather than rewritten or promoted. KNOWN and explicit uncertainty/refusal/applicability states require visible evidence; `not_obtained` can be recorded without it. The domain state independently checks update status/value/evidence before applying a batch. Its internally generated conflict history remains unresolved and is not promoted into a known rule premise.

These prompt and fact-schema changes apply to B. A/A+ retain their original v4 prompts, digest and response flow.

## B source references

A B dialogue `SourceRef` uses the exact full text of its cited visible turn as `quote`, with the matching visible `turn_id`. Metadata references use an exact non-empty string value from an allowed public metadata field. Knowledge reference quote behavior remains unchanged. These schema constraints make citations reproducible; they do not establish that a generated claim is true or clinically appropriate. Human review remains required.

The schema and local validator still enforce visible source identity and quote checks. This transport change does not establish that any model run will succeed.
