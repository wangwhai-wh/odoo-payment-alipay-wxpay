# -*- coding: utf-8 -*-
import json
import logging
from urllib.parse import quote

from werkzeug.exceptions import Forbidden

from odoo import http
from odoo.http import request
from odoo.addons.payment import utils as payment_utils

from ..utils import crypto_utils

_logger = logging.getLogger(__name__)


class AlipayWxpayController(http.Controller):

    # ------------------------------------------------------------------ #
    # 扫码页 / 状态轮询
    # ------------------------------------------------------------------ #
    @http.route("/payment/cn/qr", type="http", auth="public", website=True)
    def cn_qr_page(self, reference=None, access_token=None, **kwargs):
        tx_sudo = request.env["payment.transaction"].sudo().search(
            [("reference", "=", reference), ("provider_code", "in", ("alipay", "wxpay"))],
            limit=1,
        )
        if not tx_sudo or not payment_utils.check_access_token(
            access_token,
            tx_sudo.reference,
            tx_sudo.amount,
            tx_sudo.currency_id.id,
            tx_sudo.partner_id.id,
        ):
            raise Forbidden()

        provider = tx_sudo.provider_id
        is_static = (
            tx_sudo.provider_code == "alipay" and provider.alipay_checkout_mode == "qr_static"
        ) or (tx_sudo.provider_code == "wxpay" and provider.wxpay_checkout_mode == "qr_static")

        return request.render(
            "payment_alipay_wxpay.cn_qr_page",
            {
                "tx": tx_sudo,
                "provider": provider,
                "is_static": is_static,
                "access_token": access_token,
                # 二维码内容含 :// 与 ?，必须用查询串 + urlencode，否则会被路径/查询串截断
                "qr_img_url": (
                    "/report/barcode/?barcode_type=QR&width=300&height=300&value=%s"
                    % quote(tx_sudo.cn_qr_code_url or "", safe="")
                ),
            },
        )

    @http.route("/payment/cn/status", type="jsonrpc", auth="public")
    def cn_poll_status(self, reference=None, access_token=None):
        tx_sudo = request.env["payment.transaction"].sudo().search(
            [("reference", "=", reference), ("provider_code", "in", ("alipay", "wxpay"))],
            limit=1,
        )
        if not tx_sudo or not payment_utils.check_access_token(
            access_token,
            tx_sudo.reference,
            tx_sudo.amount,
            tx_sudo.currency_id.id,
            tx_sudo.partner_id.id,
        ):
            return {"state": "error"}
        return {"state": tx_sudo.state, "reference": tx_sudo.reference}

    # ------------------------------------------------------------------ #
    # 支付宝：同步回跳 + 异步通知
    # ------------------------------------------------------------------ #
    @http.route("/payment/alipay/return", type="http", auth="public", methods=["GET"], csrf=False)
    def alipay_return(self, **data):
        tx_sudo = request.env["payment.transaction"].sudo()._search_by_reference("alipay", data)
        if (
            tx_sudo
            and data.get("trade_status")
            and crypto_utils.alipay_verify_rsa2(data, tx_sudo.provider_id.alipay_public_key)
        ):
            tx_sudo._record(data)
        return request.redirect("/payment/status")

    @http.route("/payment/alipay/notify", type="http", auth="public", methods=["POST"], csrf=False)
    def alipay_notify(self, **data):
        tx_sudo = request.env["payment.transaction"].sudo()._search_by_reference("alipay", data)
        if not tx_sudo:
            _logger.warning("支付宝回调：未找到交易 %s", data.get("out_trade_no"))
            return "failure"
        if not crypto_utils.alipay_verify_rsa2(data, tx_sudo.provider_id.alipay_public_key):
            _logger.warning("支付宝回调验签失败：%s", data.get("out_trade_no"))
            return "failure"
        tx_sudo._record(data)
        return "success"

    # ------------------------------------------------------------------ #
    # 微信支付：API v3 通知
    # ------------------------------------------------------------------ #
    @http.route("/payment/wxpay/notify", type="http", auth="public", methods=["POST"], csrf=False)
    def wxpay_notify(self, **kwargs):
        body_str = request.httprequest.get_data(as_text=True)
        try:
            payload = json.loads(body_str)
        except ValueError:
            return request.make_json_response(
                {"code": "FAIL", "message": "invalid body"}, status=400
            )

        # 退款类事件由同步退款响应处理，这里只确认收到，避免误改原交易状态
        event_type = payload.get("event_type", "")
        if not event_type.startswith("TRANSACTION."):
            _logger.info("微信回调事件 %s 已忽略（非支付结果通知）。", event_type)
            return request.make_json_response({"code": "SUCCESS", "message": "ignored"}, status=200)

        # 用「验签通过」来定位是哪个商户号，验签是强制的
        provider_sudo = None
        for provider in request.env["payment.provider"].sudo().search([("code", "=", "wxpay")]):
            if provider.wxpay_public_key and crypto_utils.wxpay_verify_signature(
                request.httprequest.headers, body_str, provider.wxpay_public_key
            ):
                provider_sudo = provider
                break
        if not provider_sudo:
            _logger.warning("微信回调验签失败或未配置平台公钥，已拒绝。")
            return request.make_json_response(
                {"code": "FAIL", "message": "invalid signature"}, status=401
            )

        try:
            decrypted = crypto_utils.wxpay_decrypt_resource(
                payload.get("resource") or {}, provider_sudo.wxpay_api_v3_key
            )
        except Exception:
            _logger.exception("微信回调 resource 解密失败。")
            return request.make_json_response(
                {"code": "FAIL", "message": "decrypt error"}, status=400
            )

        tx_sudo = request.env["payment.transaction"].sudo()._search_by_reference("wxpay", decrypted)
        if not tx_sudo:
            _logger.warning("微信回调：未找到交易 %s", decrypted.get("out_trade_no"))
            return request.make_json_response(
                {"code": "FAIL", "message": "transaction not found"}, status=404
            )

        tx_sudo._record(decrypted)
        return request.make_json_response({"code": "SUCCESS", "message": "OK"}, status=200)
