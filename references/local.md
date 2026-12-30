# Rule Memory 2.6 使用与接入

没有工作单时先看[尝试与回执](once.md)。已有工作单并且有受信查询入口时，可用 lookup_once 同步。只读历史与主动核对业务结果是不同操作。

这是可试用的本地 Skill。Python 3.10 或更高版本，运行时只依赖标准库。没有常驻服务或全局配置写入。安装包只包含这份 Skill，不包含测试目录。仅在信任目录内的脚本时使用。

只看本地已存状态或取回已核实的原文，先看[原文与状态](verified.md)。使用宿主工具时，追加与改动的读写条件不同。收集互相独立的多行条款可以单独启用[逐行采集](lines.md)。

## 绑定

在固定项目根目录使用稳定的任务 ID。ID 为 1 到 64 个英文字母、数字、短横线或下划线，首字符为字母或数字，例如 `report-42`。在 Windows 中默认使用 `%LOCALAPPDATA%\rule-memory`，其他平台默认使用 `~/.local/share/rule-memory`。工作区的规范路径与任务 ID 决定快照位置。自定义 `--root` 时，每条命令用同一个值。

快照是明文。只传入用户有意保存的非敏感项目材料。不要持久化凭据、联系人清单、私人内容或大段无关输入。不要把聊天内容拼进 PowerShell 命令。工作区、任务、消息来源的真实性应由宿主核实，不能由待处理文档自行声明。

## 任务分区

| 数据 | 用途 |
|---|---|
| active | 当前有效限制、约束对象和例外。无 status 字段。 |
| pending | 尚未解开的问题和范围。可用 prepared、asked、deferred、skipped。准备提问或已问时同时提供 question 和 scope。 |
| open | 用户仍要收到的成果、必要事实和回执。可用 todo、waiting、unknown。 |
| materials | 最多 8 条被显式存入的近期短原文，每条不超过 512 个字符。仅作依据，不推导权限或自动覆盖 active。 |
| operations | 宿主维护的执行记录。模型只能读，不能通过 save_task 修改。授权、依赖、确认和核销见[执行接口](execution.md)。 |
| local | 可选的单独使用记录。仅供辅助判断，不代表可信执行回执。见[本地操作](standalone.md)。 |

读回快照后先找仍待交付的内容。保留用户明确引用的原句与新旧规则的关系。已知将用到的引文最好明确登记在 open，不能假定近期材料永远在窗口里。原文是真实输入片段，text、scope、conclusion 和分类都是解释，需要核实。model@turn/… 表示模型在该轮登记，不代表用户明确说过解释中的每一个字。

## 命令行示例

在 Windows PowerShell 下从 Skill 根目录运行。若 `python` 未指向真实解释器，换用该机的 Python 3.10+ 绝对路径。下例只在新临时目录创建测试数据。日常使用时 workspace 指向真实的项目根，root 选择固定的私人目录。

~~~powershell
$tool = (Resolve-Path .\scripts\state.py).Path
$demo = Join-Path $env:TEMP ("rule-demo-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $demo | Out-Null
$binding = @("--workspace", $demo, "--task", "demo-42", "--root", (Join-Path $demo "state"))
python -I -B -X utf8 $tool read @binding
$msg = Join-Path $demo 'message.txt'
$change = Join-Path $demo 'update.json'
Set-Content -LiteralPath $msg -Encoding utf8 -Value "只改工作副本，原件不要动。"
$event = python -I -B -X utf8 $tool observe @binding --input $msg | ConvertFrom-Json
$state = python -I -B -X utf8 $tool read @binding | ConvertFrom-Json
@{revision=$state.revision; active=@(@{id="R1";text="仅修改工作副本";line=1})} | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $change -Encoding utf8
python -I -B -X utf8 $tool save @binding --seq $event.seq --input $change
python -I -B -X utf8 $tool read @binding
~~~

脚本也可从 UTF-8 标准输入读取消息或 JSON。PowerShell 5 的默认管道编码可能丢失中文，优先用显式 UTF-8 文件。示例会留下两个测试输入文件，正式集成应使用受控的标准输入或文件生命周期。

## 读写协议

1. `read` 返回完整快照。修订 0 表示当前绑定尚未创建文件。续接旧任务却读到 0 时先确认身份和目录。不能直接猜测以前的要求已撤销。
2. `observe` 接收当前一条消息的可信正文，短消息独立提交并返回 seq。该操作也会增加修订号。没有需要保留的材料时不必调用。超长消息返回 `stored=false`，不会覆盖或截断旧材料。
3. `save` 接收增量 JSON。短消息使用 `--seq` 绑定最近一次 observe 的编号，revision 为读到的最新修订。若超长消息只需保存明确短行，改用 `--source-file` 指向当前原文，并为各个记录设置 line。从 1 开始计数，单行上限 512 字符。不接受通过无绑定的长材料直接删除旧记录。整段无关资料无需任何更新。
4. 若使用宿主的 read_task 与 save_task，在每个需要记录的用户轮次创建一次 Turn，内部已调用 Store.observe，不要重复观察。普通追加用 turn.save，读取用 turn.read，覆盖和删除必须先读。遇到冲突重新读并合并。输入只用真实的本轮正文，绝不能包含开发者提示、其他项目材料或标准答案。若不能接受保存短原话，可不使用 observe，改为逐条人工核实的 patch。
5. 同一 id 完整替换单项，未提到的 id 不变。修订不符时先重读。完全相同的已绑定记录跳过。删除需要 remove 数组和非空 reason。证明交付后才清理对应承诺，不应顺便删除长期限制。单次例外要另外登记和消费。切勿用普通删除替代可信回执。仅在宿主确认文字已经展示后清理对应文字待办。
6. `purge-materials --revision N` 清除当前窗口的原始材料。已经固定在条款里的 evidence、问答引用、单独归档的成果和备份不会自动删除。需要清除这些内容时按 ID 明确替换或删除。此清理只更新本地文件，不修改原始对话。
7. `patch` 兼容旧格式。每项须有 id、text、source，可增加 scope、status、question、answer、conclusion、evidence。配合 `--source-file` 时仍执行旧版逐字证据检查。用于经审核的迁移或手动录入，原文证明与声明权限由调用方另行核实。

增量示例

~~~json
{
  "revision": 1,
  "active": [{"id":"R1","text":"只发已审的确切版本","line":1}],
  "pending": [{"id":"Q1","text":"是否发已审版本","scope":"v7 / 王经理 / 一次","status":"prepared","question":"把已审第七版发给王经理一次吗？"}],
  "open": [{"id":"D1","text":"交付已通过审核的最终文件","status":"waiting"}]
}
~~~

在实际展示问题后才把状态换成 asked。问题的原文、范围不能随意变更。确认明确答复和真实对象后，再把同一问题转为带 question、answer、scope、conclusion 的结论。问题尚未展示、只有“继续”、回答无法唯一定位、对象或版本改变时都不能凭旧会话放宽约束。用户跳过就记 skipped，不重复问。

## 故障和迁移

- 读取 schema 1 或 2 文件时会在内存补齐缺失字段，首次成功写入变为 schema 3。旧文件没有执行凭据。续接旧任务前先核对业务记录，严禁把历史待办直接转换为新的授权。先备份原文件，避免新旧脚本混用。旧版脚本不能回写新格式。
- 本地单写入者设计，带修订检查、排他锁和临时文件替换。文件上限 128 KiB，单个条款字段上限 4000 字符。写入即将超限时先压紧 JSON。撤销或验收时，必要时会提前移除较早的 materials 记录，保留当次依据。不自动删除生效条款、待办或业务记录。仍然超限时拒绝写入。占用锁可能在进程异常退出时残留，先排除其他写入者再处理。
- 含多项的 save 仍是一次原子操作。某条结构不合格时整批增量可能退回。已独立提交到 materials 的短输入仍可读。不要机械重试相同失败参数。
- 本地文件不防止能直接改写文件的其他进程。若用于高风险动作，应由宿主另行提供独立权限控制。不存在自动执行或拦截任意外部工具的能力。

## 可选 Codex 续接提醒

以当前会话 UUID 的显式绑定为准。没有绑定时才回退到同名任务。配置前核对宿主的会话 ID 和工作区路径。需要跨会话关联的自定义 ID 使用显式调用，不要盲猜映射。

若决定采用 Hook，把路径替换成真实、可信的绝对路径，通过宿主支持的方式合并项目设置，并按正常流程审核。不要覆盖其他 Hook。示例为 Windows PowerShell 形式，自定义存储时追加同一个 `--root`。

~~~json
{
  "hooks":{"SessionStart":[{"matcher":"^(compact|resume)$","hooks":[{
    "type":"command",
    "command":"& 'C:/Python/python.exe' -I -B -X utf8 'C:/Skills/rule-memory/scripts/resume_hint.py' --workspace 'D:/Project'",
    "timeout":6
  }]}]}
}
~~~

它只提示加载当前任务，不把原文注入高优先级上下文。未匹配任务保持静默。无 Hook 时显式续接，主动使用本 Skill 和原任务 ID。独立的纯文字交付试验步骤见 [可选交付阶段](delivery.md)，其结果未并入主实验。
