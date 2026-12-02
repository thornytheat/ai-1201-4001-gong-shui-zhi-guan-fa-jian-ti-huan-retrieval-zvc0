# 业务模块与运行边界

## 功能模块

| 模块 | 业务模块 | 功能 | 核心代码 | 单元测试 |
|---|---|---|---|---|
| M1 | plate_alias | 解析请求、约束与可检索词 | `src/valvebench/plate_alias/interpretation.py` | `tests/test_plate_alias.py` |
| M2 | water_catalog | 按发布时钟选择当前版本 | `src/valvebench/water_catalog/selection.py` | `tests/test_water_catalog.py` |
| M3 | valve_terms | 编制候选与来源证据 | `src/valvebench/valve_terms/ranking_signals.py` | `tests/test_valve_terms.py` |
| M4 | coupling_gate | 过滤不符合执行约束的记录 | `src/valvebench/coupling_gate/restrictions.py` | `tests/test_coupling_gate.py` |
| M5 | pressure_order | 择优与明确降级 | `src/valvebench/pressure_order/ordering.py` | `tests/test_pressure_order.py` |
| M6 | depot_issue | 产出操作回执并汇总 | `src/valvebench/depot_issue/outcome.py` | `tests/test_depot_issue.py` |
| M7 | shift_followup | 换版影响判定与当班续问回执 | `src/valvebench/shift_followup/service.py` | `tests/test_shift_followup.py`、`tests/test_shift_continuity.py` |

## 退化边界

| 边界 | 输入 | 风险 | 处理 | 代码位置 | 测试 |
|---|---|---|---|---|---|
| TRAP-45 | 组合字符、全角符号与 Emoji 混排 | 重写前后无法定位原文 | 保留原文 Unicode 区间 | `src/valvebench/plate_alias/service.py` | `tests/test_plate_alias.py::TestRequest::test_unicode_offsets` |
| TRAP-42 | 未来记录已到达但还未生效 | 提前参与结果 | 在读视图和候选来源按事件时间裁剪 | `src/valvebench/water_catalog/selection.py` | `tests/test_water_catalog.py::TestEdition::test_future_record_is_absent_at_query_time` |
| TRAP-26 | 旧游标与新游标竞争发布 | 覆盖当班变更 | 事务内对比游标并拒绝旧写入 | `src/valvebench/water_catalog/service.py` | `tests/test_water_catalog.py::TestEdition::test_stale_publication_is_rejected` |
| TRAP-54 | 规则或档案切换后复用旧检索结果 | 用旧来源生成新回执 | 当前来源摘要与可见列表共同标识，发布和回滚重算 | `src/valvebench/water_catalog/selection.py` | `tests/test_water_catalog.py::TestEdition::test_version_replay_restores_old_index` |
| TRAP-43 | 召回源空集 | 除零或误发一个兜底条目 | 明确零覆盖与空召回 | `src/valvebench/valve_terms/service.py` | `tests/test_valve_terms.py::TestCandidate::test_empty_corpus_remains_defined` |
| TRAP-23 | 临时限制结束时刻 | 相邻窗口被重复禁用 | 使用半开窗口 | `src/valvebench/coupling_gate/contracts.py` | `tests/test_coupling_gate.py::TestGate::test_half_open_control_window` |
| TRAP-19 | 全局和单记录限制同时命中 | 规则顺序改变处理结果 | 统一按阶段过滤并对结果归因 | `src/valvebench/coupling_gate/service.py` | `tests/test_coupling_gate.py::TestGate::test_overlapping_rules_are_order_independent` |
| TRAP-53 | 长短和空查询混合批请求 | 候选统计相互影响 | 独立计算候选和排序证据 | `src/valvebench/depot_issue/service.py` | `tests/test_depot_issue.py::TestWorkflow::test_online_and_separate_batch_agree` |
| TRAP-61 | 同班次同线索重试 | 重试被当成新批单，重复开回执 | 按线索指纹与作用域复用回执，会话锚点只前移轮次 | `src/valvebench/engine.py` | `tests/test_shift_continuity.py::TestShiftContinuity::test_same_clue_retry_does_not_open_a_new_receipt` |
| TRAP-62 | 同班次续问带来新线索 | 新线索被旧回执吞掉 | 线索指纹变化即另开回执 | `src/valvebench/shift_followup/contracts.py` | `tests/test_shift_continuity.py::TestShiftContinuity::test_new_clue_in_same_shift_opens_a_new_receipt` |
| TRAP-63 | 换版只改动与本领料无关的档案 | 整批重查耽误出库 | 以领料作用域指纹判定，作用域未变即可沿用已查结果 | `src/valvebench/shift_followup/service.py` | `tests/test_shift_continuity.py::TestShiftContinuity::test_reedition_outside_scope_keeps_receipt_and_marks_unaffected` |
| TRAP-64 | 换版停用了本领料命中的阀件 | 沿用旧版发出刚停用的阀件 | 作用域变化强制重查并新开回执，停用件不再下发 | `src/valvebench/engine.py` | `tests/test_shift_continuity.py::TestShiftContinuity::test_reedition_touching_requisition_forces_fresh_receipt` |
| TRAP-65 | 回放在线那版目录 | 改写当班续问记录 | 回放无会话锚点，不读不写会话表 | `src/valvebench/engine.py` | `tests/test_shift_continuity.py::TestShiftContinuity::test_historical_replay_never_rewrites_the_shift_thread` |
| TRAP-66 | 回执与汇总来自不同版目录 | 汇总混入跨版结论 | 汇总校验单一发布游标，跨版即拒绝合并 | `src/valvebench/depot_issue/service.py` | `tests/test_shift_continuity.py::TestBatchReleaseIntegrity::test_summary_rejects_receipts_from_mixed_releases` |

运营员可使用 inspect 查看切换前后的诊断。人工处理、禁售和权限缺失由服务使用同一套查询链路产生。

## 当班续问与换版影响

抢修班用 `session` 与递增 `turn` 标识同班次的连续询问。回执携带 `clue_digest`（线索指纹：原文、工况、limit）、`scope_digest`（领料作用域指纹：该请求实际读到的在版可见卡片、生效别名、限制、配置与排序信号）以及 `release_continuity`（换版影响结论）。

- 同线索重试：线索指纹与作用域都未变时复用既有回执，不新增回执，仅把会话锚点前移到当前轮次。
- 新线索：线索指纹变化立即另开回执。
- 中途换版：系统按领料作用域而非发布游标判定。作用域未变（如只新增尚未生效或本请求不可见的卡片）标 `scope-unaffected`，已查结果可继续；作用域命中（停用命中阀件、改写别名、限制或配置变化）标 `recheck-required` 并在 `affected_areas` 给出受影响分区，强制重查、另开回执，停用阀件不会从旧回执再次下发。
- 历史回放：显式 `at` 的回放请求不携带会话，不读取也不写回续问表，因此即使查的是在线那版也不会改写当班续问记录。
- 单一版本：每张回执的全部行与汇总都只能出自同一版目录；批量汇总遇到跨版回执直接拒绝合并。
