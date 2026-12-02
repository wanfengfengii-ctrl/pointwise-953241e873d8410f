# 滨河市民口述史展导览服务

采集团队交付讲述次序和录音出处。编辑登记录音、检查校样并冻结发行。值班员装场、排入整段录音并逐段确认出声。编辑可在现场办理一次勘误，核对员在收场后查领实际回听清单。

## 本地运行

需要 Python 3.11，仅使用标准库。由平台物化的项目根目录执行以下命令。

```sh
python3 -B check_project.py
python3 -B -m unittest discover -s tests -t . -v
python3 -B demo.py
python3 -B -m service.http --data-dir ./workday --port 8765 --sample
```

服务只监听 `127.0.0.1`。样例启动输出各稿版对应的冻结发行号。重复使用同一目录会保留用户工作稿、录音和首次装入的发行号。可省略 `--sample` 以打开已有业务目录。上游系统可在发行侧用 `ScriptStore.register` 和 `WorkingEditionStore.save` 导入原稿与工作稿，调用方使用 `EditorDatabase.write()` 管理事务。`editor.sqlite3` 保存上游登记、发行和勘误原单。`playback.sqlite3` 保存场次、整段承诺、实播及固定回听。

## JSON 接口

写请求的字段如下。标识是非空字符串，路径里的标识按 URL 转义。校样结果和回听的数组顺序具有业务含义。响应中的序号从 1 开始，切点及毫秒累计位置从 0 开始。

| 方法和路径 | JSON 请求字段 | 业务结果 |
| --- | --- | --- |
| `POST /recordings` | `script_id`, `recording_id`, `duration_ms`, `units`, `source` | 已登记的整段录音 |
| `POST /proofs` | `edition_id`, `recording_ids` | `coverage`, `issues`, `total_ms` 和工作稿身份 |
| `POST /releases` | `edition_id`, `recording_ids` | 含 `release_id`、录音和单元顺序的冻结快照 |
| `POST /shows` | `show_id`, `release_id` | 按所给冻结发行装场 |
| `GET /shows/{show}` | 无 | 原装发行、当下实播发行、场次状态、待播队列和实播账 |
| `POST /shows/{show}/play` | `operation_id`, `action` 为 `queue` 或 `play` | 整段入队承诺或整段出声结果 |
| `POST /shows/{show}/corrections` | `request_id`, `old_release_id`, `new_release_id`, `first_changed_unit` | 可查询的原单状态 |
| `GET /shows/{show}/corrections/{request}` | 无 | 原单，成功时含 `cut` 和 `first_sequence` |
| `POST /shows/{show}/close` | 空对象 `{}` | 固定 `close_id`，重复调用复领原号 |
| `GET /reviews/{close}` | 无 | 固定实播 `entries`、`coverage` 和 `total_ms` |

录音覆盖是原稿中连续、非空的具名单元片段，`duration_ms` 是正整数。校样按提交顺序展开录音覆盖，每次录音出现都计入时长。识别出的覆盖问题留在 `issues` 中，未知录音或稿版返回对象错误。存在校样问题的序列无法冻结发行。调整工作稿后，已经冻结的发行仍按原号读取。

已装载的场次状态随首排、首播和收场依次进入 `open`、`in_progress` 和 `closed`。`queue` 形成不可拆分的承诺，`play` 兑现队首。相同的场次和操作号绑定第一次成功动作，重复提交返回同一结果。首排后可申请本场一次勘误。接续发生在新旧发行的共同完整录音边界，需兑现已排旧录音且赶在首个订正单元开播前。系统在可兑现范围内选最早的共同边界。原单状态为 `pending`、`succeeded` 或 `rejected`。新稿仅排入时仍是 `pending`。成功结果以首次新稿实播为准，可经原号查询或复领。已拒绝的原单可查，原导览继续。同号异参返回冲突。

无效输入返回 400，未知对象或路径返回 404，重复标识、异参或现场状态不允许时返回 409。录音覆盖无效、发行校样未通过或换稿输入的发行不相容时返回 422。勘误现场拒绝在提交接口返回 409 及原单，在查询接口返回 200 及同一拒绝结论。未完整实播时无法收场。回听条目带原录音号、实播发行号、稿版号、出处、覆盖及累积时间，后续另发稿件不会修改已保存的清单。

## 工作日样例

原稿顺序是 a、b、c、d。原发行是 [a,b] 600 毫秒、[c] 400 毫秒、[d] 300 毫秒。新版是 [a] 280 毫秒、[b,c] 690 毫秒、[订正 d] 350 毫秒。旧 [a,b] 实播后申请勘误，下一整段仍是旧 c，随后实播新 d。固定回听覆盖 a、b、c、d 各一次，共 1350 毫秒。完整回归验证该链路及合录拒绝、已承诺前沿、失答重开、正常原版 1300 毫秒收场和初始化保留编辑等场景。
