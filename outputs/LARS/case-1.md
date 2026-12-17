# LARS · Case 1

**Pending engineering review. No action has been taken.**

- Initial layer S2 · History assessment unassessed · Diagnostic scope cross · 2 rounds
- Predicted faulty components (used for localization scoring) C20
- Detailed root cause status unresolved · Components in the root cause hypothesis C20
- Reason for stopping budget_exhausted · Confidence in the root cause hypothesis 0.35
- Missing resources no_eligible_history, no_applicable_manual, no_code_graph_matches

## Faulty component localization

C9 is the strongest alternative. On C9, handle_route/_ms_dispatch forwarded msg_type 88 to unknown.0 :/0. These events pair with decoding failures on C20, which could indicate payload truncation on the C9→C20 path. However, C9 dispatch logs show that forwarding completed. Decoding failed at the C20 receiver, pointing to the C20 receive or session layer. C9 logged Terminated at 04:56:34 and restarted at 04:56:35. Both events followed the recovery stall that began at 00:27 and the do_recovery stall at 04:17, ruling them out as the initial trigger. At 04:14:42, PlacementMonitor on C9 still reported 46 active+recovering+degraded and 7378 active+clean. This differs in time and scope from active+degraded no started on C20 at 04:17:32. C9 cannot explain this cross-layer discrepancy. No direct records are available from C10/C11/C12/C13. Their absence neither rules out those components nor provides positive evidence for C20. C20 and C9 remain close candidates, so confidence is low. Localization neither confirms the root cause nor authorizes remediation.

- C20 · Localization confidence 0.42 · The earliest anomaly appeared on C20. At 00:27:53, do_recovery showed placement group 7.8b9 in the activating+degraded state. C20 then repeatedly logged do_recovery requeuing/failed to start, recovery_ops_active=0 and calc recovery speed=0. At 04:17:32 it reported active+degraded no started. Recovery made no progress. Within milliseconds of dispatch by C9, the C20 receiver reported buffer::end_of_buffer for the same chain_id (E1-2-29942004-log and others). C09_client repeatedly logged state:3 hunting for new C09 and conn_mark_down. This indicates that the recovery coordination path on C20 could not complete. The C9 logs show that forwarding and dispatch completed successfully. C9 restarted at 04:56, after recovery had stalled. C9 is therefore more likely to be a downstream component or peer than the source of the earliest anomaly. (E1-2-558725-log, E1-2-44779145-log, E1-2-50596315-log, E1-2-50550190-log, E1-2-3590821-series-recovery_ops_active, E1-2-3591672-series-requeuing, E1-2-3591672-series-failed_to_start, E1-2-1182938-series-failed_to_decode, E1-2-1183206-series-_reopen_session, E1-2-29942004-log, E1-2-37708509-log, E1-2-50764009-log, E1-2-50766081-log, E1-2-37709214-log, E1-2-37709778-log, E1-2-50794795-log)

## Local versus cross-layer assessment

The local diagnosis identified C9 as the suspected origin, citing payload truncation on the C9→C20 path. Cross-layer evidence shows that C9 completed forwarding and dispatch. Within milliseconds of dispatch, the C20 receiver reported buffer::end_of_buffer for the same chain_id. Successful dispatch by C9 does not establish payload integrity. The local diagnosis reversed the direction of inference by treating a decoding failure at the downstream receiver (C20) as evidence of truncation at the C9 sender. More importantly, C9 logged Terminated at 04:56:34 and restarted at 04:56:35, after the recovery stall beginning at 00:27 and the do_recovery stall at 04:17. The C9 restart could not have been the initial trigger. At 04:14:42, PlacementMonitor on C9 still reported 46 active+recovering+degraded and 7378 active+clean. This differs in time and scope from active+degraded no started on C20 at 04:17:32. The local diagnosis cannot explain this cross-layer discrepancy. In addition, handle_route on C9 targeted unknown.0 :/0, while C09_client on C20 repeatedly logged state:3 hunting for new C09 and conn_mark_down. This points to a fault at the session or connection boundary between C9 and C20. Truncation of a single message, the sole cause proposed by the local diagnosis, cannot explain repeated reconnections and the C9 restart. C10/C11/C12/C13 have no direct records. Missing sources cannot rule them out. The local diagnosis correctly left these layers unresolved, but their missing records do not establish C9 as the origin.

## Most likely root cause (unconfirmed)

C20 do_recovery coordination (starting and requeuing recovery for C19_placement_group 7.8b9/7.a5) → Suspected fault at the session or message reception boundary between C20 and C9. C09_client on C20 repeatedly logs state:3 hunting for new C09 and conn_mark_down. The receiver reports buffer::end_of_buffer for msg_type 88 with the same chain_id, potentially preventing recovery coordination requests from completing (unverified) → do_recovery repeatedly reports requeuing/failed to start, recovery_ops_active=0 and calc recovery speed=0. The placement group remains active+recovering+degraded, with data awaiting recovery and no recovery bandwidth.

Supporting evidence E1-2-558725-log, E1-2-44779145-log, E1-2-50596315-log, E1-2-50550190-log, E1-2-3590821-series-recovery_ops_active, E1-2-3591672-series-requeuing, E1-2-3591672-series-failed_to_start, E1-2-1182938-series-failed_to_decode, E1-2-1183206-series-_reopen_session, E1-2-29942004-log, E1-2-37708509-log, E1-2-50764009-log, E1-2-50766081-log, E1-2-37709214-log, E1-2-37709778-log, E1-2-37709974-log, E1-2-50766241-log, E1-2-50794161-log, E1-2-50794795-log, E1-6-1622194879-log, E1-6-1641320179-log, E1-6-1684427874-log, E1-6-1694311305-log, E1-6-1703201963-log, E1-1-21408971-log

## Causal links

- unverified · On C20, C09_client repeatedly enters state:3 hunting for new C09 and logs conn_mark_down (Caller:_reopen_session). Session resets recorded by ms_handle_reset suggest repeated reestablishment of the C20→C9 session. This remains unverified because peer connection closure or reset logs from C9 and network-layer evidence are missing. (E1-2-37709214-log, E1-2-37709778-log, E1-2-37709974-log, E1-2-50766241-log, E1-2-50794161-log)
- unverified · On C9, handle_route/_ms_dispatch dispatched msg_type 88 (C19_placement_group_stats_ack) to unknown.0 :/0. The dispatch records pair with C20 receive records bearing the same chain_id (e.g., E1-6-1622194879-log and E1-2-29942004-log). Dispatch itself completed. Payload integrity remains unverified because payload lengths and sequence numbers from the C9 sender have not been matched message by message against the C20 receiver records. (E1-6-1617616547-log, E1-6-1622194200-log, E1-6-1622194879-log, E1-2-29942004-log, E1-6-1636747776-log, E1-6-1641320179-log, E1-2-37708509-log, E1-6-1679854324-log, E1-6-1684427874-log, E1-2-50764009-log, E1-6-1693700206-log, E1-6-1694311305-log, E1-2-50766081-log)
- unverified · Within milliseconds of C9 dispatch, the C20 receiver reported decode_message failed to decode message of type 88 v8: buffer::end_of_buffer. The nearly equal counts for failed_to_decode and _reopen_session (3338/3339) suggest repeated failures in the receive and decode path. This remains unverified. Similar counts and closely spaced timestamps cannot establish causality or actual wait times. (E1-2-1182938-series-failed_to_decode, E1-2-1183206-series-_reopen_session, E1-2-19684851-log, E1-2-21105098-log, E1-2-29942004-log, E1-2-37708509-log, E1-2-50764009-log, E1-2-50766081-log)
- unverified · On C20, do_recovery repeatedly reported requeuing/failed to start, recovery_ops_active=0 and calc recovery speed=0. The value of c20_recovery_sleep stayed at 0.01. At 04:17:32, it reported active+degraded no started, with no recovery progress. This remains unverified because direct records of recovery prerequisites, such as C9 session availability and matching metadata versions, are missing. (E1-2-558725-log, E1-2-44779145-log, E1-2-50596315-log, E1-2-50550190-log, E1-2-3590821-series-recovery_ops_active, E1-2-3591672-series-requeuing, E1-2-3591672-series-failed_to_start, E1-2-3676016-series-c20_recovery_sleep, E1-2-4169563-series-calc_recovery_speed, E1-2-50794795-log)
- unverified · At 04:14:42, PlacementMonitor on C9 reported 46 active+recovering+degraded and 7378 active+clean. This differs in time and scope from active+degraded no started on C20 at 04:17:32. A single mechanism on C20 cannot explain the cross-layer discrepancy. This remains unverified because individual state records for the same placement group have not been paired across C9 and C20. (E1-6-1703201963-log, E1-1-21408971-log, E1-2-50794795-log)

## Cross-component transaction correlations (pending verification)

- E1-6-1617616547-log → E1-6-1622194200-log → E1-6-1622194879-log → E1-2-29942004-log
- E1-6-1636747776-log → E1-6-1641319500-log → E1-6-1641320179-log → E1-2-37708509-log
- E1-6-1679854324-log → E1-6-1684427195-log → E1-6-1684427874-log → E1-2-50764009-log
- E1-6-1693700206-log → E1-6-1694310627-log → E1-6-1694311305-log → E1-2-50766081-log

## Log statistics

- E1-2-1182938-series-failed_to_decode · failed to decode · log lines=3338 (replay=0) first=2000-01-01 00:36:57.193091, last=2000-01-01 04:21:56.537125, source observed through 2000-01-01 04:21:56.537206
- E1-2-1183206-series-_reopen_session · _reopen_session · log lines=3339 (replay=0) first=2000-01-01 00:36:57.193329, last=2000-01-01 04:21:56.537206, source observed through 2000-01-01 04:21:56.537206
- E1-2-3590821-series-recovery_ops_active · recovery_ops_active · log lines=11440 (replay=0) first=2000-01-01 04:12:15.955896, last=2000-01-01 04:14:11.353864, source observed through 2000-01-01 04:21:56.537206, first_value=0.0, last_value=0.0, min=0.0, max=0.0, thread=T79554f6799cc
- E1-2-3591672-series-failed_to_start · failed to start · log lines=11440 (replay=0) first=2000-01-01 04:12:15.955912, last=2000-01-01 04:14:11.353877, source observed through 2000-01-01 04:21:56.537206, thread=T79554f6799cc
- E1-2-3591672-series-requeuing · requeuing · log lines=11440 (replay=0) first=2000-01-01 04:12:15.955912, last=2000-01-01 04:14:11.353877, source observed through 2000-01-01 04:21:56.537206, thread=T79554f6799cc
- E1-2-3676016-series-c20_recovery_sleep · c20_recovery_sleep · log lines=519 (replay=0) first=2000-01-01 04:12:16.248347, last=2000-01-01 04:14:11.271332, source observed through 2000-01-01 04:21:56.537206, first_value=0.01, last_value=0.01, min=0.01, max=0.01
- E1-2-4169563-series-calc_recovery_speed · calc recovery speed · log lines=57 (replay=0) first=2000-01-01 04:12:17.778334, last=2000-01-01 04:14:09.786869, source observed through 2000-01-01 04:21:56.537206, first_value=0.0, last_value=0.0, min=0.0, max=0.0, thread=T73405aa2e3f8

## Cited evidence and paired endpoints

- E1-2-558725-log · 1/Diagnostic evidence/C20.instance-3.log · byte 558725
- E1-2-1182938-series-failed_to_decode · 1/Diagnostic evidence/C20.instance-3.log · byte 1182938
- E1-2-1183206-series-_reopen_session · 1/Diagnostic evidence/C20.instance-3.log · byte 1183206
- E1-1-21408971-log · 1/Diagnostic evidence/C09.host-B-b0999a2f047ce62c.log · byte 21408971
- E1-2-3590821-series-recovery_ops_active · 1/Diagnostic evidence/C20.instance-3.log · byte 3590821
- E1-2-3591672-series-failed_to_start · 1/Diagnostic evidence/C20.instance-3.log · byte 3591672
- E1-2-3591672-series-requeuing · 1/Diagnostic evidence/C20.instance-3.log · byte 3591672
- E1-2-3676016-series-c20_recovery_sleep · 1/Diagnostic evidence/C20.instance-3.log · byte 3676016
- E1-2-4169563-series-calc_recovery_speed · 1/Diagnostic evidence/C20.instance-3.log · byte 4169563
- E1-2-19684851-log · 1/Diagnostic evidence/C20.instance-3.log · byte 19684851
- E1-2-21105098-log · 1/Diagnostic evidence/C20.instance-3.log · byte 21105098
- E1-6-1617616547-log · 1/Diagnostic evidence/C09.host-B-cb5fd8c5b6f19849.log · byte 1617616547
- E1-6-1622194200-log · 1/Diagnostic evidence/C09.host-B-cb5fd8c5b6f19849.log · byte 1622194200
- E1-6-1622194879-log · 1/Diagnostic evidence/C09.host-B-cb5fd8c5b6f19849.log · byte 1622194879
- E1-2-29942004-log · 1/Diagnostic evidence/C20.instance-3.log · byte 29942004
- E1-6-1636747776-log · 1/Diagnostic evidence/C09.host-B-cb5fd8c5b6f19849.log · byte 1636747776
- E1-6-1641319500-log · 1/Diagnostic evidence/C09.host-B-cb5fd8c5b6f19849.log · byte 1641319500 (paired endpoint)
- E1-6-1641320179-log · 1/Diagnostic evidence/C09.host-B-cb5fd8c5b6f19849.log · byte 1641320179
- E1-2-37708509-log · 1/Diagnostic evidence/C20.instance-3.log · byte 37708509
- E1-2-37709214-log · 1/Diagnostic evidence/C20.instance-3.log · byte 37709214
- E1-2-37709778-log · 1/Diagnostic evidence/C20.instance-3.log · byte 37709778
- E1-2-37709974-log · 1/Diagnostic evidence/C20.instance-3.log · byte 37709974
- E1-2-44779145-log · 1/Diagnostic evidence/C20.instance-3.log · byte 44779145
- E1-2-50550190-log · 1/Diagnostic evidence/C20.instance-3.log · byte 50550190
- E1-2-50596315-log · 1/Diagnostic evidence/C20.instance-3.log · byte 50596315
- E1-6-1679854324-log · 1/Diagnostic evidence/C09.host-B-cb5fd8c5b6f19849.log · byte 1679854324
- E1-6-1684427195-log · 1/Diagnostic evidence/C09.host-B-cb5fd8c5b6f19849.log · byte 1684427195 (paired endpoint)
- E1-6-1684427874-log · 1/Diagnostic evidence/C09.host-B-cb5fd8c5b6f19849.log · byte 1684427874
- E1-2-50764009-log · 1/Diagnostic evidence/C20.instance-3.log · byte 50764009
- E1-6-1693700206-log · 1/Diagnostic evidence/C09.host-B-cb5fd8c5b6f19849.log · byte 1693700206
- E1-6-1694310627-log · 1/Diagnostic evidence/C09.host-B-cb5fd8c5b6f19849.log · byte 1694310627 (paired endpoint)
- E1-6-1694311305-log · 1/Diagnostic evidence/C09.host-B-cb5fd8c5b6f19849.log · byte 1694311305
- E1-2-50766081-log · 1/Diagnostic evidence/C20.instance-3.log · byte 50766081
- E1-2-50766241-log · 1/Diagnostic evidence/C20.instance-3.log · byte 50766241
- E1-6-1699049834-log · 1/Diagnostic evidence/C09.host-B-cb5fd8c5b6f19849.log · byte 1699049834
- E1-6-1703201963-log · 1/Diagnostic evidence/C09.host-B-cb5fd8c5b6f19849.log · byte 1703201963
- E1-2-50794161-log · 1/Diagnostic evidence/C20.instance-3.log · byte 50794161
- E1-2-50794795-log · 1/Diagnostic evidence/C20.instance-3.log · byte 50794795
- E1-5-1152414044-log · 1/Diagnostic evidence/C09.host-B-4ac0d4ed97995c8f.log · byte 1152414044
- E1-5-1152416220-log · 1/Diagnostic evidence/C09.host-B-4ac0d4ed97995c8f.log · byte 1152416220
- E1-3-538693049-log · 1/Diagnostic evidence/C09.host-B-5a31172a5ff4c082.log · byte 538693049

## Alternative hypotheses

- unresolved · C9 was the origin. On C9, handle_route/_ms_dispatch forwarded msg_type 88 to unknown.0 :/0. The payload was already truncated at dispatch by C9, causing decoding to fail on C20 and recovery to stall. · C9 dispatch records show that forwarding completed. Decoding failed at the receiver on C20, pointing to the C20 receive or session layer. C9 logged Terminated at 04:56:34 and restarted at 04:56:35, after recovery stalled at 00:27 and do_recovery stalled at 04:17. These events could not have triggered the incident. At 04:14:42, PlacementMonitor on C9 still reported 46 active+recovering+degraded and 7378 active+clean, inconsistent with active+degraded no started on C20 at 04:17:32. Without message-by-message comparisons of payload lengths and sequence numbers between the C9 sender and C20 receiver, the point of truncation cannot be established. This hypothesis remains open.
- unresolved · A stall in quorum arbitration or metadata version updates in C11 (cluster coordination and high availability) prevented recovery on C20 from progressing. · The only indirect record is E1-6-1699049834-log on C9 (update_from_C11_consensus version 20800630). Without C11 leader election, quorum or heartbeat records, it is impossible to tell whether arbitration failed or metadata version updates stalled. Missing records cannot rule out this hypothesis.
- unresolved · Online upgrade steps performed by C12 (maintenance and deployment tooling), such as batching, rollback or node restarts, triggered the C9 restart and indirectly stalled recovery. · Without direct C12 records, the timing of the upgrade steps relative to the C9 restart (04:56) and the onset of the C20 recovery stall (00:27) cannot be established. C9 restarted after recovery stalled, so the restart cannot be inferred to be the initial trigger.
- unresolved · Failures or timeouts in C13 (name resolution service) during the incident window caused repeated session reestablishment for the interconnect addresses :6789/:7125/:6908. · Without direct C13 records, it is impossible to tell whether interconnect address resolution failed or timed out during the incident window. Silence in the logs cannot rule out a resolution problem.

## Evidence gaps preventing root cause confirmation

- Paired message length and sequence number records from the C9 sender and the C20 receiver are missing, so it is unclear whether the payload was already truncated at dispatch by C9.
- Direct records from C10 (cluster-monitoring service) are missing for 00:27–05:07. It is unclear whether the service reported a disconnected session or a recovery stall.
- Direct leader election and quorum records from C11 (cluster coordination and high availability) are missing. Only one indirect update_from_C11_consensus record is available on C9.
- Records from C12 (maintenance and deployment tooling) are missing, so the sequence of online upgrade steps, the C9 restart and the recovery stall cannot be established.
- Records from C13 (name resolution service) are missing. It is unclear whether resolution of the interconnect addresses :6789/:7125/:6908 failed or timed out during the incident window.

## Optional additional evidence

- E1-2-3120210-log
- E1-2-27265894-log
- E1-2-41975253-log
- E1-2-48266137-log
- E1-2-50323978-log
- E1-2-50395652-log
- E1-2-50518973-log
- E1-2-3590715-series-slept_for
- E1-2-3591312-series-do_recovery_recovery_bucket
- E1-2-3591550-series-can_start
- E1-2-4169300-series-multi_pool_num_objects_backfill
- E1-2-4169300-series-multi_pool_num_objects_backfill_c20
- E1-2-733168-series-max_throughput
- E1-2-3599923-series-latency
- E1-6-1602909213-log
- E1-6-1699051853-log
- E1-6-1703206204-log
- E1-3-113654084-log
- E1-3-538693049-log

## Draft remediation (root cause unconfirmed, for engineering review only)

Supporting evidence E1-2-558725-log, E1-2-44779145-log, E1-2-50596315-log, E1-2-50550190-log, E1-2-3590821-series-recovery_ops_active, E1-2-3591672-series-requeuing, E1-2-3591672-series-failed_to_start, E1-2-1182938-series-failed_to_decode, E1-2-1183206-series-_reopen_session, E1-2-29942004-log, E1-2-37708509-log, E1-2-50764009-log, E1-2-50766081-log, E1-2-37709214-log, E1-2-37709778-log, E1-2-37709974-log, E1-2-50766241-log, E1-2-50794161-log, E1-2-50794795-log, E1-6-1622194879-log, E1-6-1641320179-log, E1-6-1684427874-log, E1-6-1694311305-log, E1-6-1703201963-log, E1-1-21408971-log, E1-5-1152414044-log, E1-5-1152416220-log, E1-6-1699049834-log, E1-3-538693049-log, E1-2-19684851-log, E1-2-21105098-log, E1-2-4169563-series-calc_recovery_speed, E1-2-3676016-series-c20_recovery_sleep

### Priority checks

- Perform a read-only comparison of paired records from the C9 sender and C20 receiver. Match E1-6-1622194879-log/E1-2-29942004-log, E1-6-1641320179-log/E1-2-37708509-log, E1-6-1684427874-log/E1-2-50764009-log and E1-6-1694311305-log/E1-2-50766081-log by chain_id. Compare msg_seq/msg_tid/data_len and the destination unknown.0 :/0 for each pair to determine whether the payload was already incomplete when C9 dispatched it. This evidence gap blocks confirmation. Do not propose any correction until the check is complete.
- Perform a read-only check of the C20 session layer. Align E1-2-37709214-log, E1-2-37709778-log, E1-2-37709974-log, E1-2-50766241-log and E1-2-50794161-log with E1-2-1182938-series-failed_to_decode and E1-2-1183206-series-_reopen_session by thread T69b4e6003b60 and T3b9438745911. Distinguish decoding failures from session reopenings and determine whether the similar failed_to_decode and _reopen_session counts (3338/3339) share a common cause. Similar counts and closely spaced timestamps cannot establish causality or actual wait times.
- Perform a read-only check of the prerequisites for starting recovery. When do_recovery on C20 reports requeuing/failed to start in E1-2-44779145-log, E1-2-50596315-log and E1-2-50794795-log, check whether recovery_ops_active=0 (E1-2-3590821-series-recovery_ops_active), calc recovery speed=0 (E1-2-4169563-series-calc_recovery_speed) and a constant c20_recovery_sleep of 0.01 (E1-2-3676016-series-c20_recovery_sleep) coincide with an unavailable C9 session. Pair individual state records for the same placement group on both sides.
- Perform a read-only check of the cross-layer discrepancy. Compare E1-6-1703201963-log on C9 (04:14:42, 46 active+recovering+degraded and 7378 active+clean) with E1-2-50794795-log on C20 (04:17:32, active+degraded no started). Verify that both records describe the same placement group and time window. A difference in scope alone provides no evidence of the mechanism.
- Perform a read-only check of the order of C9 lifecycle events and the recovery stall. E1-5-1152414044-log (04:56:34 Terminated) and E1-5-1152416220-log (04:56:35 restart) both followed the recovery stall beginning at 00:27 and the do_recovery stall at 04:17. Neither could have been the initial trigger. Also check whether E1-3-538693049-log (05:07:31 cancel_probe_timeout) and E1-6-1699049834-log (update_from_C11_consensus) provide indirect evidence about C11.
- Record the missing sources. There are no direct observations from C10, C12 or C13 and only one indirect record for C11, E1-6-1699049834-log. Missing sources cannot rule out these components. Mark them explicitly as unresolved during review. Do not infer or rule out any mechanism on this basis.

### Conditional recommendations

- Condition — Proceed only if a read-only, message-by-message comparison of data_len/msg_seq from the C9 sender with C20 receiver records confirms that the payload was already incomplete at C9 dispatch (an abnormal sender length or a destination of unknown.0 :/0 accompanied by missing payload data). The C20 failed_to_decode and _reopen_session counts (E1-2-1182938-series-failed_to_decode and E1-2-1183206-series-_reopen_session) must also be reproducible for the same chain_id. Recommended action — Limit the proposed fix to the C9 forwarding and dispatch path for C19_placement_group_stats_ack (type 88 v8). Correct destination resolution so that handle_route no longer sets the destination to unknown.0 :/0, and check payload length and sequence number consistency before dispatch. Consider this fix only after engineering review and preparation of a rollback plan. Do not apply it now. First confirm that the affected operation is C9 forwarding or dispatch and rule out the C20 receive or session layer. Verify that C9 and C20 run matching versions with no undeclared differences and that no concurrent restart or upgrade interferes with C9.
- Condition — Proceed only if read-only checks identify the C20 receive or session layer as the earliest source of anomalies. Repeated C09_client reports of state:3 hunting for new C09 and conn_mark_down must precede any C9 anomalies, C9 forwarding records must be complete, and paired records must show intact payloads at the C9 sender. Recommended action — Limit the proposed fix to the C09_client session reestablishment path on C20. Correct receive buffer handling for msg_type 88 after _reopen_session to prevent repeated buffer::end_of_buffer errors. Consider this fix only after engineering review and preparation of a rollback plan. Do not apply it now. First confirm that the affected operation belongs to the C20 receive or session layer, that the C9 peer has no records of connection closures or resets, and that there are no independent anomalies in the network layer (C30/C31) or name resolution (C13).
- Condition — Proceed only if read-only checks confirm that a missing recovery prerequisite, such as an unavailable C9 session or a metadata version mismatch, directly caused do_recovery on C20 to report requeuing/failed to start, and that correcting configuration or state can restore the prerequisite. Recommended action — Limit the proposed fix to the recovery startup checks in do_recovery on C20. Explicitly verify C9 session availability and metadata version consistency before starting recovery. If either check fails, report the reason for waiting instead of silently requeuing the request. Consider this fix only after engineering review and preparation of a rollback plan. Do not apply it now. First confirm that the affected operation is C20 recovery coordination, that C19_placement_group metadata (epoch 8423, lc 8420'…) matches on both sides, and that there is no C11 quorum anomaly.
- Condition — Proceed only after review has approved one of the conditional fixes above, a rollback plan is in place, and read-only checks have ruled out independent mechanisms in the missing sources C10/C11/C12/C13. Recommended action — Reproduce the original trigger in a regression test. In an isolated environment, replay C9→C20 forwarding and reception of msg_type 88 using the same chain_id pairing method. Verify that buffer::end_of_buffer and do_recovery requeuing/failed to start no longer occur after the fix. Record the length and sequence number of each message at both the sender and receiver. Explicitly document that the test leaves production unchanged. Do not run it now.

### Recovery verification

- After the fix, pair each C9→C20 msg_type 88 dispatch and receipt by chain_id. Verify that the receiver no longer reports buffer::end_of_buffer (compare E1-2-29942004-log, E1-2-37708509-log, E1-2-50764009-log and E1-2-50766081-log).
- Verify that do_recovery on C20 no longer repeatedly reports requeuing/failed to start (compare E1-2-44779145-log, E1-2-50596315-log and E1-2-50794795-log) and that recovery_ops_active and calc recovery speed no longer remain at 0 (compare E1-2-3590821-series-recovery_ops_active and E1-2-4169563-series-calc_recovery_speed).
- Verify that C09_client on C20 no longer repeatedly logs state:3 hunting for new C09 and conn_mark_down (compare E1-2-37709214-log, E1-2-37709778-log, E1-2-50766241-log and E1-2-50794161-log).
- Verify that the affected placement group changes from active+recovering+degraded to active+clean and that C9 and C20 report consistent states for the same placement group over the same time and scope (compare E1-6-1703201963-log and E1-2-50794795-log).
- Check for counterevidence. If read-only pairing shows complete data_len/msg_seq records at the C9 sender and a destination other than unknown.0 :/0, this refutes truncation at C9 dispatch. If the C20 receiver reports buffer::end_of_buffer before C9 dispatch, this refutes the hypothesis that C9 dispatch caused the decoding failure. If C9 forwarding records are incomplete or missing, successful C9 forwarding cannot be established.
- Check for counterevidence. If direct records from C10/C11/C12/C13 reveal an independent anomaly, such as a C11 quorum issue, a C13 resolution failure or a C12 upgrade step directly linked to the recovery stall, that evidence weakens or supersedes the C20 session or receive layer hypothesis.

### Risks and stop conditions

- Paired message length and sequence number records from the C9 sender and C20 receiver are missing. Without knowing where truncation occurred, any fix risks changing the wrong component.
- Direct records from C10/C11/C12/C13 are missing. This does not rule out these components. Applying a fix before investigating the missing sources could mask an independent mechanism.
- C9 logged Terminated at 04:56:34 and restarted at 04:56:35, after the recovery stall began at 00:27. Treating the C9 restart as the initial trigger would misdirect remediation.
- The similar failed_to_decode and _reopen_session counts (3338/3339) and closely spaced timestamps cannot establish causality or actual wait times. Inferring the duration or cause of the recovery stall from them would be unreliable.
- The PlacementMonitor state on C9 at 04:14:42 differs in time and scope from the C20 state at 04:17:32. Applying a fix before pairing individual records for the same placement group could lead to an incorrect assessment of the affected scope.
- Stop all corrective work and continue only targeted diagnosis if read-only checks cannot pair individual C9 sender and C20 receiver records or establish which component owns the affected operation.
- Every reviewed fix must have a rollback plan. If buffer::end_of_buffer or do_recovery requeuing/failed to start persists without improvement after a fix, or if new anomalies appear, immediately roll back the fix and restore the original state.
