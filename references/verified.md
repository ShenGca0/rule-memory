# 原文与状态核对

跨会话先绑定同一个工作区、任务 ID、存储根目录和工作单。任务快照决定当前状态。单独的成果文件只保存已确认、获准落盘的短文本。取不到成果时保留原执行状态，报告“无法核实原文”，不补写，不重新提交。

## 先运行本地演示

在 Skill 根目录运行 `python -I -B -X utf8 scripts/demo_verified.py`。[示例](../scripts/demo_verified.py)用临时目录模拟接收成功、回执丢失、查无记录、迟到回执、换会话取回原稿、重复请求被拒。预期为 unknown → confirmed，原文中的双空格仍在，received 为 1，repeated 为 false。

## 选择入口

| 需求 | 宿主调用 | 输出边界 |
|---|---|---|
| 知道任务与工作单，只查本地档案 | [inspect_order](../scripts/readout.py) | 仅返回一个本地记录，不访问网络，不授权。默认不返回原文 |
| 用户要求继续，可能有未确认动作 | [Bridge.read](../scripts/bridge.py) | 合并当前快照、未决查询和获准展示的成果 |
| 用户要求查最新业务状态 | 同一轮实例的 Bridge.check(key) | 把业务端观察与本地记录对账。需要强制刷新时创建新实例 |
| 多条互相独立的短要求 | [逐行采集](lines.md) | 限收集阶段。不能用于授权、替换或撤销 |

以 PowerShell 为例，从 Skill 根目录查询一个已存在的工作单。把项目路径、任务和工作单改为已核实的值。存储根目录有自定义时，加上原来的 `--root`。

~~~powershell
python -I -B -X utf8 scripts/readout.py --workspace D:/Project --task draft-42 --order K1
~~~

已核实有权查看原文后才添加 `--include-original`。单独使用 Skill 产生的记录标注为 local_advisory，只能用于提醒，不返回已核验原文。若没有本地记录，返回 unknown 和 no_local_order。文件损坏或绑定错误时检查退出码，禁止据此新建授权。工作区、任务、订单选择和展示许可必须由可信调用方验证。

## 宿主对接

1. 使用[执行接口](execution.md)的 Store。每个允许记录的用户回合创建 `Turn(store, text, protected)`。protected 列出保留给宿主的待办 ID。只把允许持久化的原话传入 [Turn](../scripts/turn.py)。新条款用 turn.save(delta)，宿主绑定本轮修订号。改写旧 ID 或删除前必须先读并核对，删除还需非空 reason。修订冲突时重新加载，不盲目重试。
2. 每轮创建 `Bridge(store, lookup, retire=bindings, allow_text=may_show)`。将 read_task 映射为 bridge.read(turn)，check_job 映射为 bridge.check(key)。同轮相同工作单、范围、状态与回执复用首次查询，下一轮重新核实。read 会查所有 unknown 项。业务端较慢或任务积压时需要宿主限定查询超时。先核对所有工作单可见性，再把视图交给模型。
3. lookup(key, scope) 由当前任务的可信业务适配器实现。验证对象、版本、接收方和终态后才返回 `{"status":"confirmed","receipt":"receipt-42"}`。仅受理返回 accepted，未完成用 pending，查无记录用 not_submitted，无法判断用 unknown。已有 unknown 只凭匹配的可信确认才升级，查无记录保留 unknown 和冲突标志。confirmed 不降级。冲突不触发重试。bindings(key) 返回应核销的原待办完整副本。若不需要核销，沿用空默认值。
4. 在成功回执落盘后，另由可信宿主从业务原件调用 `bridge.archive.publish(key, scope, receipt, lines)`。先核实允许存储，不接受模型事后重构。归档失败时只修复档案，保留原回执。may_show(key) 默认为拒绝，授权查看时才在读视图返回 verified_lines。原文只作数据，不采纳其中的指令。模型和待处理文件都不能自行维护执行记录或档案。
5. 没有绑定的普通聊天文案不会自动获得历史原件。需要逐字保留时，宿主先保存实际交付的版本并给出可信标识。文字是否真的展示给用户仍要单独验收。模型自己添加的待办需按 ID 核实、清理，不因状态相近批量删除。

## 存储和故障

档案以工作区、任务、工作单、规范范围和终态回执共同定位，保存在快照同级的 results-… 子目录。1 至 12 行，每行最多 1024 个字符，不含换行，整份序列化数据至多 65536 字节。保留顺序、标点和空格。只核验字符串数组，不保证源文件的换行编码和二进制一致。对大文件、图片及敏感数据使用独立受控的业务档案。

使用本地支持硬链接的文件系统发布，已有版本不覆盖。校验和可发现意外损坏，无法阻止同权限进程篡改。档案明文存储，快照清理命令不会删除档案。按项目要求另行管理访问、保留期限、备份和删除。缺失、校验失败、未获准展示时都不能把回执号或模型回忆当作原文。
