# Interview generation settings

Live interview run configs may optionally set `reasoning_effort` to `none`, `low`, `medium`, `high`, `xhigh`, or `max`, and `service_tier` to `default`. The runner stores explicitly configured values in the run artifact and passes them through the shared adapter to every A, A+, and B request. `max_output_tokens` is also passed to every request.

If either optional field is absent, it is omitted from the provider request. This preserves legacy runs that relied on provider defaults; an omitted value is not recorded as a fixed provider setting. `service_tier: default` explicitly selects Standard service. Invalid values fail locally before a provider client is used. The HTTP interview defaults remain unchanged.
