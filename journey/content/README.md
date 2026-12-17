# Journey practice content (live folder)

Only owner-approved content belongs here (decision D5). The 13 cases and 17
milestones were approved on 17 December 2026; a readable copy is in
`Docs/JOURNEY_CONTENT_REVIEW.md`. After the owner approves a change, run
`python manage.py journey_lock` to record it in `published.lock.json`.

Rules (checked by `manage.py check` and the tests):

- fictional organisations only, marked "(fictional)";
- hosts only under the reserved `.example`, `.test` or `.invalid` domains;
- no HTML, no links, no working exploit payloads;
- exactly one correct option per question, and every option has an explanation;
- a published case version never changes: edit it by raising `version`;
- a locked milestone's requirements never change; retire it instead.
