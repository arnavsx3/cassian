# Alert test: CassianControllerDown

Run on 2026-12-10 against `arn:aws:eks:us-east-1:161012475209:cluster/cassian-demo`,
release `dd31c46`.

| Step | Time (UTC) | Result |
| --- | --- | --- |
| Argo CD auto-sync paused; controller scaled to 0 | 22:35:24 | |
| Prometheus rule `CassianControllerDown` (5-minute `for`) firing in Alertmanager | by 22:41:36 | `active` |
| Alertmanager SNS integration | 22:41 | `alertmanager_notifications_total{integration="sns"} 1`, every `alertmanager_notifications_failed_total{integration="sns"}` reason `0` |
| Controller scaled back to 1 and auto-sync restored | 22:42 | Rollout complete |

The notification reached the `cassian-alerts` SNS topic through the
Alertmanager's IRSA role. The email subscription for the topic was still
`PendingConfirmation` at the time, so the message was not delivered by email.
