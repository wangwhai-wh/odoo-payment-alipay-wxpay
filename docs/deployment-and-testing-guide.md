# Odoo 20 支付宝/微信支付模块部署与联调指导书

本文说明 `payment_alipay_wxpay` 在一台独立演示实例上的部署过程、用本地模拟网关复现真实支付链路的方法，以及联调阶段实际暴露并修复的问题。目标是**不接触生产商户号、不产生真实资金流**的前提下，完整验证下单、扫码、异步回调、状态流转与退款五段流程。

所有地址、商户号、密钥均为演示用模拟值，不指向任何真实商户。

## 1 结论摘要

支付宝与微信两条通道各自完成“创建交易 → 渲染二维码 → 模拟付款 → 签名回调 → 状态置为完成 → 部分退款”的闭环，共 4 笔交易（2 笔支付、2 笔退款）状态均为 done，退款子交易正确回指原交易。

同时确认，原代码若按 Odoo 16/17 框架编写，直接装到 20 版会在建表与回调两处失败，必须完成第 6 节的适配。

## 2 部署环境与结构

目标机已运行一套生产用途的 Odoo 实例，其配置、库与数据不得改动。演示环境因此采用完全独立的第二套实例，仅在 addons 目录层面共享模块代码。

| 项目 | 生产实例（保持不动） | 演示实例 |
| --- | --- | --- |
| 服务单元 | odoo.service | odoo-demo.service |
| 配置文件 | /etc/odoo/odoo.conf | /etc/odoo/odoo-demo.conf |
| 监听端口 | 8069 | 8070 |
| 数据库过滤 | dbfilter = ^test11$ | dbfilter = ^pay_demo$ |
| 业务库 | test11、cn_test | pay_demo |
| 日志 | /var/log/odoo/odoo-server.log | /var/log/odoo/odoo-demo.log |

基础条件：Ubuntu 24.04.5 LTS、Python 3.12.3、Odoo 20.0-20261205（deb 安装）、PostgreSQL 16。模拟网关以普通用户运行，端口 18080。

## 3 部署实施

### 3.1 模块上传与安装

模块源码置于 `/opt/odoo-addons/payment_alipay_wxpay`，属主 `odoo:odoo`。上传前清除 `__pycache__`，避免 Python 3.11 字节码在 3.12 下被误加载。

| 步骤 | 命令 | 说明 |
| --- | --- | --- |
| 建库 | `sudo -u postgres createdb -O odoo pay_demo` | 库所有者必须是 odoo |
| 装模块 | `sudo -u odoo /usr/bin/odoo -c /etc/odoo/odoo-demo.conf -d pay_demo -i payment_alipay_wxpay --stop-after-init` | 前台执行，出错可直接看终端 |
| 启动 | `systemctl enable --now odoo-demo.service` | 常驻 8070 |
| 校验 | `systemctl is-active odoo-demo.service` | 返回 active 即正常 |

演示实例配置相对通用项只有三处改动：`http_port = 8070`、`dbfilter = ^pay_demo$`、独立 `logfile`；`addons_path` 保留 `/opt/odoo-addons` 与系统 addons。配置文件放在 `/etc/odoo` 下并设为 `root:odoo 640`——放在用户家目录时 odoo 用户读不到，服务会以“配置文件不存在”静默退出。

### 3.2 渠道与付款方式配置

在支付提供商中启用“支付宝”与“微信支付”，勾选已发布、测试模式，收银台模式统一选“动态等额收款二维码”。商户参数填入演示凭证；为把请求导向本地网关，使用模块提供的两个调试注入项 `alipay_gateway_url` 与 `wxpay_api_base_url`，留空时回落官方网关，因此上线前清除即可，无需改代码。

## 4 模拟网关（虚拟环境）

自建网关按支付宝 OpenAPI 与微信 API v3 的报文结构应答，并对回调做真实签名，使模块侧无需任何“假数据开关”即可走完验签、解密与状态判定逻辑。

网关用系统 Python 标准库实现，仅在加解密处依赖 `cryptography`。运行环境用 `python3 -m venv --system-site-packages` 创建，复用系统已装的 cryptography，避免在离线网络中重新拉包；Odoo 自身仍使用 deb 包的系统解释器，未做任何改动。

| 路由 | 模拟对象 | 作用 |
| --- | --- | --- |
| `/gateway.do` | 支付宝开放平台 | 预下单、生成二维码串、退款、验签应答 |
| `/v3/pay/transactions/native` | 微信 Native 下单 | 返回 code_url，校验 Authorization 签名 |
| `/v3/refund/domestic/refunds` | 微信退款 | 受理退款并生成退款单号 |
| `/mock/pay`、`/mock/pay/confirm` | 收银员操作台 | 人工触发“用户已付款”，按渠道签名后回调 Odoo |
| `/health` | 健康检查 | 返回 `{"ok": true, "orders": N}` |

回调环节是链路可信度的关键：网关用与 Odoo 侧一致的 RSA2 私钥对支付宝异步通知签名，用 APIv3 密钥以 AES-256-GCM 加密微信通知并附加签名头，因此 Odoo 的验签、解密、金额比对全部按真实路径执行。

## 5 联调验证

交易链接由 `generate_access_token(partner, 金额, 币种)` 生成，格式为 `/payment/pay?reference=…&amount=…&currency_id=…&partner_id=…&access_token=…`，打开即为收银台。

### 5.1 收银台与支付宝扫码

收银台同时列出支付宝与微信两种方式并带 Test 标记，说明处于测试模式。选择支付宝并确认后，系统创建交易并向网关取二维码，跳转到扫码页，页面显示单号、金额 199.00 CNY 与二维码。

### 5.2 模拟付款与回调

网关的模拟收银台列出待支付订单，点击“确认支付”即按该渠道规则签名并回调 Odoo。回调成功的判定标准是 Odoo 返回 HTTP 200 且响应体为 `success`，否则网关会标记失败并允许重试。

回调到达后，Odoo 依次执行签名校验、金额比对、状态写入，扫码页轮询拿到 done 后跳转结果页。金额比对依赖模块实现的 `_extract_amount_data`：回调金额与交易金额不一致时，交易会置为 error 而不是 done。

### 5.3 微信通道

微信走 APIv3：下单请求带商户私钥签名与证书序列号，应答中的 `code_url` 直接渲染为二维码；回调为 AES-256-GCM 密文，解密后取 `trade_state` 判定。演示金额 88.80 CNY，流程与支付宝一致。

### 5.4 交易台账与退款

联调结束后交易列表应出现 4 行：两笔正数支付与两笔负数退款，状态全部为已完成。退款在交易表单的“退款”智能按钮发起，模块向网关提交退款请求后把退款单号写回退款子交易的 `provider_reference`。

> 某些 deb 环境下后台列表加载会弹一次 `@web_tour/tour_helpers` 前端脚本错误提示，与本模块无关，关闭后列表与表单功能正常。

## 6 联调中修复的问题

| 序号 | 现象 | 根因 | 处理 |
| --- | --- | --- | --- |
| 1 | 扫码页与轮询接口返回 403 | 生成 access_token 用（单号、金额、币种、客户）四参数，校验时只传三参数且顺序不同 | 统一为四参数同一顺序 |
| 2 | 跳转扫码页后参数丢失，落到 403 | GET 表单把参数写在 action 的查询串上，提交时被表单数据覆盖 | action 只留路径，参数改为隐藏字段 |
| 3 | 页面单号、金额显示为空白 | Odoo 20 模板中 `t-esc` 不再可靠输出 | 全文件替换为 `t-out`，脚本取值改走 `data-` 属性 |
| 4 | 退款时报 UserError：交易不可直接更新 | 20 版对 `payment.transaction` 写入加了守卫 | `_send_refund_request` 内进入 `payment_safe_write` 上下文 |
| 5 | 配置脚本报 AttributeError | `ir.config_parameter` 移除 `get_param` / `set_param` | 改用 `get_str` / `set_str` 等新接口 |

第 4 条值得单独提示：退款方法运行在**退款子交易**上而非原交易，取原单须读 `source_transaction_id`；方法签名不带参数，退款金额从子交易自身读取。按 16 版写法在方法内直接给原交易赋值，在 20 版一定报错。

## 7 上线切换检查清单

| 检查项 | 要求 | 不满足的后果 |
| --- | --- | --- |
| 网关覆盖项 | 清空 `alipay_gateway_url`、`wxpay_api_base_url` | 请求仍打到本地网关 |
| 测试模式 | 取消勾选，`is_live` 置真 | 真实用户看到 Test 标记且不扣款 |
| 站点地址 | `web.base.url` 为公网可达的 https 地址 | 异步通知无法回送，交易停在待支付 |
| 支付宝密钥 | 应用私钥与支付宝公钥成对，RSA2 | 验签失败，回调被丢弃 |
| 微信密钥 | APIv3 密钥 32 位、证书序列号与私钥匹配 | 下单 401 或回调解密失败 |
| 退款能力 | 付款方式 `support_refund` 设为 partial 或 full_only | 交易表单无退款按钮 |
| 金额校验 | `_extract_amount_data` 返回实付金额 | 篡改金额的通知也会置为完成 |
| 日志脱敏 | 网关日志不落私钥与完整报文 | 密钥随日志外泄 |

## 8 故障排查

| 现象 | 优先排查 |
| --- | --- |
| 收银台没有支付方式 | 渠道是否已发布、付款方式是否启用、币种是否激活 |
| 扫码页 403 | 链接是否过期、四个 token 参数是否与生成时一致 |
| 下单请求超时 | 实例出网是否受限、网关地址是否正确 |
| 回调返回 404 | `web.base.url` 是否为外部可访问地址 |
| 支付宝验签失败 | 填入的是应用公钥还是支付宝公钥 |
| 微信返回 401 | 平台公钥与证书序列号是否对应、时间戳是否超过 5 分钟 |
| 交易长期停留待支付 | `payment.processing_cron` 是否运行、日志有无异常 |

## 附录 常用命令

| 用途 | 命令 |
| --- | --- |
| 查看演示实例状态 | `systemctl status odoo-demo.service` |
| 重启演示实例 | `systemctl restart odoo-demo.service` |
| 查看演示日志 | `tail -f /var/log/odoo/odoo-demo.log` |
| 重启模拟网关 | `systemctl restart mockgw.service` |
| 交互式改库 | `sudo -u odoo /usr/bin/odoo shell -c /etc/odoo/odoo-demo.conf -d pay_demo --no-http < /tmp/x.py` |

交互式改库时务必先把脚本落盘再重定向给 `odoo shell`，不要把密码与脚本同时塞进标准输入，否则脚本会被截断，现象是只有前几行生效。
