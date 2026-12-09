# -*- coding: utf-8 -*-
from odoo import api, fields, models
from werkzeug.urls import url_join

from ..utils import crypto_utils


class PaymentProvider(models.Model):
    _inherit = "payment.provider"

    code = fields.Selection(
        selection_add=[
            ("alipay", "Alipay"),
            ("wxpay", "WeChat Pay"),
        ],
        ondelete={
            "alipay": "set default",
            "wxpay": "set default",
        },
    )

    # === 收款模式 === #
    alipay_checkout_mode = fields.Selection(
        selection=[
            ("qr_dynamic", "动态等额收款二维码 (当面付 precreate)"),
            ("redirect", "PC 网页收银台跳转 (page.pay)"),
            ("qr_static", "静态收款码 (人工核销)"),
        ],
        string="Alipay Checkout Mode",
        default="qr_dynamic",
        required_if_provider="alipay",
    )
    wxpay_checkout_mode = fields.Selection(
        selection=[
            ("qr_dynamic", "动态等额收款二维码 (Native API v3)"),
            ("qr_static", "静态收款码 (人工核销)"),
        ],
        string="WeChat Pay Checkout Mode",
        default="qr_dynamic",
        required_if_provider="wxpay",
    )

    # === 静态收款码 === #
    cn_static_qr_image = fields.Binary(
        string="静态收款码图片",
        attachment=True,
        help="静态收款码模式下展示的收款二维码图片。",
    )
    cn_static_qr_note = fields.Char(
        string="收款码提示语",
        default="请扫码支付与订单金额完全一致的款项，并在备注中填写订单号。",
    )

    # === 支付宝凭证 === #
    alipay_app_id = fields.Char(string="Alipay App ID", groups="base.group_system")
    alipay_private_key = fields.Char(
        string="Alipay App Private Key (RSA2)",
        groups="base.group_system",
        help="应用私钥，支持纯 Base64 或完整 PEM（PKCS#1 / PKCS#8 均可）。",
    )
    alipay_public_key = fields.Char(
        string="Alipay Public Key (RSA2)",
        groups="base.group_system",
        help="支付宝公钥（不是应用公钥），用于校验异步通知与同步回跳。",
    )
    alipay_gateway_url = fields.Char(
        string="Alipay Gateway Override",
        groups="base.group_system",
        help="仅调试用。填写后覆盖默认网关，例如本地模拟网关 http://127.0.0.1:18080/gateway.do。"
        "留空则按“实时(生产)/测试”自动选择官方网关与沙箱网关。",
    )

    # === 微信支付凭证 === #
    wxpay_app_id = fields.Char(string="WeChat App ID", groups="base.group_system")
    wxpay_mch_id = fields.Char(string="WeChat Merchant ID (MchID)", groups="base.group_system")
    wxpay_serial_no = fields.Char(
        string="Merchant Certificate Serial No.", groups="base.group_system"
    )
    wxpay_api_v3_key = fields.Char(
        string="WeChat API v3 Key (32 bytes)",
        groups="base.group_system",
        help="32 位 APIv3 密钥，用于解密回调 resource 的 AES-256-GCM 密文。",
    )
    wxpay_private_key = fields.Char(
        string="Merchant Private Key (PEM)",
        groups="base.group_system",
        help="apiclient_key.pem 内容，用于生成 WECHATPAY2-SHA256-RSA2048 请求签名。",
    )
    wxpay_public_key = fields.Char(
        string="WeChat Pay Public Key / Platform Cert",
        groups="base.group_system",
        help="微信支付公钥或平台证书，用于校验回调签名。该项为空时回调一律拒绝。",
    )
    wxpay_api_base_url = fields.Char(
        string="WeChat Pay API Base URL Override",
        groups="base.group_system",
        help="仅调试用。填写后覆盖 https://api.mch.weixin.qq.com，例如本地模拟网关。",
    )

    @api.depends("code", "alipay_checkout_mode", "wxpay_checkout_mode")
    def _compute_feature_support_fields(self):
        res = super()._compute_feature_support_fields()
        for provider in self:
            if provider.code not in ("alipay", "wxpay"):
                continue
            is_static = (
                provider.code == "alipay" and provider.alipay_checkout_mode == "qr_static"
            ) or (provider.code == "wxpay" and provider.wxpay_checkout_mode == "qr_static")
            provider.support_refund = "none" if is_static else "partial"
        return res

    def _get_default_payment_method_codes(self):
        default_codes = super()._get_default_payment_method_codes()
        if self.code == "alipay":
            return ["alipay"]
        if self.code == "wxpay":
            return ["wxpay"]
        return default_codes

    # === 网关地址 === #
    def _cn_get_base_url(self):
        """取站点根地址。website 安装时用 get_base_url()，否则回落到 web.base.url 参数。"""
        self.ensure_one()
        if hasattr(self, "get_base_url"):
            return self.get_base_url()
        return self.env["ir.config_parameter"].sudo().get_str("web.base.url")

    def _alipay_get_gateway_url(self):
        self.ensure_one()
        if self.alipay_gateway_url:
            return self.alipay_gateway_url.strip()
        if self.is_live:
            return "https://openapi.alipay.com/gateway.do"
        return "https://openapi-sandbox.dl.alipaydev.com/gateway.do"

    def _wxpay_get_api_base_url(self):
        self.ensure_one()
        return (self.wxpay_api_base_url or "https://api.mch.weixin.qq.com").strip().rstrip("/")

    # === 请求层：复用 payment 模块的 _send_api_request（统一日志与敏感字段脱敏）=== #
    def _build_request_url(self, endpoint, **_kwargs):
        self.ensure_one()
        if endpoint.startswith(("http://", "https://")):
            return endpoint
        return url_join(self._wxpay_get_api_base_url(), endpoint)

    def _build_request_headers(self, method, endpoint, payload, **kwargs):
        headers = super()._build_request_headers(method, endpoint, payload, **kwargs)
        headers = dict(headers or {})
        headers.setdefault("Accept", "application/json")
        if self.code == "wxpay":
            body = kwargs.get("wxpay_body")
            if body is None and isinstance(payload, (bytes, bytearray)):
                body = payload.decode("utf-8")
            headers["Content-Type"] = "application/json"
            headers["Authorization"] = crypto_utils.wxpay_build_authorization(
                self.wxpay_mch_id,
                self.wxpay_serial_no,
                self.wxpay_private_key,
                method,
                endpoint,
                body or "",
            )
        return headers
