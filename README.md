# DeskReminder 桌面提醒助手

Windows/Linux 后台桌面弹窗提醒软件。读取 `config.json` 中的多个提醒计划，到点后屏幕右上角弹出彩色置顶小窗，支持按间隔重复、限定星期、弹窗自动关闭、单实例运行与优雅停止。

## 运行方式

- Windows：`build.bat` 编译出 `build\reminder.exe`，双击后台运行；需要停止时运行 `stop.bat`
- Linux：`bash build.sh` 编译出 `build/reminder.linux`，直接运行；需要停止时运行 `stop.sh`

命令行参数：

```
reminder.exe [--config 配置文件] [--port 单实例端口] [--selfcheck] [--version]
```

不传 `--config` 时读取程序目录下的 `config.json`。

## 配置说明

`config.json` 根节点是一个 JSON 数组，每个元素是一条提醒计划：

| 字段 | 必填 | 说明 |
|------|------|------|
| `name` | 否 | 提醒名称，缺省为"提醒" |
| `content` | 是 | 弹窗正文 |
| `start` | 是 | 首次提醒时间，格式 `YYYY-MM-DD HH:MM:SS` |
| `interval_minutes` | 否 | 重复间隔（分钟），缺省 0。大于 0 时按间隔重复；为 0 时单次或按 `weekdays` 每天触发 |
| `weekdays` | 否 | 允许触发的星期数字列表，缺省表示每天。数字 0=周一 ... 6=周日 |
| `color` | 否 | 弹窗背景色，`#RRGGBB` 或 3 位缩写，缺省 `#FFE082` |
| `auto_close_seconds` | 否 | 弹窗自动关闭秒数。大于 0 时到点自动关闭并释放位置；缺省或 0 保持打开，点叉或 Esc 关闭 |

`weekdays` 数字对应表：

| 数字 | 星期 |
|------|------|
| 0 | 周一 |
| 1 | 周二 |
| 2 | 周三 |
| 3 | 周四 |
| 4 | 周五 |
| 5 | 周六 |
| 6 | 周日 |

每天都要 = `[0, 1, 2, 3, 4, 5, 6]`；工作日（周一~周五）= `[0, 1, 2, 3, 4]`。

## 调度行为

- 在 `start` 之前启动且当天满足 `weekdays`：首次在 `start` 触发
- 在 `start` 之后才启动：对齐相位，取 `now` 之后最近的触发点（`interval_minutes=0` 且已错过当天时等下一个匹配的星期）
- `interval_minutes > 0`：触发后按间隔计算下一次；若落点星期不在 `weekdays` 内，顺延到下一个允许日
- `interval_minutes = 0` 且配置了 `weekdays`：每个允许日的 `start` 时刻各触发一次，长期循环
- `interval_minutes = 0` 且未配置 `weekdays`：只触发一次，完成后线程退出
- 程序必须保持运行才会触发；程序未运行的时段会错过

## 非法配置

任一条计划出现非法字段（如 `interval_minutes` 为负、`weekdays` 越界或非数组、`auto_close_seconds` 为负、颜色格式错误、时间格式错误、缺少 `content` 等）时，该计划被标记为无效并跳过，不影响其他计划；有效计划为 0 条时程序退出。每个配置单独一个调度线程，单计划异常不会拖垮其他计划。

## 单实例与停止信号

程序在 `127.0.0.1:48888` 端口监听停止信号（端口被占用说明已有实例在运行，新实例退出）。`stop.bat` / `stop.sh` 向该端口发起一次连接即触发优雅退出：记录日志、回收全部调度线程、退出码 0。Windows 下 3 秒内未退出则由 `taskkill` 强制结束兜底。

## 日志

日志写入程序目录 `reminder.log`（滚动日志，2MB×3 份），包含启动信息、配置错误、每次触发时间、停止信号与退出结果。

## 自检

```
python3 reminder.py --selfcheck
```

对配置校验与调度时间计算共 19 项检查，全部通过输出 `19/19 passed`。

## 文件清单

| 文件 | 说明 |
|------|------|
| `reminder.py` | 主程序（配置校验、调度线程、tkinter 弹窗、单实例与停止信号、自检） |
| `config.json` | 示例配置（喝水提醒 90 分钟间隔且 10 秒自动关闭；取纸巾提醒每天 13:59） |
| `build.bat` | Windows 编译脚本（PyInstaller 打包 `reminder.exe`） |
| `stop.bat` | Windows 停止脚本 |
| `build.sh` | Linux 编译脚本（打包 `reminder.linux`） |
| `stop.sh` | Linux 停止脚本 |
