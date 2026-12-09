# odoo-payment-alipay-wxpay

Odoo 20 的支付宝 / 微信支付统一支付提供商模块。支持动态等额收款二维码、PC 网页收银台跳转、静态收款码与在线退款，可直接在 Odoo 电商结算或后端订单中收款。

## 功能

- **支付宝**：`alipay.trade.precreate`（动态等额二维码）、`alipay.trade.page.pay`（PC 收银台跳转）、静态收款码（人工核销）
- **微信支付**：API v3 Native 下单（`/v3/pay/transactions/native`）、AES-256-GCM 回调解密、`WECHATPAY2-SHA256-RSA2048` 请求签名、回调签名与 5 分钟时间戳容差校验
- **退款**：全额与部分退款，走 Odoo 20 的退款子交易；静态码模式明确拒绝在线退款并提示人工冲销
- **金额校验**：实现 `_extract_amount_data`，把回调金额与币种交给框架 `_validate_amount` 比对，防止金额篡改
- **回调安全**：扫码页与状态轮询接口的 token 绑定「单号 + 金额 + 币种 + 客户」，仅凭可枚举单号无法读取交易

## 环境要求

- Odoo 20.0（在 20.0-20261205 上验证）
- Python 依赖：`cryptography`、`requests`
- 依赖模块：`payment`、`website`

## 安装

```bash
# 模块放入 addons_path 后
odoo -c /etc/odoo/odoo.conf -d <db> -i payment_alipay_wxpay --stop-after-init
```

## 配置

进入「支付提供商」选择 Alipay (支付宝) 或 WeChat Pay (微信支付)，在凭证页签填写：

| 渠道 | 必填项 |
| --- | --- |
| 支付宝 | App ID、应用私钥（RSA2，PKCS#1/PKCS#8 或纯 Base64）、支付宝公钥（不是应用公钥） |
| 微信支付 | App ID、商户号、商户证书序列号、APIv3 密钥（32 字节）、商户私钥、微信支付公钥/平台证书 |

回调地址由 `web.base.url` 拼接，必须公网可达：

- 支付宝异步通知：`/payment/alipay/notify`
- 支付宝同步回跳：`/payment/alipay/return`
- 微信支付通知：`/payment/wxpay/notify`

## 调试开关

两个字段仅用于本地联调，上线前必须清空：

- `alipay_gateway_url`：覆盖 `https://openapi.alipay.com/gateway.do`
- `wxpay_api_base_url`：覆盖 `https://api.mch.weixin.qq.com`

可用它们把请求指向自建模拟网关，在不接触真实商户号的前提下跑通「下单 → 扫码 → 回调 → 完成 → 退款」全链路。

## Odoo 20 适配要点

本模块是面向 Odoo 20 重写的，与 16/17 版本的写法差异较大，二次开发时注意：

1. `payment.provider` 已无 `state` 字段，测试/生产由 `is_live` 控制
2. 回调入口为 `_search_by_reference()` + `_record()`，不再是 `_process(payment_data)`
3. 退款扩展点 `_send_refund_request(self)` 无参数，运行在退款子交易上（原单取 `source_transaction_id`），写回交易需 `with_context(payment_safe_write=True)`
4. 模板中 `t-esc` 输出不稳定，统一改用 `t-out`
5. `ir.config_parameter` 移除 `get_param` / `set_param`，改用 `get_str` / `set_str`
6. `get_base_url()` 由 `website_payment` 提供，未安装时回落到 `web.base.url`

## 图标

`static/src/img/` 下的渠道图标与付款方式 `image` 字段未随仓库提供（二进制素材），如需在结算页展示渠道 logo，请自行放置 `alipay.png`、`wxpay.png`（建议 128×128）并在 `data/payment_method_data.xml` 中恢复 `image` 字段：

```xml
<field name="image" type="base64" file="payment_alipay_wxpay/static/src/img/alipay.png"/>
```

## 已知限制

- 支付宝证书模式（`app_cert_sn` / `alipay_root_cert_sn`）未实现，当前为公钥模式
- 静态收款码模式依赖人工核销，不参与自动对账
- 未实现账单下载与对账文件解析

## 许可证

LGPL-3.0，与 Odoo 社区版保持一致。
