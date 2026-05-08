# auto-monitor Skill

## 1. 概述

`auto-monitor` 是一个面向 OpenClaw 对话场景的 tmux 自动监控 Skill。

其目标是在 **Feishu 聊天上下文** 中，将指定 `tmux session` 绑定为可监控对象，并通过 **规则层 + 语义层** 的双层机制实现持续监控、异常告警与用户交互转发。

该 Skill 主要负责：

- 识别用户的监控相关指令
- 将监控任务绑定到当前聊天上下文
- 通过标准脚本入口启动与停止监控
- 转发用户对 tmux 的命令输入
- 在监控告警后，将可明确映射的自然语言回复转为 tmux 操作

---

## 2. 适用场景

1. **启动监控**
   - 例如：`开始监控 ada_rag_2 2 60`

2. **停止监控**
   - 例如：`停止监控 ada_rag_2`

3. **发送 tmux 命令**
   - 例如：`> ls`
   - 例如：`> ^C`

4. **查询监控绑定、状态、生命周期信息**

5. **对监控告警进行自然语言回复**，且该回复可明确映射为单个 tmux 操作
   - 例如：“继续”
   - 例如：“确认删除”
   - 例如：“停止吧”

---

## 3. 核心设计

### 3.1 身份键

监控任务的唯一身份固定为：

```text
(chat_id, profile_name, tmux_name)
```

其中：

- `chat_id`：当前 Feishu 会话标识
- `profile_name`：当前 OpenClaw profile
- `tmux_name`：目标 tmux session 名称

说明：

- `guard_minutes` 与 `cron_minutes` 仅为配置项，不属于身份键。
- 生命周期操作必须基于该身份键进行精确定位，不得模糊匹配。

### 3.2 双层监控架构

本 Skill 依赖以下两层机制共同工作：

#### 规则层（guard）

由 `tmux_guard.py` 周期抓取 tmux 输出，并执行固定规则判断，例如：

- 错误信息
- 等待输入/等待选择
- 停滞状态
- 恢复状态
- 振荡状态

规则层来源标记：

```text
【source:guard】
```

#### 语义层（agent cron）

由 OpenClaw cron 周期触发独立 agent 执行语义检查，用于覆盖规则层难以识别的异常。

语义层来源标记：

```text
【source:agent_cron】
```

---

## 4. 目录结构

```text
auto_monitor/
├── README.md
├── SKILL.md
├── references/
│   ├── operator-protocol.md
│   └── cron-prompt-template.md
├── scripts/
│   ├── monitor_ctl.py
│   ├── start_monitor.sh
│   ├── stop_monitor.sh
│   ├── test_monitor_ctl.py
│   └── tmux_guard.py

```

各部分职责如下：

- `SKILL.md`：Skill 的激活条件与执行规范
- `references/operator-protocol.md`：生命周期与命令转发协议
- `references/cron-prompt-template.md`：cron 语义检查提示模板
- `scripts/monitor_ctl.py`：确定性控制逻辑
- `scripts/start_monitor.sh`：启动监控入口
- `scripts/stop_monitor.sh`：停止监控入口
- `scripts/tmux_guard.py`：规则层守护进程
- `scripts/test_monitor_ctl.py`：核心控制逻辑测试

---

## 5. 使用协议

### 5.1 启动监控

用户命令格式：

```text
开始监控 <tmux_name> <guard_minutes> <cron_minutes>
```

示例：

```text
开始监控 ada_rag_2 2 60
```

执行要求：

1. 提取 `profile_name`
2. 提取 `chat_id`
3. 校验 `tmux_name / guard_minutes / cron_minutes`
4. 基于模板构造 `cron_spec_string`
5. 调用：

```bash
bash scripts/start_monitor.sh \
  "<profile_name>" \
  "<chat_id>" \
  "<tmux_name>" \
  "<guard_minutes>" \
  "<cron_minutes>" \
  "<cron_spec_string>"
```

不得由 Agent 手工完成以下动作：

- 手工清理旧进程
- 手工编辑 registry
- 手工拼接 cron add/remove 流程

### 5.2 停止监控

用户命令格式：

```text
停止监控 <tmux_name>
```

执行要求：

1. 提取 `profile_name`
2. 提取 `chat_id`
3. 基于身份键查找已有 session
4. 调用：

```bash
bash scripts/stop_monitor.sh \
  "<profile_name>" \
  "<chat_id>" \
  "<tmux_name>"
```

### 5.3 转发 tmux 命令

用户命令格式：

```text
> <command>
```

示例：

```text
> ls
> ^C
> up
```

处理规则：

1. 使用 `(chat_id, profile_name)` 查找绑定的 `tmux_name`
2. 将命令发送到目标 tmux session
3. 成功时保持静默
4. 仅在失败、未绑定或 tmux 不存在时返回错误信息

特殊键映射：

- `^C` → `Ctrl+C`
- `^D` → `Ctrl+D`
- `up/down/left/right` → 方向键

### 5.4 自然语言映射

若用户对监控告警的自然语言回复可以**明确映射**为单个 tmux 操作，则应直接转发。

典型映射示例：

- “确认删除” → Enter
- “继续” → Enter
- “停止吧” → `^C`
- “选 yes” → `y`
- “确认 enter” → Enter

若映射不明确，则不得猜测，应进入澄清。

---

## 6. 约束要求

本 Skill 必须满足以下约束：

1. **不得 broad kill 所有 `tmux_guard.py` 进程**。
2. guard 匹配必须至少约束：
   - `tmux_guard.py`
   - `chat_id`
   - `tmux_name`
   - `guard_minutes`
3. **不得手工修改 session registry**。
4. **不得绕过脚本入口自行实现生命周期逻辑**。
5. 用户可见消息必须保留来源标识：
   - `【source:guard】`
   - `【source:agent_cron】`

---

## 7. 验证方式

当 Skill 的生命周期逻辑发生变更时，建议执行以下校验：

### 7.1 Python 语法检查

```bash
python3 -m py_compile scripts/monitor_ctl.py scripts/tmux_guard.py
```

### 7.2 Shell 语法检查

```bash
bash -n scripts/start_monitor.sh scripts/stop_monitor.sh
```

### 7.3 单元测试

```bash
python3 -m unittest scripts/test_monitor_ctl.py
```

---

## 8. 设计原则

本 Skill 的设计原则如下：

- **精确绑定**：监控任务必须绑定到明确聊天上下文。
- **脚本驱动**：确定性生命周期逻辑必须下沉到脚本层。
- **低误伤**：多实例环境下不得误清理其他 guard。
- **可追踪**：关键状态必须可在 registry 中审计。
- **可扩展**：规则层与语义层职责分离，便于独立演进。

---

## 10. 说明

如果 `SKILL.md`、`operator-protocol.md`、脚本实现三者出现不一致，应优先修正实现与文档，使其重新收敛为同一行为约定。

对于监控类 Skill，文档一致性本身即属于系统可靠性的一部分。
