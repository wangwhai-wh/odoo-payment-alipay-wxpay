# -*- coding: utf-8 -*-
import base64
import json
import time
import uuid

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


def _wrap_b64(pem_body, header):
    lines = [pem_body[i : i + 64] for i in range(0, len(pem_body), 64)]
    return f"-----BEGIN {header}-----\n" + "\n".join(lines) + f"\n-----END {header}-----"


def _load_private_key(pem_str):
    """兼容 PEM（PKCS#1 / PKCS#8）与纯 Base64。"""
    pem_str = (pem_str or "").strip().replace("\\n", "\n")
    if "BEGIN " in pem_str:
        return serialization.load_pem_private_key(pem_str.encode("utf-8"), password=None)
    # 纯 Base64：先按 PKCS#8 尝试，再退回 PKCS#1
    for header in ("PRIVATE KEY", "RSA PRIVATE KEY"):
        try:
            return serialization.load_pem_private_key(
                _wrap_b64(pem_str, header).encode("utf-8"), password=None
            )
        except Exception:
            continue
    raise ValueError("无法解析私钥，请检查是否为有效的 RSA 私钥（PKCS#1/PKCS#8）。")


def _load_public_key(pem_str):
    """兼容证书、PUBLIC KEY、RSA PUBLIC KEY 与纯 Base64。"""
    pem_str = (pem_str or "").strip().replace("\\n", "\n")
    if "BEGIN CERTIFICATE" in pem_str:
        cert = x509.load_pem_x509_certificate(pem_str.encode("utf-8"))
        return cert.public_key()
    if "BEGIN " in pem_str:
        return serialization.load_pem_public_key(pem_str.encode("utf-8"))
    for header in ("PUBLIC KEY", "RSA PUBLIC KEY"):
        try:
            return serialization.load_pem_public_key(
                _wrap_b64(pem_str, header).encode("utf-8")
            )
        except Exception:
            continue
    raise ValueError("无法解析公钥，请检查格式。")


# ---------------------------------------------------------------------- #
# 支付宝
# ---------------------------------------------------------------------- #
def alipay_build_sign_content(params):
    """待签名串：剔除 sign / sign_type / 空值，按 key 升序拼接。"""
    filtered = {
        k: v
        for k, v in params.items()
        if k not in ("sign", "sign_type") and v is not None and v != ""
    }
    return "&".join(f"{k}={filtered[k]}" for k in sorted(filtered.keys()))


def alipay_sign_rsa2(params, private_key_pem):
    content = alipay_build_sign_content(params)
    key = _load_private_key(private_key_pem)
    signature = key.sign(content.encode("utf-8"), padding.PKCS1v15(), hashes.SHA256())
    return base64.b64encode(signature).decode("utf-8")


def alipay_verify_rsa2(params, public_key_pem):
    sign_b64 = params.get("sign")
    if not sign_b64 or not public_key_pem:
        return False
    try:
        content = alipay_build_sign_content(params)
        key = _load_public_key(public_key_pem)
        key.verify(
            base64.b64decode(sign_b64),
            content.encode("utf-8"),
            padding.PKCS1v15(),
            hashes.SHA256(),
        )
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------- #
# 微信支付 API v3
# ---------------------------------------------------------------------- #
def wxpay_build_authorization(mchid, serial_no, private_key_pem, method, url_path, body_str=""):
    timestamp = str(int(time.time()))
    nonce_str = uuid.uuid4().hex
    message = f"{method.upper()}\n{url_path}\n{timestamp}\n{nonce_str}\n{body_str}\n"
    key = _load_private_key(private_key_pem)
    signature = key.sign(message.encode("utf-8"), padding.PKCS1v15(), hashes.SHA256())
    sign_b64 = base64.b64encode(signature).decode("utf-8")
    return (
        "WECHATPAY2-SHA256-RSA2048 "
        f'mchid="{mchid}",nonce_str="{nonce_str}",'
        f'signature="{sign_b64}",timestamp="{timestamp}",serial_no="{serial_no}"'
    )


def wxpay_verify_signature(headers, body_str, wechat_public_key_pem, tolerance=300):
    """校验回调签名，并检查时间戳时效（默认 5 分钟）以防止重放。"""
    timestamp = headers.get("Wechatpay-Timestamp") or headers.get("wechatpay-timestamp")
    nonce = headers.get("Wechatpay-Nonce") or headers.get("wechatpay-nonce")
    signature_b64 = headers.get("Wechatpay-Signature") or headers.get("wechatpay-signature")
    if not (timestamp and nonce and signature_b64 and wechat_public_key_pem):
        return False
    try:
        if abs(time.time() - int(timestamp)) > tolerance:
            return False
    except (TypeError, ValueError):
        return False
    message = f"{timestamp}\n{nonce}\n{body_str}\n"
    try:
        key = _load_public_key(wechat_public_key_pem)
        key.verify(
            base64.b64decode(signature_b64),
            message.encode("utf-8"),
            padding.PKCS1v15(),
            hashes.SHA256(),
        )
        return True
    except Exception:
        return False


def wxpay_decrypt_resource(resource, api_v3_key):
    api_v3_key = (api_v3_key or "").strip()
    if len(api_v3_key.encode("utf-8")) != 32:
        raise ValueError("APIv3 密钥长度必须为 32 字节。")
    if not resource or not resource.get("ciphertext"):
        raise ValueError("回调 resource 为空。")
    nonce = resource["nonce"].encode("utf-8")
    ciphertext = base64.b64decode(resource["ciphertext"])
    associated_data = (resource.get("associated_data") or "").encode("utf-8")
    aesgcm = AESGCM(api_v3_key.encode("utf-8"))
    plaintext = aesgcm.decrypt(nonce, ciphertext, associated_data)
    return json.loads(plaintext.decode("utf-8"))
