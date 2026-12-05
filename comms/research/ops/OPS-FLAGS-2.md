# ops-flags (do not merge)

Standing draft PR, the SECOND one. It replaces #17895, which reached GitHub's limit of 2500 comments on 2026-12-03 and then
refused every new comment ("Commenting is disabled on issues with more than 2500 comments"). Every poster (the VM wake posters, the
Actions poller, alert-watch, research-watchdog, research-slo, reset-protocol-backup) comments here; the manager session subscribes to
this PR's activity so each comment wakes it with no polling. Never merge it. The PR number is read from ONE place:
`scripts/research/research_watchdog.yaml` `ops_flags.pr_number`.
Incident ledger: comms/research/ops/watchdog_incidents.jsonl.
