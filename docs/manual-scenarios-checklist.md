# Manual Scenarios Checklist

Status: pending manual execution.

- [ ] `approved`: create draft -> approve -> publish at `publish_time`.
- [ ] `rejected`: create draft -> reject -> verify `skipped`.
- [ ] `expired_sla`: do not moderate until deadline -> verify `expired_sla -> skipped`.
- [ ] `image_fail`: force image generation failure -> verify publish is blocked and reason stored.

Evidence to capture per scenario:

- API request/response payloads.
- UI state/screens from `http://127.0.0.1:8000/` for the same scenario.
- Final `post_drafts.state`.
- Related `moderation_events` rows.
