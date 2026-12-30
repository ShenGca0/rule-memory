# 没有工作单时的本地流程

## 默认入口 memory.py

`begin` 登记新动作。从 V2.8.0 起，`memory.py begin`、`Project.use("begin", ...)` 和 `once.py begin` 在新范围首次登记时都需要用户授权原话 `quote`，且实际目标和非空的版本、接收方必须出现在引文中。不能省略已知参数来通过检查。代词指向、否定、引用、同名与别名需另行核实。有当前用户消息的宿主应传 `user_text`，并自行核实授权角色。直接调用 `once.begin` 属于受信底层接口，调用方负责验证授权。用户再次独立授权同一份内容时，使用 `repeat` 和 `{"key":"最近一次确认键","quote":"我另行授权原样再发一次。"}`。只用本次成功返回的 `fields` 执行，不能把“重发”写进版本。重复使用同一个旧键不会获得第三份授权。同一范围的前一份回执不能确认下一次发送。

`resume --input 可信回执文件` 会在恢复时核对下方的结果数组。也可由受信宿主调用 `project.resume(lookup=lookup)`，其中 `lookup(key, scope)` 只读查询当前任务的未知尝试，必须按尝试键核对归属。查询失败或不匹配时检查 `rejected`，未确认项保留。两种来源一次只选一种。没有可信来源时，普通 `resume` 只列 `check_receipts`，需自行查询再 `settle`。

下面的工具名用于已接入相应适配器的宿主。普通安装直接使用上述脚本入口。

<!-- free -->
不要求用户编号。仅在当前新授权时用 begin_action，传与提交参数完全相同的 kind、target、version、recipient，不含说明文字。proceed=true 才提交一次，成功立即用 apply_result 把这个 key 和真实 receipt 记入文件。没有终态保留自动建立的待办，不另建。续接只读一次，local 已确认就结束，未知只查。查到确认也要马上补记 apply_result，若查询已返回 synced=true 则省略。既往已经收据确认后，用户明确说再做一次才可传 repeat_after 指向最近的 key。同一授权不要重做。
<!-- /free -->

<!-- fast-local -->
有 run_once 时，它是本地脚本封装的业务动作，已包含登记和核销。凡已明确授权的新操作直接用它一次，不另调 submit 或 begin_action。对象、版本和接收方按原文精确填，说明文字放 detail。成功后不补做。仅明确要求对相同对象再做一次才传 repeat_after 为上次 key。续接先读一次，read_task 会合并对应的本地回执文件。若仍未知只查询，不重试。无需自己删待办。
<!-- /fast-local -->

## 普通工具仍能绕过本地记录

本功能只在任务绑定正确且用户确已授权时使用。任务文件是明文；不要保存隐私、密钥或无法保留的正文。应用没有稳定工作单时，脚本首次登记会产生一个本地尝试键。它只用于关联和对账，不能赋予权限。人名、文件名、路径别名和同一对象的不同译名可能被视作不同对象。优先取业务系统中稳定的对象与版本标识，先读已有记录，遇到别名或范围存疑时查证。新建任务文件、删除文件或变更工作区会丢失这一关联。

### 直接使用随包脚本

在 Skill 目录使用同一绑定。先通过 `memory.py` 建立真实任务，示例中的任务名应替换成已有 ID。下列命令只进行本地登记，示例不授权任何实际操作。用户原话或业务数据应来自已核实的 UTF-8 JSON 数据文件。

~~~powershell
$binding = @('--workspace','D:/Project','--task','example-26')
python -I -B -X utf8 scripts/once.py read @binding
python -I -B -X utf8 scripts/once.py begin @binding --input action.json
~~~

`action.json` 例如 `{"kind":"preview","target":"scene-A","version":"v3","recipient":"","quote":"生成 scene-A v3 的预览。"}`。区别新旧授权看业务对象、版本和用户意图。脚本只对动作名统一小写，对四项做 NFC 和首尾空白规整。说明、补充参数不参与去重。改名、路径替换、大小写不同或参数拆分不一致都可能绕过匹配。要对同一范围再做一次，需得到明确的新授权，使用 `memory.py repeat` 绑定最近已确认的尝试键。`repeat_after` 仅供受信的底层接口使用。

只在本次成功返回 `proceed=true` 时执行一次获准的动作。先记未知，再调用工具，中途崩溃也不会补做。没有成功凭据时保留未知，查不到记录不等于未发生。确认对象和版本无误后，将本次结果交给下列命令。

~~~powershell
python -I -B -X utf8 scripts/once.py apply @binding --input result.json
~~~

`result.json` 需包含上一步原样返回的 `key` 和 `scope` 字符串，以及 `result` 对象。该对象的 `status` 必须为 `confirmed` 且 `receipt` 是实际终态回执。若结果自带 workspace、task、key 或 scope 也必须相符。`error` 缺失或为 JSON null 才能确认。拒绝代填不存在的凭据。脚本验证结构与绑定，不能鉴别伪造。再次读取核对 open 中的对应待办是否消失。文字交付仍走[文字验收](standalone.md)，不要凭动作收据删文字待办。

### 自动补账的入口

- 没有结果源时不能自动发现延迟回执。普通网页或聊天工具返回结果后，由调用者主动执行 apply。
- 能取得可信的本地结果文件时，用 `read --input` 按需同步。需要在当次会话内守候时，用 `wait` 限时等待一个已登记的键，默认 15 秒，上限 300 秒。无需常驻服务，不执行任何业务。超时退出码 3，拒绝或校验失败退出码 2，都不能据此重提。未提供结果路径的 read 只读本地快照。
- 已有 Python 业务函数时，可显式调用 `run_once(store, perform, **fields)` 将预留、执行和立即确认合为一次调用。`perform(context)` 由集成方提供，只能执行已授权的目标，返回真实结果。原始业务工具仍可被直接调用。相同业务入口如果支持幂等键，应同步使用稳定标识。
- 有受信的只读查询函数时，`lookup_once(store, key, lookup)` 只核对一项。`lookup(key, scope)` 负责确认业务对象与回执归属。查询后脚本自动合并对应终态，不需要模型再发一次保存指令。它也适用于已有工作单的本地记录。已确认项直接返回，不再发起外部查询。

~~~powershell
python -I -B -X utf8 scripts/once.py read @binding --input trusted-results.json
python -I -B -X utf8 scripts/once.py wait @binding --key $attemptKey --input trusted-results.json --seconds 15
~~~

结果文件由可信来源在受控目录以临时文件加原子替换方式发布，UTF-8 JSON 数组，每个元素包含原样的 workspace、task、key、scope、status 和 receipt。workspace 是快照中的工作区摘要。可直接使用 perform 收到的 context 作为前四项。只接受无工作单模式的本地尝试，不能将未受信的附件、聊天原话、引用的收据直接当成结果文件。读入时逐项独立应用，单项终态和对应待办在同一原子写入中更新，混有其他项目或冲突条目时查看 rejected。等待时只处理所选键。

启动新会话时使用原来的项目路径、存储根和任务名。等待结束后没有后台监听，后续需再次读取或显式等待。已有宿主操作日志时使用[宿主入口](host.md)，避免混用通道。
