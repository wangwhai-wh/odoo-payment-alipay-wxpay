# -*- coding: utf-8 -*-
import json
import logging
from datetime import datetime, timedelta, timezone

from werkzeug.urls import url_join

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError
from odoo.addons.payment import utils as payment_utils

from ..utils import crypto_utils

_logger = logging.getLogger(__name__)

CN_TZ = timezone(timedelta(hours=8))


class PaymentTransaction(models.Model):
    _inherit = "payment.transaction"

    cn_qr_code_url = fields.Char(string="Exact-Amount QR Content", readonly=True)

    # ------------------------------------------------------------------ #
    # 渲染：生成二维码 / 组装收银台参数
    # ------------------------------------------------------------------ #
    def _get_specific_rendering_values(self, processing_values):
        res = super()._get_specific_rendering_values(processing_values)
        if self.provider_code not in ("alipay", "wxpay"):
            return res
        return self._cn_prepare_rendering_values(processing_values)

    def _cn_get_checkout_mode(self):
        self.ensure_one()
        provider = self.provider_id
        if self.provider_code == "alipay":
            return provider.alipay_checkout_mode or "qr_dynamic"
        return provider.wxpay_checkout_mode or "qr_dynamic"

    def _cn_qr_page_params(self):
        """扫码页参数。token 绑定 reference+金额+币种+客户，避免仅凭单号读取交易。"""
        self.ensure_one()
        return {
            "reference": self.reference,
            "access_token": payment_utils.generate_access_token(
                self.reference, self.amount, self.currency_id.id, self.partner_id.id
            ),
        }

    def _cn_prepare_rendering_values(self, processing_values):
        self.ensure_one()
        mode = self._cn_get_checkout_mode()

        # 静态收款码：不触碰任何 API，人工核销
        if mode == "qr_static":
            self._set_pending()
            return {
                "is_redirect": False,
                "qr_params": self._cn_qr_page_params(),
                "reference": self.reference,
            }

        if self.provider_code == "alipay":
            if mode == "redirect":
                return {
                    "is_redirect": True,
                    "api_url": self.provider_id._alipay_get_gateway_url(),
                    "alipay_params": self._alipay_build_page_pay_params(),
                }
            self._alipay_precreate()
        else:
            self._wxpay_native_create()

        self._set_pending()
        return {
            "is_redirect": False,
            "qr_params": self._cn_qr_page_params(),
            "reference": self.reference,
        }

    # ------------------------------------------------------------------ #
    # 支付宝
    # ------------------------------------------------------------------ #
    @staticmethod
    def _cn_alipay_timestamp():
        """支付宝要求 timestamp 为 GMT+8。"""
        return datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S")

    def _alipay_build_notify_url(self):
        return url_join(self.provider_id._cn_get_base_url(), "/payment/alipay/notify")

    def _alipay_build_page_pay_params(self):
        self.ensure_one()
        provider = self.provider_id
        biz_content = {
            "out_trade_no": self.reference,
            "product_code": "FAST_INSTANT_TRADE_PAY",
            "total_amount": f"{self.amount:.2f}",
            "subject": f"Order {self.reference}",
        }
        params = {
            "app_id": provider.alipay_app_id,
            "method": "alipay.trade.page.pay",
            "format": "JSON",
            "charset": "utf-8",
            "sign_type": "RSA2",
            "timestamp": self._cn_alipay_timestamp(),
            "version": "1.0",
            "return_url": url_join(provider._cn_get_base_url(), "/payment/alipay/return"),
            "notify_url": self._alipay_build_notify_url(),
            "biz_content": json.dumps(biz_content, separators=(",", ":"), ensure_ascii=False),
        }
        params["sign"] = crypto_utils.alipay_sign_rsa2(params, provider.alipay_private_key)
        return params

    def _alipay_precreate(self):
        self.ensure_one()
        provider = self.provider_id
        biz_content = {
            "out_trade_no": self.reference,
            "total_amount": f"{self.amount:.2f}",
            "subject": f"Order {self.reference}",
            "timeout_express": "30m",
        }
        params = {
            "app_id": provider.alipay_app_id,
            "method": "alipay.trade.precreate",
            "format": "JSON",
            "charset": "utf-8",
            "sign_type": "RSA2",
            "timestamp": self._cn_alipay_timestamp(),
            "version": "1.0",
            "notify_url": self._alipay_build_notify_url(),
            "biz_content": json.dumps(biz_content, separators=(",", ":"), ensure_ascii=False),
        }
        params["sign"] = crypto_utils.alipay_sign_rsa2(params, provider.alipay_private_key)

        content = provider._send_api_request(
            "POST",
            provider._alipay_get_gateway_url(),
            data=params,
            reference=self.reference,
        )
        response = (content or {}).get("alipay_trade_precreate_response", {})
        if response.get("code") != "10000" or not response.get("qr_code"):
            raise ValidationError(
                _(
                    "支付宝下单失败（%(code)s）：%(msg)s",
                    code=response.get("code") or "无返回",
                    msg=response.get("sub_msg") or response.get("msg") or _("未知错误"),
                )
            )
        self.cn_qr_code_url = response["qr_code"]

    # ------------------------------------------------------------------ #
    # 微信支付 API v3
    # ------------------------------------------------------------------ #
    def _wxpay_native_create(self):
        self.ensure_one()
        provider = self.provider_id
        endpoint = "/v3/pay/transactions/native"
        payload = {
            "appid": provider.wxpay_app_id,
            "mchid": provider.wxpay_mch_id,
            "description": f"Order {self.reference}",
            "out_trade_no": self.reference,
            "notify_url": url_join(provider._cn_get_base_url(), "/payment/wxpay/notify"),
            "amount": {
                "total": int(round(self.amount * 100)),
                "currency": self.currency_id.name or "CNY",
            },
        }
        body_str = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
        content = provider._send_api_request(
            "POST",
            endpoint,
            data=body_str.encode("utf-8"),
            reference=self.reference,
            wxpay_body=body_str,
        )
        code_url = (content or {}).get("code_url")
        if not code_url:
            raise ValidationError(_("微信支付下单失败：未返回 code_url。"))
        self.cn_qr_code_url = code_url

    # ------------------------------------------------------------------ #
    # 回调数据解析
    # ------------------------------------------------------------------ #
    @api.model
    def _extract_reference(self, provider_code, payment_data):
        if provider_code in ("alipay", "wxpay"):
            return payment_data.get("out_trade_no") or payment_data.get("reference")
        return super()._extract_reference(provider_code, payment_data)

    def _extract_amount_data(self, payment_data):
        """供框架的 _validate_amount 做金额/币种一致性校验。"""
        if self.provider_code == "alipay":
            total_amount = payment_data.get("total_amount")
            if total_amount is None:
                return None
            return {
                "amount": float(total_amount),
                "currency_code": "CNY",
                "precision_digits": 2,
            }
        if self.provider_code == "wxpay":
            amount_data = payment_data.get("amount") or {}
            total = amount_data.get("total")
            if total is None:
                return None
            return {
                "amount": total / 100,
                "currency_code": amount_data.get("currency") or "CNY",
                "precision_digits": 2,
            }
        return super()._extract_amount_data(payment_data)

    def _apply_updates(self, payment_data):
        if self.provider_code not in ("alipay", "wxpay"):
            return super()._apply_updates(payment_data)

        # 退款子交易
        if self.operation == "refund":
            status = payment_data.get("refund_status") or payment_data.get("status")
            if status in ("SUCCESS",):
                self._set_done()
            elif status in ("PROCESSING", "REFUNDING"):
                self._set_pending()
            elif status:
                self._set_error(_("退款失败：%s", status))
            return

        provider_reference = payment_data.get("trade_no") or payment_data.get("transaction_id")
        if provider_reference:
            self.provider_reference = provider_reference

        status = payment_data.get("trade_status") or payment_data.get("trade_state")
        if status in ("TRADE_SUCCESS", "TRADE_FINISHED", "SUCCESS"):
            self._set_done()
        elif status in ("WAIT_BUYER_PAY", "USERPAYING", "NOTPAY"):
            self._set_pending()
        elif status in ("TRADE_CLOSED", "CLOSED", "REVOKED"):
            self._set_canceled()
        elif status == "PAYERROR":
            self._set_error(_("支付失败（PAYERROR）。"))
        else:
            # 未知状态只记录，不覆盖已有状态，避免把已支付订单误判为错误
            _logger.warning(
                "收到 %s 的未知支付状态 %s（交易 %s），已忽略状态变更。",
                self.provider_code, status, self.reference,
            )

    # ------------------------------------------------------------------ #
    # 退款：Odoo 20 在“退款子交易”上调用，无参数
    # ------------------------------------------------------------------ #
    def _send_refund_request(self):
        if self.provider_code not in ("alipay", "wxpay"):
            return super()._send_refund_request()

        # 退款是同步确认的：请求成功后可直接落库，故打开安全写入上下文
        self = self.with_context(payment_safe_write=True)
        source_tx = self.source_transaction_id
        provider = self.provider_id
        refund_amount = -self.amount  # 退款子交易金额为负，取反得正数

        if self._cn_get_checkout_mode() == "qr_static":
            raise ValidationError(
                _("静态收款码模式不支持在线退款，请在支付宝/微信商户端退款后，在 Odoo 中做贷项通知单冲销。")
            )

        if self.provider_code == "alipay":
            biz_content = {
                "out_trade_no": source_tx.reference,
                "refund_amount": f"{refund_amount:.2f}",
                "out_request_no": self.reference,
            }
            params = {
                "app_id": provider.alipay_app_id,
                "method": "alipay.trade.refund",
                "format": "JSON",
                "charset": "utf-8",
                "sign_type": "RSA2",
                "timestamp": self._cn_alipay_timestamp(),
                "version": "1.0",
                "biz_content": json.dumps(biz_content, separators=(",", ":")),
            }
            params["sign"] = crypto_utils.alipay_sign_rsa2(params, provider.alipay_private_key)
            content = provider._send_api_request(
                "POST", provider._alipay_get_gateway_url(), data=params, reference=self.reference
            )
            response = (content or {}).get("alipay_trade_refund_response", {})
            if response.get("code") != "10000":
                raise ValidationError(
                    response.get("sub_msg") or _("支付宝退款失败。")
                )
            self.provider_reference = response.get("trade_no")
            self._set_done()
            return

        endpoint = "/v3/refund/domestic/refunds"
        payload = {
            "out_trade_no": source_tx.reference,
            "out_refund_no": self.reference,
            "amount": {
                "refund": int(round(refund_amount * 100)),
                "total": int(round(source_tx.amount * 100)),
                "currency": source_tx.currency_id.name or "CNY",
            },
        }
        body_str = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
        content = provider._send_api_request(
            "POST",
            endpoint,
            data=body_str.encode("utf-8"),
            reference=self.reference,
            wxpay_body=body_str,
        )
        if (content or {}).get("status") not in ("SUCCESS", "PROCESSING"):
            raise ValidationError(_("微信支付退款失败。"))
        self.provider_reference = content.get("refund_id")
        self._set_done()
