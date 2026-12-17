# LARS · Case 2

**Pending engineering review. No action has been taken.**

- Initial layer S4 · History assessment unassessed · Diagnostic scope local · 2 rounds
- Predicted faulty components (used for localization scoring) C20
- Detailed root cause status unresolved · Components in the root cause hypothesis C20
- Reason for stopping budget_exhausted · Confidence in the root cause hypothesis 0.3
- Missing resources no_eligible_history, no_applicable_manual, no_code_graph_matches

## Faulty component localization

The strongest alternative is C19 (placement groups and metadata). The placement groups 2.ae2/2.6db/2.57d were activating+degraded, while 2.1f8fs9/2.12a6s2/2.fc1s7 were active with increasing op_applied versions, indicating progress. C20 relayed all these states. Without direct C19 logs, they cannot independently establish the origin. The C18 entries _upgrade_super from 2, latest 2 / done and BitmapAllocator shutdown all occurred at 19:19:55–19:19:57, after the recovery window, so they cannot explain the anomaly within it. The C20 hypothesis accounts for both the earliest anomaly (no further lines of the same kind after do_recovery at 17:28) and limited progress (a slow decline in the backfill count and a reduction in recovery speed) with the fewest unsupported steps. This led to the selection of C20. Direct C18/C19 evidence and paired records from both ends of transactions are missing. Neither the stall nor the causal direction is confirmed, so confidence is low.

- C20 · Localization confidence 0.34 · The C20 logger produced all observations of recovery progress. The do_recovery series contains only 8 lines (17:28:06–17:28:12). Sampling continued throughout 18:26–19:19, showing changes in the backfill object count (80→57), recovery speed (30720→20480) and recovery_sleep (0.01→0.02375). The 19:19:04 Aborted event was followed by a restart at 19:19:35 and is_up 0 at 19:20:22. Only C20 reported the states of C18/C19. No independent logs from either component are available. The most likely origin is therefore the recovery or upgrade process on C20 itself, although the stall remains unconfirmed. The event_count field counts only matching lines, and sleep is a configuration field that does not measure actual wait time. (E2-1-28873561-series-do_recovery, E2-1-30532979-series-multi_pool_num_objects_backfill, E2-1-30533158-series-calc_recovery_speed, E2-1-30614133-series-handle_ack_num_objects_backfill, E2-1-54584373-log, E2-1-56667143-log, E2-1-58246352-log, E2-1-60118885-log)

## Local versus cross-layer assessment

The local conclusion is consistent with the available evidence. No cross-layer contradictions were found. The C20 logger shows that recovery continued to progress throughout 18:26–19:19, with changes in the backfill object count (80→57), recovery speed (30720→20480) and recovery_sleep (0.01→0.02375). Both multi_pool_recover_bucket and stats_ack continued until 19:19, indicating that recovery had not stalled completely. The do_recovery series contains only 8 lines (17:28:06–17:28:12), with no further lines of the same kind. The count covers only matching lines and cannot establish a stall. C20 reported that 2.ae2/2.6db/2.57d were activating+degraded and 2.1f8fs9/2.12a6s2/2.fc1s7 were active with increasing op_applied versions, consistent with continued recovery. All C18 entries (_upgrade_super from 2, latest 2, _upgrade_super done and BitmapAllocator shutdown) occurred at 19:19:55–19:19:57, after the recovery window, so they cannot establish an origin within it. The 19:19:04 Aborted crash occurred after the recovery window. Both is_up 0 at 19:20:22 and the reconnect wait at 19:23:28 describe the state following the 19:19:35 restart. None of these events can serve as the initial trigger. The sleep and max_active fields record configuration or adjustments and do not measure actual wait time, so they cannot establish that throttling caused a stall. Without independent C18/C19 logs, paired records from both ends of transactions or a call path, the origin remains unknown. The local assessment neither misidentified a downstream reporter as the origin nor contradicted behavior observed at other layers.

## Most likely root cause (unconfirmed)

Recovery progress during the C20 storage-node data service upgrade (do_recovery / multi_pool_recover_bucket / handle_ack_num_objects_backfill) → Limited recovery progress (unverified). Recovery throttling settings changed to reduce the rate (recovery_sleep 0.01→0.02375, recovery speed 30720→20480). The backfill object count declined slowly (80→57), suggesting limited progress without a complete stall → Recovery fails to make progress during the upgrade, appearing to stall.

Supporting evidence E2-1-28873561-series-do_recovery, E2-1-30532979-series-multi_pool_num_objects_backfill, E2-1-30533158-series-calc_recovery_speed, E2-1-30614133-series-handle_ack_num_objects_backfill, E2-1-54584373-log, E2-1-54584741-log, E2-1-56667143-log, E2-1-57777662-log, E2-1-58246352-log, E2-1-60118885-log, E2-1-60485294-log

## Causal links

- unverified · C20 recovery throttling settings changed during 18:26–19:19, with changes in c20_recovery_sleep (0.01→0.02375), c20_recovery_sleep_adjust (0.0222222→0.02375) and recovery speed (30720→20480). These fields record configuration or adjustments and do not measure actual wait time, so they cannot establish that throttling caused a stall. (E2-1-30530260-series-c20_recovery_sleep, E2-1-30530260-series-c20_recovery_sleep_adjust, E2-1-30533158-series-calc_recovery_speed, E2-1-54584373-log, E2-1-54584741-log, E2-1-56667143-log, E2-1-57777662-log)
- unverified · C20 recovery continued to progress. Both multi_pool_num_objects_backfill (80→57) and handle_ack_num_objects_backfill (80→57) declined. Both multi_pool_recover_bucket and stats_ack continued until 19:19, indicating that recovery had not stalled completely. The do_recovery series contains only 8 lines (17:28:06–17:28:12), with no further lines of the same kind. However, event_count counts only matching lines and cannot establish a stall. (E2-1-28873561-series-do_recovery, E2-1-30532979-series-multi_pool_num_objects_backfill, E2-1-30614133-series-handle_ack_num_objects_backfill, E2-1-56667143-log)
- unverified · The C20 process crashed at 19:19:04 with Aborted, restarted at 19:19:35, reported check_active is_up 0 at 19:20:22 and entered a 15s reconnect wait at 19:23:28. The crash occurred after the recovery window (18:26–19:19) and cannot have been the initial trigger. (E2-1-58246352-log, E2-1-60093123-log, E2-1-60118885-log, E2-1-60485294-log)

## Log statistics

- E2-1-28873561-series-do_recovery · do_recovery · log lines=8 (replay=0) first=2000-01-01 17:28:06.948102, last=2000-01-01 17:28:12.687628, source observed through 2000-01-01 19:24:28.858073, thread=T585cb1bb2d8f
- E2-1-30530260-series-c20_recovery_sleep · c20_recovery_sleep · log lines=2750 (replay=0) first=2000-01-01 18:26:46.297488, last=2000-01-01 18:50:01.002707, source observed through 2000-01-01 19:24:28.858073, first_value=0.01, last_value=0.02375, min=0.01, max=0.02375
- E2-1-30530260-series-c20_recovery_sleep_adjust · c20_recovery_sleep_adjust · log lines=1222 (replay=0) first=2000-01-01 18:26:46.297488, last=2000-01-01 18:50:01.002696, source observed through 2000-01-01 19:24:28.858073, first_value=0.0222222, last_value=0.02375, min=0.0222222, max=0.02375, thread=T25589cc6286f
- E2-1-30532979-series-multi_pool_num_objects_backfill · multi_pool_num_objects_backfill · log lines=712 (replay=406) first=2000-01-01 18:26:46.322166, last=2000-01-01 19:19:04.516150, source observed through 2000-01-01 19:24:28.858073, first_value=80.0, last_value=57.0, min=57.0, max=80.0, thread=T17cb2c8a3a68
- E2-1-30533158-series-calc_recovery_speed · calc recovery speed · log lines=712 (replay=406) first=2000-01-01 18:26:46.322169, last=2000-01-01 19:19:04.516153, source observed through 2000-01-01 19:24:28.858073, first_value=30720.0, last_value=20480.0, min=20480.0, max=30720.0, thread=T17cb2c8a3a68
- E2-1-30613971-series-max_recovery_speed · max_recovery_speed · log lines=142 (replay=80) first=2000-01-01 18:26:52.492774, last=2000-01-01 19:19:01.253909, source observed through 2000-01-01 19:24:28.858073, first_value=30720.0, last_value=20480.0, min=20480.0, max=30720.0, thread=T515805d630a5
- E2-1-30614133-series-handle_ack_num_objects_backfill · handle_ack_num_objects_backfill · log lines=142 (replay=80) first=2000-01-01 18:26:52.492776, last=2000-01-01 19:19:01.253915, source observed through 2000-01-01 19:24:28.858073, first_value=80.0, last_value=57.0, min=57.0, max=80.0, thread=T515805d630a5

## Cited evidence and paired endpoints

- E2-1-24940548-log · 2/Diagnostic evidence/C20.instance-267.log · byte 24940548
- E2-1-25049613-log · 2/Diagnostic evidence/C20.instance-267.log · byte 25049613
- E2-1-28664867-log · 2/Diagnostic evidence/C20.instance-267.log · byte 28664867
- E2-1-28873561-log · 2/Diagnostic evidence/C20.instance-267.log · byte 28873561
- E2-1-28873561-series-do_recovery · 2/Diagnostic evidence/C20.instance-267.log · byte 28873561
- E2-1-28909250-log · 2/Diagnostic evidence/C20.instance-267.log · byte 28909250
- E2-1-28931454-log · 2/Diagnostic evidence/C20.instance-267.log · byte 28931454
- E2-1-28958495-log · 2/Diagnostic evidence/C20.instance-267.log · byte 28958495
- E2-1-30530260-series-c20_recovery_sleep · 2/Diagnostic evidence/C20.instance-267.log · byte 30530260
- E2-1-30530260-series-c20_recovery_sleep_adjust · 2/Diagnostic evidence/C20.instance-267.log · byte 30530260
- E2-1-30532979-series-multi_pool_num_objects_backfill · 2/Diagnostic evidence/C20.instance-267.log · byte 30532979
- E2-1-30533158-series-calc_recovery_speed · 2/Diagnostic evidence/C20.instance-267.log · byte 30533158
- E2-1-30613971-series-max_recovery_speed · 2/Diagnostic evidence/C20.instance-267.log · byte 30613971
- E2-1-30614133-series-handle_ack_num_objects_backfill · 2/Diagnostic evidence/C20.instance-267.log · byte 30614133
- E2-1-53975520-log · 2/Diagnostic evidence/C20.instance-267.log · byte 53975520
- E2-1-54584373-log · 2/Diagnostic evidence/C20.instance-267.log · byte 54584373
- E2-1-54584741-log · 2/Diagnostic evidence/C20.instance-267.log · byte 54584741
- E2-1-55746476-log · 2/Diagnostic evidence/C20.instance-267.log · byte 55746476
- E2-1-56667143-log · 2/Diagnostic evidence/C20.instance-267.log · byte 56667143
- E2-1-57170882-log · 2/Diagnostic evidence/C20.instance-267.log · byte 57170882
- E2-1-57777662-log · 2/Diagnostic evidence/C20.instance-267.log · byte 57777662
- E2-1-58246352-log · 2/Diagnostic evidence/C20.instance-267.log · byte 58246352
- E2-1-60093123-log · 2/Diagnostic evidence/C20.instance-267.log · byte 60093123
- E2-1-60103711-log · 2/Diagnostic evidence/C20.instance-267.log · byte 60103711
- E2-1-60106556-log · 2/Diagnostic evidence/C20.instance-267.log · byte 60106556
- E2-1-60106753-log · 2/Diagnostic evidence/C20.instance-267.log · byte 60106753
- E2-1-60118885-log · 2/Diagnostic evidence/C20.instance-267.log · byte 60118885
- E2-1-60485294-log · 2/Diagnostic evidence/C20.instance-267.log · byte 60485294
- E2-1-60488872-log · 2/Diagnostic evidence/C20.instance-267.log · byte 60488872

## Alternative hypotheses

- unresolved · C19 (placement groups and metadata) is a possible origin. The placement groups 2.ae2/2.6db/2.57d were activating+degraded, while 2.1f8fs9/2.12a6s2/2.fc1s7 were active with increasing op_applied versions, indicating progress. C20 relayed all these states. Without direct C19 logs, they cannot independently establish the origin. · Only the C20 logger relayed the placement group states. Without independent C19 logs or paired transaction records from both endpoints, an origin in the placement groups cannot be confirmed. Their states also indicate continued progress without a stall.
- rejected · C18 (storage engine and persistence layer) is a possible origin. Both _upgrade_super from 2, latest 2 and _upgrade_super done occurred at 19:19:57, and BitmapAllocator shutdown occurred at 19:19:55. All three events occurred after the recovery window and cannot explain the anomaly within it. · All C18 entries occurred at 19:19:55–19:19:57, after the recovery window (18:26–19:19), so they cannot establish an origin within it. No independent C18 logs are available.

## Evidence gaps preventing root cause confirmation

- Direct C18/C19 evidence from the stall window is missing, so the origin of the C20 recovery stall and the call relationships involved cannot be determined.
- Paired records from both ends of transactions, call paths, historical cases, manuals and code graphs are unavailable (resource_gaps: no_eligible_history, no_applicable_manual, no_code_graph_matches).
- Whether recovery actually stalled and when the stall began remain unconfirmed. The event_count field counts only matching lines, and configuration fields do not measure actual wait time.

## Optional additional evidence

- E2-1-24940548-log
- E2-1-25049613-log
- E2-1-28664867-log
- E2-1-28909250-log
- E2-1-46140335-log
- E2-1-60488872-log

## Draft remediation (root cause unconfirmed, for engineering review only)

Supporting evidence E2-1-28873561-series-do_recovery, E2-1-30532979-series-multi_pool_num_objects_backfill, E2-1-30533158-series-calc_recovery_speed, E2-1-30614133-series-handle_ack_num_objects_backfill, E2-1-30530260-series-c20_recovery_sleep, E2-1-30530260-series-c20_recovery_sleep_adjust, E2-1-54584373-log, E2-1-54584741-log, E2-1-56667143-log, E2-1-57777662-log, E2-1-58246352-log, E2-1-60093123-log, E2-1-60118885-log, E2-1-60485294-log, E2-1-60106556-log, E2-1-60106753-log, E2-1-60103711-log, E2-1-28873561-log, E2-1-28931454-log, E2-1-28958495-log, E2-1-53975520-log, E2-1-55746476-log, E2-1-57170882-log, E2-1-25049613-log, E2-1-28664867-log, E2-1-28909250-log, E2-1-24940548-log, E2-1-60488872-log

### Priority checks

- Perform a read-only check to determine whether C20 recovery progressed continuously. Sort the multi_pool_num_objects_backfill (80→57) and handle_ack_num_objects_backfill (80→57) samples from 18:26–19:19 by time and compare them. Check whether the object counts decreased monotonically and whether they remained unchanged for extended periods. The event_count field counts only matching lines and cannot serve as evidence of a stall.
- Perform a read-only check to distinguish recovery throttling settings from measured behavior. Compare the value sequences for c20_recovery_sleep (0.01→0.02375), c20_recovery_sleep_adjust (0.0222222→0.02375), C20_recovery_max_active (100) and calc recovery speed (30720→20480). Identify which fields record configuration or adjustments and which samples represent measurements. Do not assume that sleep values directly caused blocking.
- Perform a read-only check to identify the source of C19 placement group states. Compare the epochs and state changes of 2.ae2/2.6db/2.57d (activating+degraded) and 2.1f8fs9/2.12a6s2/2.fc1s7 (active with increasing op_applied versions). Verify that the C20 logger relayed all these entries and that no independent C19 logs are available. Mark this source as missing.
- Perform a read-only check of the timing of C20 lifecycle events relative to the recovery window (18:26–19:19). Compare the timestamps of 19:19:04 Aborted, the 19:19:35 restart, 19:20:22 check_active is_up 0 and the 15s reconnect wait at 19:23:28 against the window. Verify that the crash occurred after the window and cannot have been the initial trigger.
- Perform a read-only check of the timestamps of C18 entries. Compare _upgrade_super from 2, latest 2 and _upgrade_super done (19:19:57) and BitmapAllocator shutdown (19:19:55) against the recovery window. Verify that these events occurred after the window and that no independent C18 logs are available.
- Perform a read-only comparison of bind: Address already in use (16:37:43, 17:28:08), Unknown error -104 (17:27:06), DiskDetection slow_ratio 0(0)/30/30 and recovery_status 0. Assess possible interference at the transport or device layer. Mark these observations as circumstantial evidence that cannot independently establish the mechanism behind a recovery stall.

### Conditional recommendations

- Condition — Conclude that recovery actually stopped progressing only if a read-only check confirms that multi_pool_num_objects_backfill and handle_ack_num_objects_backfill remained unchanged for multiple consecutive sampling intervals during 18:26–19:19 and that neither multi_pool_recover_bucket nor stats_ack produced new samples over the same intervals. Recommended action — For the suspected limitation on C20 recovery progress (unverified), restrict any conditional fix to rolling back recovery scheduling parameters. Restore c20_recovery_sleep and c20_recovery_sleep_adjust to their observed pre-window values (0.01 and 0.0222222, respectively) and leave C20_recovery_max_active unchanged. Before applying the fix, verify that the upgrade process wrote the settings, rule out external configuration as their source and confirm that the rollback leaves the placement group state machine unchanged. The regression test must reproduce the original trigger. Replay recovery under equivalent placement group degradation (activating+degraded) and upgrade conditions. Verify that neither the rate of decline in the backfill object count nor recovery speed is reduced again. If recovery progress remains unchanged after the rollback, the fix is invalid. Stop and return to diagnosis.
- Condition — List C19 as a possible origin for further investigation only if a read-only check confirms that C20 relayed the C19 placement group states, no independent C19 logs are available and 2.ae2/2.6db/2.57d remained in activating+degraded throughout the window. Recommended action — For the suspected compounding effect of C19 placement group degradation, restrict any conditional fix to adjusting placement group recovery priorities. Raise the recovery scheduling priority of placement groups that remain in activating+degraded. Before applying the fix, obtain direct C19 logs or paired records from both ends of transactions to confirm the source of degradation, and verify that the adjustment preserves replica consistency semantics. The regression test must reproduce the original trigger. Replay recovery with the same set of degraded placement groups and verify that the degraded states converge. If the placement group states converge without intervention, the fix is invalid.
- Condition — Consider a process lifecycle defect only if a read-only check confirms that the C20 process experienced an unplanned restart or crash during the recovery window (18:26–19:19) and that the restart preceded the point at which recovery stopped progressing. Recommended action — For the suspected C20 process restart defect, restrict any conditional fix to startup order and readiness checks. Adjust the check_active readiness check and reconnect backoff to prevent is_up 0 and reconnect waits from delaying recovery after a restart. Before applying the fix, verify that the trigger for 19:19:04 Aborted occurred after the recovery window and cannot have initiated the incident. Also verify that the adjustment does not mask a genuine crash. The regression test must reproduce the original trigger. Use an equivalent crash and restart sequence to verify that recovery resumes as expected after the restart. If the crash occurred before the recovery window, the fix is invalid.

### Recovery verification

- To measure recovery progress, use read-only sampling to verify that multi_pool_num_objects_backfill and handle_ack_num_objects_backfill decrease monotonically across consecutive sampling intervals. If both values remain unchanged for multiple consecutive intervals, recovery has stopped progressing.
- To check recovery speed, verify that calc recovery speed and max_recovery_speed remain stable within the observed range (20480–30720) without repeated reductions. If the reductions continue below the lower bound, reassess the throttling hypothesis.
- To check placement group states, verify that 2.ae2/2.6db/2.57d converge from activating+degraded to active within the window. If their states remain unchanged, further investigation of C19 is warranted.
- To check process readiness, verify that check_active is_up changes from 0 to 1 after the restart and that reconnect waits no longer recur. If is_up remains at 0, reassess the startup order hypothesis.

### Risks and stop conditions

- Rolling back c20_recovery_sleep and c20_recovery_sleep_adjust may increase recovery concurrency and the load on C20 and C19. If placement groups remain degraded, resource contention may worsen.
- Adjusting placement group recovery priorities may alter replica consistency semantics. Without independent C19 logs and paired records from both ends of transactions, the side effects cannot be verified.
- Adjusting the check_active readiness check and reconnect backoff may mask a genuine crash. The trigger for 19:19:04 Aborted remains unconfirmed, creating a risk of misdiagnosis.
- All fixes rely on unverified hypotheses (confidence approximately 0.3). If a read-only check shows that recovery progressed continuously throughout the window, all fixes are invalid. Stop and return to diagnosis.
- Immediately stop the corresponding fix and retain the original parameters if a read-only check confirms that recovery progressed continuously, the crash preceded the recovery window or the placement group states converged without intervention.
