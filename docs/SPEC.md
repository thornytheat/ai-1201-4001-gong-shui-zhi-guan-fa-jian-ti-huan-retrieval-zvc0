# 业务接口与发布契约

`POST /replacement` 接收对象。`text` 为查询内容，`context` 包含业务参数，`limit` 限制返回条数。
`session` 与正整数 `turn` 必须一起出现。只有运营角色可以显式回放 `at`。时间为 UTC Unix 秒，区间左闭右开。
请求中的角色字段不参与授权。HTTP 角色由凭证分配，CLI 的 `--role` 由已获本地数据库访问权限的操作员传入。

`GET /healthz` 返回健康状态和当前发布游标。`GET /routes` 列出所有路由。
`POST /replacement/batch` 接收最多 30 个无会话请求，返回逐条结果与汇总。
`POST /replacement/inspect` 返回查询归一、来源、许可过滤、召回和排序的统计，需要运营角色。

## 发布与回滚

`POST /publications` 需要 `expected_cursor`、`effective` 和 `patch`。
`records` 用于全量档案，`changes` 接收包含 `action`、`id`、`at` 的记录级事件。`upsert` 另带 `record`。
档案记录需要 `id`、`label`，可带 `begin`、`until`、`updated`、`text`、`tags`、`roles` 与 `meta`。
发布游标单调递增。SQLite 事务并发比较当前游标。冲突返回 409，运营员可查看 `GET /versions` 后重提。
回滚请求提供 `expected_cursor`、`generation`、`effective`。回滚产生新游标，保留中间发布历史。
回执包含游标、来源摘要、原因码、匹配证据和实际业务行动。需要转人工时 `status` 为 `manual-review`。

## 当班续问与换版影响

`session` 与正整数 `turn` 一起出现时，请求属于同班次的一轮续问。回执额外携带：

- `clue_digest`：线索指纹，覆盖原文、归一工况与 `limit`。同班次同线索重试不新增回执，复用原回执；线索变化立即另开回执。
- `scope_digest`：领料作用域指纹，只覆盖该请求实际读取的在版可见卡片、生效别名、限制、检索/排序配置与排序信号。
- `release_continuity`：换版影响结论。`current-release` 表示线程首问或无锚点回放；`scope-unaffected` 表示新发布未触及本领料作用域，已查结果可继续；`recheck-required` 表示作用域命中，必须重查并另开回执，`affected_areas` 给出 `catalog-records`、`alias-rules`、`restrictions`、`configuration`、`ranking-signals`、`rewritten-terms` 中的受影响分区。

换版是否作废已查结果由作用域指纹比对决定，与发布游标本身无关：只改动无关或未生效档案的发布不会迫使整批重查。显式 `at` 的回放不带会话锚点，不读取也不写回续问表，不能改写当班续问记录。
每张回执的全部条目与 `reconciliation` 汇总只能出自同一版目录；批量汇总若混入不同游标的回执将返回 400，不产生跨版汇总。

## 身份与部署

`OPERATOR_KEY` 提供运营密钥。`READER_KEYS` 为 JSON 对象，键是读取密钥，值形如 `{"id":"reader-01","roles":["membership"]}`。
`--sample` 会加载演示角色和固定时钟，供本机操作。服务接收最大 512 KB 的请求体。持久化文件启用 SQLite WAL。
具体的档案字段、查询、变更与业务状态可以查看本工程自带的数据文件。
