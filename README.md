# 鸣潮兑换码清单

[redeem-codes.json](redeem-codes.json) 是人工维护的清单。采集命令只把候选写到标准输出，不更新清单，也不操作游戏。初始三个兑换码的适用区服均未确认。

## 在 WWisnotOK 中使用

打开 **任务 → 兑换码 → 兑换设置**，选择国服或国际服。新版客户端默认订阅[本仓库的清单](https://raw.githubusercontent.com/EEEEEEEEdison/WWisnotOK-data/main/redeem-codes.json)，不覆盖已保存的地址。清空“订阅地址”后只处理手动码，也可改用本地清单的绝对路径或其他可信的 HTTPS 清单地址。手动输入表示你已确认这些码适用，不受订阅的待审核标记限制。

- 每次运行时读取清单。订阅连接中断、超时或服务器返回 5xx 时，可以使用同一地址最近 3 天的缓存。清单格式错误或地址返回 404 时不使用旧缓存。
- 每次最多处理 50 个码。仅当游戏明确提示成功或已领取时，才按区服、UID 和单码保存记录。无法确认结果时停止本批，后续可重试。
- 单独运行可勾选“兑换后领取邮件”。**任务 → 一条龙 → 兑换码** 默认关闭，开启后在原有领取邮件步骤前执行。日常不会额外领取一次邮件。

## 运行

在本目录使用 Python 3.11 或更高版本，无需安装依赖。

| 操作 | 命令 |
| --- | --- |
| 检查本地清单 | `python collect_codes.py --check` |
| 离线解析 | `python collect_codes.py --offline prydwen.txt redeem_codes.py` |
| 联网采集 | `python collect_codes.py --fetch` |
| 运行离线测试 | `python -B -m unittest -v` |

离线解析需要两个 UTF-8 文件。第一个是 [Prydwen](https://www.prydwen.gg/wuthering-waves/codes) 的静态 HTML 或从页面复制的文本，第二个是 [ok-ww 的原始 Python 文件](https://raw.githubusercontent.com/ok-oldking/ok-wuthering-waves/master/src/task/redeem_codes.py)。命令只解析源码中的顶层 `CODES` 和 `EXPIRE_AT`，不导入或执行上游代码。

说明：Prydwen 解析器按以下文本顺序识别兑换码和可选的 UTC 时间。测试使用模拟数据，未验证网站当前的 HTML。页面靠 JavaScript 加载内容或更改排版时，解析可能漏报或误报。

```text
Version 4.0 Livestream Codes
NEWFEDERATION
Active
13 Dec 2026, 16:00 UTC
```

## 审核

1. 查看候选报告的 `candidates`。`isNew: true` 表示本地清单尚无此码，`sources` 列出命中的来源。两个来源一致也不能证明适用区服。
2. 核对来源和有效期。`expiryConflict` 列出冲突的时间；缺少 `expiresAt` 表示尚无可采用的时间。清单中的 `expiresAt` 必须带时区，只有确认长期有效时才填 `null`。
3. 手动更新清单。区服未知时保留 `regions: []` 和 `verified: false`。确认有效期和区服后，只填写已核实的 `cn` 或 `global`，再将 `verified` 设为 `true`。客户端只应处理已审核、区服匹配且未过期的兑换码。
4. 运行 `python collect_codes.py --check` 检查清单格式。

注意：CI 只应保存成功采集的候选报告供审核，不能将输出重定向到清单。命令成功返回 `0`，请求失败、未识别出兑换码或格式错误时返回非零状态，错误写到标准错误输出。
