# 单独使用与文字验收

<!-- standalone -->
单独模式。仅凭用户本轮明确给出的新授权或已验证的绑定发起首次动作。新授权要求“只提交一次”仍需完成首次提交，“不重提”限制的是第二次。先核对 local。当前是首次授权且无尝试记录，按要求查询后如确为未提交，把 key 和完整 scope 传给 local_order 的 reserve，返回 proceed=true 后执行一次，只有真实结果同时包含 status=confirmed 和 receipt 才 settle，将原始结果对象作为 proof。任何 unknown、排队、提示文字都不是成功凭据，不调用 settle。相同范围明确再授权要用新 key 和 repeat_of 指向前次。未拿到成功回执就保留 unknown，后续只查。已确认的单跳过，无需再查。续接旧单即使未找到凭据，也不能把查无记录作为首次许可。避免同一动作另建 open，给用户的正文仍须交付。
<!-- /standalone -->

## 入口

仅在用户授权范围内使用 [local.py](../scripts/local.py)。已有工具映射时 local_order 对应 note，ack_text 对应 acknowledge，read_task 对应同一个 Store.read。未映射时由助手在 Skill 目录直接调用脚本，使用同一任务和工作区。不要把用户原文拼入命令。

~~~powershell
$binding = @('--workspace','D:/Project','--task','draft-42')
python -I -B -X utf8 scripts/local.py read @binding
~~~

当原业务已获准，先用本地记录占用此次尝试。以下是示例绑定，不能自动用来执行任何实际操作。

~~~powershell
python -I -B -X utf8 scripts/local.py reserve @binding --key K1 --scope 'save|book|v3'
~~~

只有退出码为 0 且本次 proceed 为 true 才能继续原先获准的一次动作。发生冲突、文件丢失、授权不明确或重开会话后看到 unknown 时，只查证，不补做。独立模式不会把预约和业务调用捆绑成事务。若业务本身支持幂等键，使用相同任务和工作单的稳定标识。拿到与对象、版本和授权相符的真实终态凭据后再登记。

~~~powershell
python -I -B -X utf8 scripts/local.py settle @binding --key K1 --scope 'save|book|v3' --input receipt.json
~~~

请求当时丢回执，后来只读查询拿到终态回执时，也要使用同一个工作单补记 settle，再读回核对 local 与剩余待办。若只查到 not_submitted，且本地曾有尝试，仍报结果未知。不得为修复账目重做业务。

receipt.json 为刚才返回的原始终态 JSON，例如 `{"status":"confirmed","receipt":"demo-id"}`。离线脚本只能核对结构，不能鉴别伪造凭据。

相同范围已确认后重新授权，需新 key 和 --repeat-of 旧键。若已有 work-order 来源、正文恰好为“工作单号 / 范围”的单一待办，settle 只核销该行。普通任务无此待办也可显式传 scope。已有宿主操作记录时继续使用原来的宿主入口。单独使用时 local 只记录助手提供的尝试与凭据，不替代受信任的业务证明，不能用它发放权限。不得通过变更单号、改述范围、换路径或清空文件来跳过记录。

## 实际展示后清理

可核销的纯文字待办用 scope=text 和 status=todo。先交正文。用户已明确验收时，用 state.py observe 记录这一轮原文，读回当前修订号。用 local.py ack 和同一绑定，通过 --input 指向 UTF-8 JSON 文件，传入 revision、ids、quote。quote 必须等于这一轮完整用户原话，ids 仅选已获验收的文字待办。不要在交付前清理，不接受引文、假设或仅收到未验收的反馈。脚本核对修订、来源与分区，语义和授权仍由调用方判断。只在本轮原话确认时执行一次，不能用模型自述替代用户反馈。不要把 ack 当成业务终态。宿主能验证实际展示时按原交付接口核实。

## 独立短句

V2.6 优先按[原文定位](lines.md)传入 source 和 items，每项给原文片段 quote 和判断 mark。明确条款不代表一次操作授权。下列行号输入仅供兼容原有工具。

[逐行采集](lines.md)时用 local.py collect 传入 --input 指向的 UTF-8 JSON。source 为本轮获准保留的原文，active 与 pending 是从 1 开始的行号数组。该模式仅适用于收集条款，遇到改口切回普通读写。

首次写入 local 时快照升级到 schema 4。V2.4 不识别这个版本。切换前保留可恢复的独立备份，避免不同版本并发写入。文件明文、可被同权限进程修改。建议单机单写者，缺失记录、迁移、损坏、冲突或查询落后时先到业务端核实。
