# Alert test: CassianControllerDown, email delivery

Run on 2026-12-10 against `arn:aws:eks:us-east-1:161012475209:cluster/cassian-demo`,
release `8ed381a` (Jenkins release commit `0c93ca8`). This repeats the
[first alert test](2026-12-10-controller-down.md) with the SNS email
subscription confirmed (`PendingConfirmation` `false`).

| Step | Time (UTC) | Result |
| --- | --- | --- |
| Argo CD auto-sync paused; controller scaled to 0 | 23:36:24 | |
| Prometheus rule `CassianControllerDown` (5-minute `for`) firing in Alertmanager | 23:41:43 | `active` |
| Alertmanager SNS integration | by 23:43:26 | `alertmanager_notifications_total{integration="sns"} 1`, every `alertmanager_notifications_failed_total{integration="sns"}` reason `0` |
| SNS topic `cassian-alerts` (CloudWatch, 1-minute sums) | 23:42 | `NumberOfMessagesPublished` 1, `NumberOfNotificationsDelivered` 1, `NumberOfNotificationsFailed` 0 |
| Controller scaled back to 1 and auto-sync restored | 23:43:53 | Rollout complete, Application `Synced`/`Healthy` |

The alert went from Prometheus to Alertmanager, through the Alertmanager's
IRSA role to the `cassian-alerts` topic, and SNS delivered it to the one
confirmed email subscription.
